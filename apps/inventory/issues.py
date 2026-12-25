"""Standalone issues. Sale shipments and historical 1C issues have no operation."""

from decimal import Decimal
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum

from apps.core.audit import write_audit
from apps.core.models import AuditEntry, Document, Party
from apps.core.posting import delete_document, deletion_blocker, unpost_document
from apps.core.services import draft_document, post_document, require_active, reverse_document
from apps.finance.models import OpenItem
from apps.finance.services import add_open_item
from apps.inventory.models import (
    GoodsIssue,
    IssueLine,
    Product,
    StockMove,
    StorageLocation,
    Warehouse,
    WriteOffArticle,
)
from apps.inventory.services import add_stock, lock_positions

Op = GoodsIssue.Operation


def operations():
    if "warehouse_issues" not in settings.ERP_SECTIONS:
        return []
    return [
        (key, label)
        for key, label in Op.choices
        if key != Op.MILL or "mill_feed" in settings.ERP_SECTIONS
    ]


def standalone():
    return GoodsIssue.objects.filter(operation__in=dict(operations()))


def stock_at(warehouse, day, previous=None):
    """Availability by actual place, before this document, not today's company total."""
    moves = StockMove.objects.filter(
        location__warehouse=warehouse, location__active=True, effective_date__lte=day
    )
    if previous:
        moves = moves.exclude(document_id=previous.document_id)
    return {
        (p, loc): qty
        for p, loc, qty in moves.values("product_id", "location_id")
        .annotate(qty=Sum("qty_delta"))
        .values_list("product_id", "location_id", "qty")
    }


def _check_header(issue):
    if issue.operation not in dict(operations()):
        raise ValidationError("Этот вид расхода недоступен.")
    issue.full_clean()
    require_active(issue.warehouse)
    if issue.customer_id:
        require_active(issue.customer)
    if issue.article_id:
        require_active(issue.article)
    if issue.operation == Op.MILL:
        if issue.warehouse.kind != Warehouse.Kind.RAW:
            raise ValidationError("Выберите склад сырья.")
        # The warehouse lock serializes numbers, including the first one in a year.
        others = GoodsIssue.objects.filter(
            operation=Op.MILL,
            warehouse=issue.warehouse,
            document__reversal__isnull=True,
            document__effective_date__year=issue.document.effective_date.year,
        ).exclude(pk=issue.pk)
        if any(
            n.casefold() == issue.source_number.casefold()
            for n in others.values_list("source_number", flat=True)
        ):
            raise ValidationError("Такой номер элеватора уже есть на этом складе в этом году.")


def snapshot(issue, lines):
    return {
        "operation": issue.operation,
        "date": issue.document.effective_date,
        "note": issue.document.note,
        "warehouse": issue.warehouse.code,
        "recipient": issue.recipient,
        "customer": issue.customer_id,
        "article": issue.article_name,
        "source": issue.source_number,
        "currency": issue.currency,
        "lines": [
            {
                "product": r.product.sku,
                "name": r.product_name,
                "place": r.location_id,
                "unit": r.unit_code,
                "quantity": r.quantity,
                "bags": r.bags,
                "price": r.invoice_price,
                "amount": r.amount,
            }
            for r in lines
        ],
    }


def _locked(pk, revision):
    issue = (
        standalone()
        .select_for_update(of=("self", "document"))
        .select_related("document")
        .get(pk=pk)
    )
    if issue.revision != revision:
        raise ValidationError("Накладная уже изменена. Откройте её заново.")
    if hasattr(issue.document, "reversal"):
        raise ValidationError("Отменённая накладная остаётся в истории.")
    if issue.customer_id:
        issue.customer = Party.objects.select_for_update().get(pk=issue.customer_id)
    if deletion_blocker(issue.document):
        raise ValidationError("По накладной уже есть зачёт. Сначала проверьте связанные оплаты.")
    return issue


def _line(issue, row, places, available):
    product = row["product"]
    require_active(product)
    quantity = Decimal(row["quantity"])
    place = row.get("location")
    if place is None:
        place = max(
            places.values(), key=lambda loc: available.get((product.pk, loc.pk), 0), default=None
        )
    if not place or place.pk not in places:
        raise ValidationError("Укажите активное место хранения выбранного склада.")
    bags = None
    if product.unit == Product.Unit.KG and product.package_kg:
        if quantity % product.package_kg:
            raise ValidationError(f"«{product}»: вес должен быть кратен {product.package_kg} кг.")
        bags = int(quantity / product.package_kg)
    line = IssueLine(
        issue=issue,
        product=product,
        location=places[place.pk],
        quantity=quantity,
        bags=bags,
        invoice_price=row.get("price"),
        product_name=product.name,
        unit_code=product.unit,
    )
    line.full_clean()
    key = (product.pk, place.pk)
    available[key] = available.get(key, 0) - quantity
    return line


@transaction.atomic
def save_issue(
    *,
    operation,
    warehouse,
    effective_date,
    lines,
    actor,
    customer=None,
    article=None,
    source_number="",
    recipient="",
    currency="",
    note="",
    previous=None,
    submission=None,
    revision=0,
    post=True,
):
    if not lines:
        raise ValidationError("Добавьте хотя бы один товар.")
    if operation not in dict(operations()):
        raise ValidationError("Этот вид расхода недоступен.")
    if customer:
        customer = Party.objects.select_for_update().get(pk=customer.pk)
    if article:
        article = WriteOffArticle.objects.select_for_update().get(pk=article.pk)
    if previous:
        issue = _locked(previous.pk, revision)
        doc = issue.document
        if issue.operation != operation or issue.customer_id != getattr(customer, "pk", None):
            raise ValidationError("Вид операции и предприятие в накладной не меняются.")
        if doc.state == Document.State.POSTED:
            if not post:
                raise ValidationError("Сначала отмените проведение.")
            doc = unpost_document(doc, actor=actor, detail="Исправление расходной накладной")
        doc.effective_date, doc.note = effective_date, note
        doc.save(update_fields=["effective_date", "note"])
        issue.document = doc
        issue.revision += 1
        issue.lines.all().delete()
    else:
        doc = draft_document(Document.Kind.ISSUE, effective_date, note, actor)
        # draft_document serializes the number sequence. Recheck after acquiring it.
        if submission and GoodsIssue.objects.filter(submission=submission).exists():
            raise ValidationError("Эта форма уже сохранена. Проверьте журнал расходных накладных.")
        issue = GoodsIssue(
            document=doc, operation=operation, customer=customer, submission=submission or uuid4()
        )
    issue.warehouse = Warehouse.objects.select_for_update().get(pk=warehouse.pk)
    issue.source_number, issue.currency = source_number.strip(), currency
    if issue.article_id != getattr(article, "pk", None):
        issue.article_name = article.name if article else ""
    issue.article = article
    issue.recipient = (issue.recipient or customer.name) if customer else recipient.strip()
    if operation == Op.MILL and issue.recipient:
        raise ValidationError("Для подачи зерна получатель не указывается.")
    _check_header(issue)
    if previous:
        GoodsIssue.objects.filter(pk=issue.pk).update(
            warehouse=issue.warehouse,
            currency=currency,
            source_number=issue.source_number,
            article=article,
            article_name=issue.article_name,
            recipient=issue.recipient,
            revision=issue.revision,
        )
    else:
        issue.save()
    places = (
        StorageLocation.objects.filter(warehouse=warehouse, active=True).order_by("pk").in_bulk()
    )
    available = stock_at(warehouse, effective_date)
    prepared = [_line(issue, row, places, available) for row in lines]
    if sum((r.amount or 0 for r in prepared)) >= 10**16:
        raise ValidationError("Сумма накладной слишком велика.")
    IssueLine.objects.bulk_create(prepared)
    if previous or not post:
        write_audit(
            action=AuditEntry.Action.UPDATED,
            document=doc,
            actor=actor,
            detail="Записана расходная накладная",
            snapshot=snapshot(issue, prepared),
        )
    if post:
        _post(issue, actor)
    return issue


def _post(issue, actor):
    doc = issue.document
    if doc.state != Document.State.DRAFT or doc.stock_moves.exists() or doc.open_items.exists():
        raise ValidationError("Накладная уже проведена.")
    lines = list(issue.lines.select_related("product", "location__warehouse").order_by("pk"))
    if not lines:
        raise ValidationError("В накладной нет товаров.")
    lock_positions((line.location_id, line.product_id) for line in lines)
    for line in lines:
        require_active(line.product)
        require_active(line.location)
        line.clean()
        try:
            add_stock(
                doc, line.product, line.location, -line.quantity, -line.bags if line.bags else None
            )
        except ValidationError as exc:
            raise ValidationError(
                f"«{line.product_name}», {line.location}: не хватает остатка на дату накладной "
                "или для последующих документов. Проверьте количество и место хранения."
            ) from exc
    if issue.operation == Op.GROUP:
        # A separate claim, not a sale, a money receipt or an automatic offset.
        add_open_item(
            doc,
            issue.customer,
            OpenItem.Side.THEY_OWE,
            OpenItem.Lane.RECEIVABLE,
            sum(line.amount for line in lines),
            f"Расходная накладная {doc.number}",
            currency=issue.currency,
        )
    post_document(doc, actor=actor, snapshot=snapshot(issue, lines))


@transaction.atomic
def issue_action(issue, action, *, actor, revision, day=None, note=""):
    issue = _locked(issue.pk, revision)
    doc = issue.document
    if action == "delete":
        delete_document(doc, actor=actor)
        return
    if action == "unpost":
        unpost_document(doc, actor=actor, detail="Отмена проведения расходной накладной")
    elif action == "post":
        issue.warehouse = Warehouse.objects.select_for_update().get(pk=issue.warehouse_id)
        _check_header(issue)
        _post(issue, actor)
    elif action == "reverse":
        if not note.strip() or not day or day < doc.effective_date:
            raise ValidationError("Укажите причину и дату отмены не раньше даты накладной.")
        reverse_document(doc, actor=actor, effective_date=day, note=note)
    else:
        raise ValidationError("Выберите действие с накладной.")
    GoodsIssue.objects.filter(pk=issue.pk).update(revision=issue.revision + 1)
    issue.refresh_from_db()
    return issue
