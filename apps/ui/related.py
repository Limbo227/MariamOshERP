"""«Связанные документы»: what a document is tied to, like «Структура подчинённости» in 1C.

A sale shows its shipments, the money taken with it, and what closed its debt — that money, an
earlier advance or a later repayment — with what is still owed. A money document shows the sale it
was taken with, the debts it closed and what is left as an advance. Cancelled documents stay in the
list, marked, so the history reads whole. Nothing here changes data.
"""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from django.db.models import Q, Sum
from django.urls import reverse

from apps.core.models import Document
from apps.finance.models import Allocation, MoneyAccount, MoneyDocument, OpenItem
from apps.finance.queries import item_remaining
from apps.inventory.issues import standalone
from apps.inventory.models import GoodsIssue, GoodsReceipt
from apps.sales.models import Sale
from apps.ui.access import allows, may_handle_money
from apps.ui.formatting import format_money, format_qty, unit_label
from apps.ui.roles import MONEY, SALES
from apps.ui.sections import page_allowed


@dataclass
class Row:
    day: date
    document: Document
    what: str
    amount: Decimal | None = None
    how: str = ""
    detail: str = ""
    url: str | None = None
    cancelled: bool = False
    own: bool = False


@dataclass
class Settlement:
    """The debt the document made or the money it brought, and what closed it."""

    title: str
    total_label: str
    left_label: str
    total: Decimal = Decimal("0")
    left: Decimal = Decimal("0")
    rows: list = field(default_factory=list)

    @property
    def closed(self):
        return sum((row.amount for row in self.rows), Decimal("0"))


def document_links(user, document_ids):
    """Where each document opens, for a person who may open it: a sale, a money document."""
    links = {}
    if page_allowed("issue_detail", user):
        issues = standalone().filter(document_id__in=document_ids).values_list("document_id", "pk")
        links.update({doc: reverse("issue_detail", args=[pk]) for doc, pk in issues})
    if page_allowed("receipt_detail", user):
        receipts = GoodsReceipt.objects.filter(document_id__in=document_ids).values_list("document_id", "pk")
        links.update({doc: reverse("receipt_detail", args=[pk]) for doc, pk in receipts})
    if allows(user, SALES):
        sales = Sale.objects.filter(document_id__in=document_ids).values_list("document_id", "pk")
        links.update({document_id: reverse("sale_detail", args=[pk]) for document_id, pk in sales})
    if allows(user, MONEY):
        money = MoneyDocument.objects.filter(document_id__in=document_ids).select_related("operation", "account", "counter_account")
        links.update({item.document_id: reverse("money_detail", args=[item.pk]) for item in money if may_handle_money(user, item)})
    return links


def how_paid(money):
    """«QR · Мбанк, сом»: the way the money came and the account it went to."""
    method = money.get_payment_method_display() if money.payment_method else ""
    if not method and money.account.kind == MoneyAccount.Kind.CASH:
        method = "Наличными"
    return " · ".join(part for part in (method, money.account.name) if part)


def _active(allocations):
    return allocations.filter(reversal_of__isnull=True, reversal__isnull=True)


def _money_of(documents):
    rows = MoneyDocument.objects.filter(document__in=documents).select_related("account", "operation", "sale__document")
    return {money.document_id: money for money in rows}


def _cancelled(documents):
    return set(Document.objects.filter(pk__in=[d.pk for d in documents], reversal__isnull=False).values_list("pk", flat=True))


def _shipped(issue):
    """«Склад готовой продукции: 20 меш.» — where from and how much."""
    parts = []
    lines = issue.lines.values("product__unit").annotate(quantity=Sum("quantity"), bags=Sum("bags"))
    for line in lines:
        if line["bags"]:
            parts.append(f"{line['bags']} меш.")
        else:
            parts.append(f"{format_qty(line['quantity'])} {unit_label(line['product__unit'])}")
    return f"{issue.warehouse.name}: {', '.join(parts)}" if parts else issue.warehouse.name


def _closed_elsewhere(money, sale):
    """Money taken with this sale that went to other debts (an older sale, by the old rule)."""
    items = OpenItem.objects.filter(document=money.document)
    other = (
        _active(Allocation.objects.filter(we_owe__in=items))
        .exclude(they_owe__document=sale.document)
        .select_related("they_owe__document")
        .order_by("they_owe__effective_date", "pk")
    )
    return [(allocation.they_owe.document.number, allocation.amount) for allocation in other]


def sale_documents(sale):
    """The sale, its shipments, the money taken with it and its cancellation."""
    total = sale.lines.aggregate(total=Sum("amount"))["total"] or Decimal("0")
    rows = [Row(sale.document.effective_date, sale.document, "Продажа", total, detail=sale.customer.name, own=True)]
    issues = GoodsIssue.objects.filter(lines__sale_line__sale=sale).distinct().select_related("document", "warehouse")
    for issue in issues.order_by("document__effective_date", "pk"):
        rows.append(Row(issue.document.effective_date, issue.document, "Отгрузка", detail=_shipped(issue)))
    for money in sale.payments.select_related("document", "account").order_by("document__effective_date", "pk"):
        elsewhere = _closed_elsewhere(money, sale)
        detail = ""
        if elsewhere:
            detail = "Зачтена в другие долги: " + "; ".join(f"{number} — {format_money(amount)}" for number, amount in elsewhere)
        rows.append(Row(money.document.effective_date, money.document, "Оплата при продаже", money.amount, how_paid(money), detail))
    return _with_cancellations(rows)


def money_documents(money):
    """The money document, the sale it was taken with and its cancellation."""
    rows = [Row(money.document.effective_date, money.document, money.operation.name, money.amount, how_paid(money), money.party.name if money.party_id else "", own=True)]
    if money.sale_id:
        sale = money.sale
        total = sale.lines.aggregate(total=Sum("amount"))["total"] or Decimal("0")
        rows.insert(0, Row(sale.document.effective_date, sale.document, "Продажа — основание", total, detail=sale.customer.name))
    return _with_cancellations(rows)


def _with_cancellations(rows):
    cancelled = _cancelled([row.document for row in rows])
    out = []
    for row in rows:
        row.cancelled = row.document.pk in cancelled
        out.append(row)
        if row.cancelled:
            reversal = row.document.reversal
            out.append(Row(reversal.effective_date, reversal, f"Отмена: {row.what.lower()}", detail=reversal.note))
    return out


def _counterpart_label(counterpart, money, viewed):
    """What closed (or was closed by) the viewed document, in the words of the money report."""
    if money is None:
        return counterpart.get_kind_display()
    if money.sale_id and money.sale.document_id == viewed.pk:
        return "Оплата при продаже"
    if money.sale_id:
        return f"Оплата при продаже {money.sale.document.number}"
    if counterpart.effective_date < viewed.effective_date:
        return "Аванс"
    return "Погашение долга"


def settlement(document):
    """What closed the debt this document made, or what debts its money closed."""
    items = list(OpenItem.objects.filter(document=document))
    if not items:
        return None
    gives = any(item.side == OpenItem.Side.WE_OWE for item in items)
    if document.kind == Document.Kind.SALE:
        result = Settlement("Чем закрыт долг по продаже", "Сумма продажи", "Осталось долга")
    elif gives:
        result = Settlement("Что закрыли эти деньги", "Сумма", "Осталось авансом")
    else:
        result = Settlement("Чем закрыт этот долг", "Сумма", "Осталось долга")
    allocations = _active(Allocation.objects.filter(Q(we_owe__in=items) | Q(they_owe__in=items))).select_related(
        "we_owe__document", "they_owe__document"
    )
    pairs = []
    for allocation in allocations:
        other = allocation.they_owe if allocation.we_owe_id in {item.pk for item in items} else allocation.we_owe
        pairs.append((allocation, other.document))
    money = _money_of([other for _allocation, other in pairs])
    for allocation, other in sorted(pairs, key=lambda pair: (pair[0].effective_date, pair[1].effective_date, pair[0].pk)):
        paid = money.get(other.pk)
        what = "Продажа" if other.kind == Document.Kind.SALE else _counterpart_label(other, paid, document)
        result.rows.append(Row(allocation.effective_date, other, what, allocation.amount, how_paid(paid) if paid else ""))
    result.total = sum((item.amount for item in items), Decimal("0"))
    result.left = sum((item_remaining(item) for item in items), Decimal("0"))
    cancelled = _cancelled([row.document for row in result.rows])
    for row in result.rows:
        row.cancelled = row.document.pk in cancelled
    return result


def link_rows(user, rows):
    links = document_links(user, {row.document.pk for row in rows})
    for row in rows:
        row.url = links.get(row.document.pk)


def related_page(request, document, title, back, documents):
    """The page itself, the same for a sale and for money."""
    from django.shortcuts import render

    debt = settlement(document)
    rows = documents + (debt.rows if debt else [])
    link_rows(request.user, rows)
    return render(
        request,
        "ui/related.html",
        {"document": document, "title": title, "back": back, "documents": documents, "settlement": debt},
    )
