from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.core.models import Document, Party
from apps.core.services import commercial_lines, draft_document, post_document, require_active
from apps.finance.models import OpenItem
from apps.finance.services import add_open_item, auto_allocate, money_checked_together
from apps.sales.models import Sale, SaleLine


def _left_for_advances(total, paid_now):
    """What of a sale an advance may close: all of it, or what the money taken with it does not."""
    if not paid_now:
        return None
    return max(total - Decimal(paid_now), Decimal("0"))


@transaction.atomic
def record_sale(*, customer, effective_date, lines, note="", actor=None, driver="", vehicle="", paid_now=None):
    """A sale and the customer's debt for it. `paid_now`: money that comes with the sale and closes it
    right after; an earlier advance closes only the rest."""
    require_active(customer)
    Party.objects.select_for_update().get(pk=customer.pk)
    prepared = commercial_lines(lines)
    document = draft_document(Document.Kind.SALE, effective_date, note, actor)
    sale = Sale.objects.create(
        document=document,
        customer=customer,
        driver=(driver or "").strip(),
        vehicle=(vehicle or "").strip(),
    )
    total = Decimal("0")
    for product, quantity, price, bags, amount in prepared:
        SaleLine.objects.create(sale=sale, product=product, quantity=quantity, price=price, amount=amount, bags=bags)
        total += amount
    debt = add_open_item(
        document, customer, OpenItem.Side.THEY_OWE, OpenItem.Lane.RECEIVABLE, total, f"Продажа {document.number}"
    )
    # Money the customer paid ahead (an advance) closes this sale, oldest advance first, the same as
    # when a sale is changed. Without it the customer shows a debt and an advance at once.
    auto_allocate(debt, document, limit=_left_for_advances(total, paid_now))
    post_document(
        document,
        snapshot={
            "customer": customer.name,
            "lines": [
                {"product": product.sku, "quantity": quantity, "price": price, "amount": amount}
                for product, quantity, price, _bags, amount in prepared
            ],
            "total": total,
        },
    )
    return sale


def _issue_places(rows):
    """Pick where each sold line leaves from: the place that holds most of that product.

    Checks the stock first so the cashier sees which product is short, not a generic error.
    """
    from apps.inventory.models import Warehouse
    from apps.inventory.queries import on_hand, stock_location
    from apps.inventory.services import resolve_location

    wanted = defaultdict(Decimal)
    for row in rows:
        wanted[row["product"].pk] += row["quantity"]
    have = on_hand([row["product"] for row in rows])
    for row in rows:
        product = row["product"]
        need = wanted[product.pk]
        quantity = have.get(product.pk, (Decimal("0"), None))[0]
        if need > quantity:
            unit = product.get_unit_display()
            raise ValidationError(
                f"Не хватает «{product.name}»: на складе {_plain(quantity)} {unit}, в продаже {_plain(need)} {unit}."
            )
    fallback = Warehouse.objects.filter(active=True, kind=Warehouse.Kind.FINISHED).order_by("pk").first()
    placed = []
    for row in rows:
        location = stock_location(row["product"])
        if location is None:
            if fallback is None:
                raise ValidationError("Нет склада готовой продукции.")
            location = resolve_location(fallback)
        placed.append((row, location))
    return placed


def _plain(value):
    """1240.000 -> «1 240», 12.5 -> «12,5»."""
    text = f"{Decimal(value).normalize():f}"
    whole, _, frac = text.partition(".")
    whole = f"{int(whole):,}".replace(",", " ")
    return f"{whole},{frac}" if frac else whole


def _typed_rows(lines):
    """What the cashier typed → stock quantities and the price per stock unit."""
    from apps.inventory.checks import packed_quantity

    if not lines:
        raise ValidationError("Добавьте хотя бы один товар.")
    rows = []
    for row in lines:
        product = row["product"]
        require_active(product)
        count = Decimal(row["count"])
        if count <= 0:
            raise ValidationError(f"«{product.name}»: количество должно быть больше нуля.")
        quantity, bags = packed_quantity(product, count)
        price = Decimal(row["price"])
        if price <= 0:
            raise ValidationError(f"«{product.name}»: укажите цену.")
        # Price is typed per sack. Flour kept in kilograms stores it per kilogram:
        # 2 150 per 50 kg sack is 43 per kg, exact for 5, 10, 25 and 50 kg sacks.
        line_price = (price / product.package_kg).quantize(Decimal("0.0001")) if bags is not None else price
        rows.append({"product": product, "quantity": quantity, "bags": bags, "price": line_price, "count": count})
    return rows


def _take_sale_money(sale, *, customer, effective_date, amount, account, actor, payment_method="", note="", counterparty=""):
    """Money taken with the sale: it comes to the cash desk or the bank and closes this sale first."""
    from apps.finance.models import CashOperation
    from apps.finance.services import record_money

    if account is None:
        raise ValidationError("Укажите кассу или счёт, куда пришли деньги.")
    operation = CashOperation.objects.filter(code="receive-customer", active=True).first()
    if operation is None:
        raise ValidationError("Операция «Поступление от покупателя» не настроена.")
    record_money(
        operation=operation,
        account=account,
        amount=amount,
        effective_date=effective_date,
        party=customer,
        note=note or f"Оплата по продаже {sale.document.number}",
        actor=actor,
        sale=sale,
        payment_method=payment_method,
        counterparty=counterparty,
    )


def _ship_and_take_money(
    sale, rows, placed, *, customer, effective_date, paid, account, actor, payment_method="", note="", counterparty=""
):
    """The goods leave the warehouse and the money paid now goes to the cash desk."""
    from apps.inventory.services import record_issue

    sale_lines = list(sale.lines.order_by("pk"))
    by_warehouse = defaultdict(list)
    for (row, location), sale_line in zip(placed, sale_lines, strict=True):
        by_warehouse[location.warehouse].append(
            {
                "product": row["product"],
                "location": location,
                "quantity": row["quantity"],
                "bags": row["bags"],
                "sale_line": sale_line,
            }
        )
    for warehouse, issue_lines in by_warehouse.items():
        record_issue(
            customer=customer,
            warehouse=warehouse,
            effective_date=effective_date,
            lines=issue_lines,
            note=f"Отгрузка по продаже {sale.document.number}",
            actor=actor,
        )
    paid = Decimal(paid or 0)
    if paid < 0:
        raise ValidationError("Оплата не может быть отрицательной.")
    if paid > 0:
        _take_sale_money(
            sale,
            customer=customer,
            effective_date=effective_date,
            amount=paid,
            account=account,
            actor=actor,
            payment_method=payment_method,
            note=note,
            counterparty=counterparty,
        )


@transaction.atomic
def sell_and_ship(
    *,
    customer,
    effective_date,
    lines,
    paid=None,
    account=None,
    payment_method="",
    driver="",
    vehicle="",
    note="",
    actor=None,
):
    """One cashier action: the sale, the goods leaving the warehouse, and the money taken now.

    Lines carry what the person typed: product, count (sacks for packed goods, kilograms
    for loose goods) and price per sack or per kilogram. Whatever is not paid now stays
    on the customer's debt.
    """
    rows = _typed_rows(lines)
    placed = _issue_places(rows)
    sale = record_sale(
        customer=customer,
        effective_date=effective_date,
        lines=[{"product": r["product"], "quantity": r["quantity"], "price": r["price"], "bags": r["bags"]} for r in rows],
        note=note,
        actor=actor,
        driver=driver,
        vehicle=vehicle,
        paid_now=paid,
    )
    _ship_and_take_money(
        sale,
        rows,
        placed,
        customer=customer,
        effective_date=effective_date,
        paid=paid,
        account=account,
        actor=actor,
        payment_method=payment_method,
    )
    return sale


def sale_issues(sale):
    from apps.inventory.models import GoodsIssue

    return GoodsIssue.objects.filter(lines__sale_line__sale=sale, document__reversal__isnull=True).distinct()


def sale_payments(sale):
    return sale.payments.filter(document__reversal__isnull=True).select_related("document", "account")


def _own_documents(sale):
    return [money.document for money in sale_payments(sale)] + [issue.document for issue in sale_issues(sale)]


def sale_change_blocker(sale):
    """Why the sale cannot be changed or deleted, or an empty string."""
    if Document.objects.filter(reverses=sale.document).exists():
        return "Продажа отменена и остаётся в журнале. Изменить или удалить её нельзя."
    return ""


@transaction.atomic
@money_checked_together()
def update_sale(
    sale,
    *,
    customer,
    effective_date,
    lines,
    paid=None,
    account=None,
    payment_method="",
    driver="",
    vehicle="",
    note="",
    actor=None,
    keep_payments=False,
):
    """Change a sale under the same number: lines, shipment and the money taken with it.

    The old shipment and payment of this sale are removed and written again from the form.
    With ``keep_payments`` the money taken with the sale is written again as it was, each
    payment to its own account, by its own method and with its own comment: a sale paid in
    two ways (cash and QR) does not fit the form's one payment. A payment written again
    unchanged keeps its comment (for a year loaded from 1С, the 1С line it came from).
    A later payment of the customer that had closed this sale stays and closes it again.
    """
    from apps.core.posting import delete_document, unpost_document

    sale = Sale.objects.select_related("document").select_for_update(of=("self",)).get(pk=sale.pk)
    reason = sale_change_blocker(sale)
    if reason:
        raise ValidationError(reason)
    require_active(customer)
    if not customer.is_customer:
        raise ValidationError("Продажа оформляется на покупателя.")
    Party.objects.select_for_update().get(pk=customer.pk)
    rows = _typed_rows(lines)
    old_payments = [
        {
            "account": money.account,
            "amount": money.amount,
            "payment_method": money.payment_method,
            "note": money.document.note,
            "counterparty": money.counterparty,
        }
        for money in sale_payments(sale)
    ]
    if keep_payments:
        paid = sum((payment["amount"] for payment in old_payments), Decimal("0"))
    for money in list(sale_payments(sale)):
        delete_document(money.document, actor=actor)
    for issue in list(sale_issues(sale)):
        delete_document(issue.document, actor=actor)
    document = sale.document
    if document.state == Document.State.POSTED:
        unpost_document(document, actor=actor, detail="Продажа изменяется.")
    # Every sale ships its goods: without stock there is no sale.
    placed = _issue_places(rows)
    document = Document.objects.select_for_update().get(pk=document.pk)
    document.effective_date = effective_date
    document.note = note or ""
    document.save(update_fields=["effective_date", "note"])
    # The model keeps a posted sale frozen; this one is a draft again, so its header is rewritten here.
    Sale.objects.filter(pk=sale.pk).update(
        customer=customer, driver=(driver or "").strip(), vehicle=(vehicle or "").strip()
    )
    sale = Sale.objects.select_related("document", "customer").get(pk=sale.pk)
    prepared = commercial_lines(
        [{"product": r["product"], "quantity": r["quantity"], "price": r["price"], "bags": r["bags"]} for r in rows]
    )
    SaleLine.objects.filter(sale=sale).delete()
    total = Decimal("0")
    for product, quantity, price, bags, amount in prepared:
        SaleLine.objects.create(sale=sale, product=product, quantity=quantity, price=price, amount=amount, bags=bags)
        total += amount
    debt = add_open_item(
        document, customer, OpenItem.Side.THEY_OWE, OpenItem.Lane.RECEIVABLE, total, f"Продажа {document.number}"
    )
    # Money the customer already paid on top (an advance) closes this sale again, oldest first;
    # the money taken with the sale (written again below) closes its own part.
    auto_allocate(debt, document, limit=_left_for_advances(total, paid))
    post_document(
        document,
        snapshot={
            "customer": customer.name,
            "changed": True,
            "lines": [
                {"product": product.sku, "quantity": quantity, "price": price, "amount": amount}
                for product, quantity, price, _bags, amount in prepared
            ],
            "total": total,
        },
    )
    if keep_payments:
        _ship_and_take_money(
            sale, rows, placed, customer=customer, effective_date=effective_date, paid=0, account=None, actor=actor
        )
        for payment in old_payments:
            _take_sale_money(sale, customer=customer, effective_date=effective_date, actor=actor, **payment)
        return sale
    same = [
        payment
        for payment in old_payments
        if len(old_payments) == 1
        and payment["account"] == account
        and payment["payment_method"] == payment_method
        and payment["amount"] == Decimal(paid or 0)
    ]
    _ship_and_take_money(
        sale,
        rows,
        placed,
        customer=customer,
        effective_date=effective_date,
        paid=paid,
        account=account,
        actor=actor,
        payment_method=payment_method,
        note=same[0]["note"] if same else "",
        counterparty=same[0]["counterparty"] if same else "",
    )
    return sale


@transaction.atomic
def delete_sale(sale, *, actor=None):
    """Delete the whole cashier action: payment, shipment and the sale. Goods and money come back."""
    from apps.core.posting import delete_document, deletion_blocker

    sale = Sale.objects.select_related("document").get(pk=sale.pk)
    reason = sale_change_blocker(sale)
    if reason:
        raise ValidationError(reason)
    own = _own_documents(sale)
    other = deletion_blocker(sale.document, ignore=own)
    if other is not None:
        raise ValidationError(
            f"Продажу {sale.document.number} нельзя удалить: её уже закрыла оплата {other.number}. "
            "Сначала удалите или измените ту оплату."
        )
    for money in list(sale_payments(sale)):
        delete_document(money.document, actor=actor)
    for issue in list(sale_issues(sale)):
        delete_document(issue.document, actor=actor)
    delete_document(sale.document, actor=actor)


@transaction.atomic
def repost_sale(sale, *, actor=None):
    document = Document.objects.select_for_update().get(pk=sale.document_id)
    if document.state != Document.State.DRAFT:
        raise ValidationError("Повторно провести можно только черновик продажи.")
    if document.open_items.exists():
        raise ValidationError("У черновика уже есть долг.")
    total = sum((line.amount for line in sale.lines.all()), Decimal("0"))
    if total <= 0:
        raise ValidationError("В продаже нет суммы.")
    add_open_item(
        document,
        sale.customer,
        OpenItem.Side.THEY_OWE,
        OpenItem.Lane.RECEIVABLE,
        total,
        f"Продажа {document.number}",
    )
    post_document(document, snapshot={"repost": True, "total": total})
    return sale
