"""«Итоги месяца»: the director's figures for one month.

What was sold (by type of goods, flour by grade), what money customers paid and how (with the
sale or later, against a debt; cash, QR, transfer), all money of the month in soms, how customers'
debts moved, the biggest customers, and the flour output where the company has «Мука».
Every figure is set against the same days of the month before.

The page only reads. It counts by the rules of «Денежный поток» (apps/finance/cashflow.py) and of
the director's «Главная», so the numbers agree with those pages. Soms only: an account in another
currency is in «Денежный поток» and «Остатки денег».
"""

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Min, Sum
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone

from apps.core.models import Currency, Document
from apps.finance.cashflow import cash_flow, scope_accounts, scope_choices
from apps.finance.models import (
    CashOperation,
    MoneyAccount,
    MoneyDocument,
    MoneyMove,
    OpenItem,
    PaymentMethod,
)
from apps.inventory.models import ItemKind, Product
from apps.sales.models import SaleLine
from apps.ui.director import flour_output
from apps.ui.formatting import format_money, format_qty
from apps.ui.http import erp_page
from apps.ui.sections import FLOUR, enabled

ZERO = Decimal("0")
MONTHS = ("январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь")
OF_MONTH = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря")
TO_MONTH = ("январю", "февралю", "марту", "апрелю", "маю", "июню", "июлю", "августу", "сентябрю", "октябрю", "ноябрю", "декабрю")

# The grade of flour is written in the product's name: «1/С Сонун 50 кг», «2/C Мариям 50 кг»,
# «Высший/C Мариям 10 кг», «Мука в/с 50 кг», «Мука Мариям 1 с 10 кг». Latin C and Cyrillic С alike.
GRADES = (
    ("высший сорт", re.compile(r"(?<!\w)(?:в\s*/\s*с(?!\w)|высш\w*)", re.IGNORECASE)),
    ("первый сорт", re.compile(r"(?<!\w)(?:1\s*/\s*[cс](?!\w)|1\s*с(?:орт)?(?!\w)|перв\w*\s+сорт)", re.IGNORECASE)),
    ("второй сорт", re.compile(r"(?<!\w)(?:2\s*/\s*[cс](?!\w)|2\s*с(?:орт)?(?!\w)|втор\w*\s+сорт)", re.IGNORECASE)),
)
METHODS = (PaymentMethod.CASH, PaymentMethod.QR, PaymentMethod.TRANSFER)
METHOD_LABELS = {PaymentMethod.CASH: "Наличные", PaymentMethod.QR: "QR", PaymentMethod.TRANSFER: "Перевод на счёт"}
TOP_CUSTOMERS = 10


def flour_grade(name):
    """«первый сорт» for «1/С Сонун 50 кг»; None when the name names no grade."""
    for grade, pattern in GRADES:
        if pattern.search(name or ""):
            return grade
    return None


# ---------- the period ----------


@dataclass(frozen=True)
class Period:
    start: date
    end: date

    @property
    def days(self):
        return (self.end - self.start).days + 1


def _month_end(day):
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def month_period(year, month, today):
    """The month, up to today while it lasts."""
    start = date(year, month, 1)
    return Period(start, min(_month_end(start), max(today, start)))


def before(period):
    """The same days of the month before: 1–21 November for 1–21 December, a whole month for a whole one."""
    last = period.start - timedelta(days=1)
    start = last.replace(day=1)
    if period.end == _month_end(period.start):
        return Period(start, last)
    return Period(start, min(start + timedelta(days=period.days - 1), last))


def period_words(period):
    """«1–21 декабря 2026» or «декабрь 2026»."""
    if period.start.day == 1 and period.end == _month_end(period.start):
        return f"{MONTHS[period.start.month - 1]} {period.start.year}"
    return f"{period.start.day}–{period.end.day} {OF_MONTH[period.start.month - 1]} {period.start.year}"


def compared_words(period):
    """«к 1–21 ноября» or «к ноябрю»."""
    if period.start.day == 1 and period.end == _month_end(period.start):
        return f"к {TO_MONTH[period.start.month - 1]}"
    return f"к {period.start.day}–{period.end.day} {OF_MONTH[period.start.month - 1]}"


def change(now, then):
    """Per cent from ``then`` to ``now``, whole; None when there was nothing to compare with."""
    if not then:
        return None
    return int(((now - then) / abs(then) * 100).quantize(Decimal("1")))


def tons_text(kg):
    """1 234 567 kg → «1 234,6»."""
    tons = (Decimal(kg or 0) / 1000).quantize(Decimal("0.1"))
    whole, frac = f"{tons:,.1f}".split(".")
    return f"{whole.replace(',', ' ')},{frac}"


# ---------- sales ----------


def _weight(product, quantity):
    if product.unit == Product.Unit.BAG and product.unit_weight_kg:
        return quantity * product.unit_weight_kg
    if product.unit == Product.Unit.KG:
        return quantity
    return None


def _bags(product, line):
    if product.unit == Product.Unit.BAG:
        return int(line.quantity)
    return line.bags


def _sale_lines(period):
    return SaleLine.objects.filter(
        sale__document__state=Document.State.POSTED,
        sale__document__reversal__isnull=True,
        sale__document__effective_date__gte=period.start,
        sale__document__effective_date__lte=period.end,
    ).select_related("product__category", "sale")


def _group_of(product):
    category = product.category
    grade = flour_grade(product.name) if category.kind == ItemKind.FINISHED else None
    order = next((index for index, (name, _pattern) in enumerate(GRADES) if name == grade), len(GRADES))
    label = f"{category.name}, {grade}" if grade else category.name
    return (category.pk, order), label, category


def _new_figures():
    return {"amount": ZERO, "weight": ZERO, "has_weight": False, "bags": 0, "quantity": ZERO}


def _add(figures, product, line):
    figures["amount"] += line.amount
    figures["quantity"] += line.quantity
    weight = _weight(product, line.quantity)
    if weight is not None:
        figures["weight"] += weight
        figures["has_weight"] = True
    figures["bags"] += _bags(product, line) or 0


def _sales_by_product(period):
    products, groups, customers = {}, {}, {}
    total = _new_figures()
    invoices = set()
    for line in _sale_lines(period):
        product = line.product
        key, label, category = _group_of(product)
        group = groups.setdefault(key, {"key": key, "label": label, "category": category, **_new_figures()})
        row = products.setdefault(product.pk, {"product": product, "group": key, **_new_figures()})
        customer = customers.setdefault(line.sale.customer_id, {"customer_id": line.sale.customer_id, **_new_figures()})
        for figures in (row, group, total, customer):
            _add(figures, product, line)
        invoices.add(line.sale_id)
    return {"products": products, "groups": groups, "total": total, "customers": customers, "invoices": len(invoices)}


def _quantity_text(product, row):
    if product.unit == Product.Unit.BAG:
        return f"{row['bags']:,} меш.".replace(",", " ")
    unit = {Product.Unit.KG: "кг", Product.Unit.PCS: "шт"}.get(product.unit, product.get_unit_display())
    text = f"{format_qty(row['quantity'])} {unit}"
    if row["bags"]:
        text += f" ({row['bags']:,} меш.)".replace(",", " ")
    return text


def _price_text(product, row):
    """Average price of the month: per sack, per kilogram or per piece."""
    if not row["quantity"]:
        return "—"
    price = (row["amount"] / row["quantity"]).quantize(Decimal("0.01"))
    unit = {Product.Unit.BAG: "меш.", Product.Unit.KG: "кг", Product.Unit.PCS: "шт"}.get(product.unit, product.get_unit_display())
    return f"{format_money(price)} / {unit}"


def _share(part, whole):
    return (part / whole * 100).quantize(Decimal("0.1")) if whole else ZERO


def sales_table(now, then):
    """Groups (type of goods; flour by grade) with their products, this period against the one before."""
    total = now["total"]["amount"]
    groups = []
    keys = set(now["groups"]) | set(then["groups"])
    for key in keys:
        current = now["groups"].get(key)
        earlier = then["groups"].get(key)
        base = current or earlier
        rows = []
        for row in now["products"].values():
            if row["group"] != key:
                continue
            product = row["product"]
            past = then["products"].get(product.pk, {}).get("amount", ZERO)
            rows.append(
                {
                    "product": product,
                    "quantity": _quantity_text(product, row),
                    "weight": tons_text(row["weight"]) if row["has_weight"] else "—",
                    "amount": row["amount"],
                    "price": _price_text(product, row),
                    "share": _share(row["amount"], total),
                    "before": past,
                    "change": change(row["amount"], past),
                }
            )
        rows.sort(key=lambda row: -row["amount"])
        amount = current["amount"] if current else ZERO
        weight = current["weight"] if current else ZERO
        groups.append(
            {
                "label": base["label"],
                "finished": base["category"].kind == ItemKind.FINISHED,
                "category": base["category"].pk,
                "order": key[1],
                "rows": rows,
                "bags": current["bags"] if current else 0,
                "weight": tons_text(weight) if current and current["has_weight"] else "—",
                "weight_kg": weight,
                "amount": amount,
                "price_kg": format_money((amount / weight).quantize(Decimal("0.01"))) if weight else "",
                "share": _share(amount, total),
                "before": earlier["amount"] if earlier else ZERO,
                "change": change(amount, earlier["amount"] if earlier else ZERO),
            }
        )
    # Finished goods first; a type of goods by what it brought; flour by grade within it.
    by_category = {}
    for group in groups:
        by_category[group["category"]] = by_category.get(group["category"], ZERO) + group["amount"]
    groups.sort(key=lambda g: (not g["finished"], -by_category[g["category"]], g["category"], g["order"]))
    return groups


# ---------- money ----------


def _money_of(moves):
    ids = {move.document.reverses_id if move.document.kind == Document.Kind.REVERSAL else move.document_id for move in moves}
    return {money.document_id: money for money in MoneyDocument.objects.filter(document_id__in=ids)}


def customer_money(period):
    """Money from customers in soms by when (with the sale or later) and how (cash, QR, transfer).

    A cancelled payment counts with a minus on the day of its cancellation, as in «Денежный поток».
    """
    moves = list(
        MoneyMove.objects.filter(
            account__currency=Currency.KGS,
            effective_date__gte=period.start,
            effective_date__lte=period.end,
            operation__effect=CashOperation.Effect.RECEIVE_FROM_PARTY,
        ).select_related("document", "account")
    )
    money = _money_of(moves)
    cells = {(when, method): ZERO for when in ("sale", "later") for method in METHODS}
    by_customer = {}
    for move in moves:
        source = move.document.reverses_id if move.document.kind == Document.Kind.REVERSAL else move.document_id
        doc = money.get(source)
        if doc is None:
            continue
        when = "sale" if doc.sale_id else "later"
        method = doc.payment_method or (
            PaymentMethod.CASH if move.account.kind == MoneyAccount.Kind.CASH else PaymentMethod.TRANSFER
        )
        cells[(when, method)] += move.amount_delta
        party = by_customer.setdefault(doc.party_id, {"sale": ZERO, "later": ZERO})
        party[when] += move.amount_delta
    rows = [
        {
            "label": METHOD_LABELS[method],
            "method": method,
            "sale": cells[("sale", method)],
            "later": cells[("later", method)],
            "total": cells[("sale", method)] + cells[("later", method)],
        }
        for method in METHODS
    ]
    totals = {
        "sale": sum((row["sale"] for row in rows), ZERO),
        "later": sum((row["later"] for row in rows), ZERO),
    }
    totals["total"] = totals["sale"] + totals["later"]
    return {"rows": rows, "totals": totals, "by_customer": by_customer}


def all_money(period):
    """Every account in soms: «Денежный поток» for «Все кассы и банки — KGS»."""
    accounts, _choices = scope_choices()
    return cash_flow(scope_accounts("all", accounts), period.start, period.end)


# ---------- customers' debts ----------


def customer_positions(day):
    """{customer: what they owe us (+) or paid ahead (−)} in soms at the end of ``day``.

    Debts and payments of the customers' account, a cancellation as its opposite: the same balance
    as «Покупатели и долги» (debt there, advance there).
    """
    rows = (
        OpenItem.objects.filter(
            lane=OpenItem.Lane.RECEIVABLE,
            currency=Currency.KGS,
            party__is_customer=True,
            effective_date__lte=day,
        )
        .values("party_id", "side")
        .annotate(total=Sum("amount"))
    )
    positions = {}
    for row in rows:
        sign = 1 if row["side"] == OpenItem.Side.THEY_OWE else -1
        positions[row["party_id"]] = positions.get(row["party_id"], ZERO) + sign * row["total"]
    return positions


def _debt_summary(positions):
    debts = [value for value in positions.values() if value > 0]
    advances = [-value for value in positions.values() if value < 0]
    return {
        "net": sum(positions.values(), ZERO),
        "debt": sum(debts, ZERO),
        "debtors": len(debts),
        "advance": sum(advances, ZERO),
        "ahead": len(advances),
    }


def debt_movement(period, sold, money):
    start = _debt_summary(customer_positions(period.start - timedelta(days=1)))
    end_positions = customer_positions(period.end)
    end = _debt_summary(end_positions)
    on_credit = sold - money["totals"]["sale"]
    repaid = money["totals"]["later"]
    other = end["net"] - start["net"] - on_credit + repaid
    return {
        "start": start,
        "start_day": period.start - timedelta(days=1),
        "end": end,
        "on_credit": on_credit,
        "repaid": repaid,
        "other": other,
        "positions": end_positions,
    }


# ---------- the whole report ----------


def _top_customers(now, money, positions):
    from apps.core.models import Party

    rows = sorted(now["customers"].values(), key=lambda row: -row["amount"])
    names = dict(Party.objects.filter(pk__in=[row["customer_id"] for row in rows]).values_list("pk", "name"))
    total = now["total"]["amount"]
    top = []
    for row in rows[:TOP_CUSTOMERS]:
        paid = money["by_customer"].get(row["customer_id"], {})
        top.append(
            {
                "party_id": row["customer_id"],
                "name": names.get(row["customer_id"], "—"),
                "weight": tons_text(row["weight"]) if row["has_weight"] else "—",
                "amount": row["amount"],
                "share": _share(row["amount"], total),
                "paid_at_sale": paid.get("sale", ZERO),
                "paid_later": paid.get("later", ZERO),
                "debt": max(positions.get(row["customer_id"], ZERO), ZERO),
            }
        )
    rest = rows[TOP_CUSTOMERS:]
    others = None
    if rest:
        amount = sum((row["amount"] for row in rest), ZERO)
        others = {"count": len(rest), "amount": amount, "share": _share(amount, total)}
    return {"rows": top, "others": others, "count": len(rows)}


def month_report_figures(year, month, today):
    period = month_period(year, month, today)
    earlier = before(period)
    now, then = _sales_by_product(period), _sales_by_product(earlier)
    money, money_then = customer_money(period), customer_money(earlier)
    groups = sales_table(now, then)
    debts = debt_movement(period, now["total"]["amount"], money)
    cash = all_money(period)
    finished = [group for group in groups if group["finished"] and group["amount"]]
    by_type = {}
    for group in finished:
        name = group["label"].split(",")[0]
        by_type[name] = by_type.get(name, ZERO) + group["weight_kg"]
    output = None
    if enabled(FLOUR):
        output = {"now": flour_output(period.start, period.end), "then": flour_output(earlier.start, earlier.end)}
        output["change"] = change(Decimal(output["now"]["tons"]), Decimal(output["then"]["tons"]))
        output["tons"] = tons_text(output["now"]["tons"] * 1000)
    return {
        "period": period,
        "before": earlier,
        "words": period_words(period),
        "compared": compared_words(earlier),
        "running": period.end < _month_end(period.start),
        "sales": {
            "groups": groups,
            "amount": now["total"]["amount"],
            "before": then["total"]["amount"],
            "change": change(now["total"]["amount"], then["total"]["amount"]),
            "weight": tons_text(now["total"]["weight"]),
            "bags": now["total"]["bags"],
            "invoices": now["invoices"],
            "by_type": [{"label": name, "tons": tons_text(kg)} for name, kg in by_type.items()],
        },
        "money": money,
        "money_change": change(money["totals"]["total"], money_then["totals"]["total"]),
        "money_before": money_then["totals"]["total"],
        "debts": debts,
        # What customers owe (as on «Главная»), without advances: end against start.
        "debt_change": debts["end"]["debt"] - debts["start"]["debt"],
        "cash": cash,
        "customers": _top_customers(now, money, debts["positions"]),
        "output": output,
    }


# ---------- the page ----------


def _first_month(today):
    first = Document.objects.filter(state=Document.State.POSTED).aggregate(first=Min("effective_date"))["first"]
    first = (first or today).replace(day=1)
    return min(first, today.replace(day=1))


def _chosen(value, today):
    try:
        year, month = (int(part) for part in (value or "").split("-"))
        return date(year, month, 1)
    except ValueError:
        return today.replace(day=1)


def _shift(day, months):
    index = day.year * 12 + day.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


@erp_page
def month_report(request):
    today = timezone.localdate()
    chosen = _chosen(request.GET.get("month"), today)
    first, current = _first_month(today), today.replace(day=1)
    chosen = min(max(chosen, first), current)
    report = month_report_figures(chosen.year, chosen.month, today)
    months = []
    day = current
    while day >= first and len(months) < 60:
        months.append({"value": f"{day:%Y-%m}", "label": f"{MONTHS[day.month - 1].capitalize()} {day.year}"})
        day = _shift(day, -1)
    period = report["period"]
    span = f"date_from={period.start:%d/%m/%Y}&date_to={period.end:%d/%m/%Y}"
    return render(
        request,
        "ui/report_month.html",
        {
            "report": report,
            "months": months,
            "chosen": f"{chosen:%Y-%m}",
            "previous": f"{_shift(chosen, -1):%Y-%m}" if chosen > first else "",
            "next": f"{_shift(chosen, 1):%Y-%m}" if chosen < current else "",
            "cashflow_url": f"{reverse('report_cashflow')}?account=all&{span}",
            "cash_in_url": f"{reverse('cash_in')}?account=all&kind=customers&{span}",
            "sales_url": reverse("sale_list"),
        },
    )
