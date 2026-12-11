"""Figures for the director at the top of «Главная». Every currency is kept apart."""

from decimal import Decimal

from django.db.models import Sum
from django.urls import reverse
from django.utils import timezone

from apps.core.models import Currency, Party
from apps.finance.models import BankLine, CashOperation, MoneyAccount, MoneyMove
from apps.finance.queries import money_balance, party_amount, supplier_balances
from apps.inventory.models import Product
from apps.procurement.models import Shipment
from apps.production.models import OutputLine
from apps.quality.models import FlourCheck, WagonAnalysis
from apps.quality.services import flour_status
from apps.sales.models import SaleLine
from apps.ui.sections import FLOUR, RAW, enabled

ZERO = Decimal("0")
# Moving money between our own accounts is neither income nor spending.
OWN_MOVES = (CashOperation.Effect.TRANSFER, CashOperation.Effect.CONVERT)


def _weight(product, quantity):
    if product.unit == Product.Unit.BAG and product.unit_weight_kg:
        return quantity * product.unit_weight_kg
    if product.unit == Product.Unit.KG:
        return quantity
    return ZERO


def _flour_output(since, until):
    lines = OutputLine.objects.filter(
        report__document__effective_date__gte=since,
        report__document__effective_date__lte=until,
        report__document__state="POSTED",
        report__document__reversal__isnull=True,
        product__category__code="FLOUR",
    ).select_related("product")
    weight = ZERO
    bags = 0
    for line in lines:
        weight += _weight(line.product, line.quantity)
        if line.product.unit == Product.Unit.BAG:
            bags += int(line.quantity)
        elif line.bags:
            bags += line.bags
    return {"tons": weight / 1000, "bags": bags}


def _sales(since, until):
    lines = SaleLine.objects.filter(
        sale__document__effective_date__gte=since,
        sale__document__effective_date__lte=until,
        sale__document__state="POSTED",
        sale__document__reversal__isnull=True,
    )
    total = lines.aggregate(total=Sum("amount"))["total"] or ZERO
    return {"amount": total, "count": lines.values("sale_id").distinct().count()}


def _money_today(day):
    moves = MoneyMove.objects.filter(
        effective_date=day, account__currency=Currency.KGS, document__reversal__isnull=True
    ).exclude(operation__effect__in=OWN_MOVES).exclude(document__kind="REVERSAL")
    came = moves.filter(amount_delta__gt=0).aggregate(total=Sum("amount_delta"))["total"] or ZERO
    went = moves.filter(amount_delta__lt=0).aggregate(total=Sum("amount_delta"))["total"] or ZERO
    return {"in": came, "out": -went}


def _customer_debt():
    total = ZERO
    count = 0
    for party in Party.objects.filter(is_customer=True):
        debt = party_amount(party, "receivable", "they_owe", Currency.KGS)
        if debt > 0:
            total += debt
            count += 1
    return {"amount": total, "count": count}


def _attention(day):
    items = []
    if enabled(RAW):
        items += _raw_attention(day)
    if enabled(FLOUR):
        items += _flour_attention(day)
    for account in MoneyAccount.objects.filter(kind=MoneyAccount.Kind.BANK, active=True):
        new = BankLine.objects.filter(account=account, status=BankLine.Status.NEW).count()
        if new:
            items.append(
                {
                    "level": "warn",
                    "title": f"Выписка банка: {new} строк не разобрано",
                    "note": account.name,
                    "url": reverse("bank_statements") + f"?account={account.pk}",
                }
            )
    return items


def _raw_attention(day):
    items = []
    waiting = Shipment.objects.filter(status=Shipment.Status.DRAFT, arrival_date__isnull=False).order_by("arrival_date")
    for shipment in waiting[:5]:
        items.append(
            {
                "level": "warn",
                "title": f"Поставка №{shipment.pk} прибыла {shipment.arrival_date:%d/%m/%Y}, не проведена",
                "note": f"{shipment.wagon_count} ваг., вес по документам {shipment.quantity:,.0f} кг".replace(",", " "),
                "url": reverse("shipment_detail", args=[shipment.pk]),
            }
        )
    analysed = set(WagonAnalysis.objects.values_list("shipment_id", "wagon_number"))
    recent = Shipment.objects.filter(arrival_date__gte=day.replace(day=1)).prefetch_related("wagons")
    pending = sum(1 for s in recent for w in s.wagons.all() if (s.pk, w.wagon_number) not in analysed)
    if pending:
        items.append(
            {
                "level": "warn",
                "title": f"Вагоны без анализа лаборатории: {pending}",
                "note": "Поставки этого месяца",
                "url": reverse("lab_wagons") + "?status=waiting",
            }
        )
    return items


def _flour_attention(day):
    items = []
    for check in FlourCheck.objects.filter(checked_on=day):
        if flour_status(check)["kind"] == "bad":
            items.append(
                {
                    "level": "bad",
                    "title": f"Проба муки {check.get_grade_display()} {check.checked_at:%H:%M}: отклонение",
                    "note": check.decision or "Решение технолога не записано",
                    "url": reverse("lab_flour") + f"?day={day:%Y-%m-%d}",
                }
            )
    return items


def director_figures():
    day = timezone.localdate()
    month = day.replace(day=1)
    balances = supplier_balances()
    return {
        "day": day,
        "output_today": _flour_output(day, day) if enabled(FLOUR) else None,
        "output_month": _flour_output(month, day) if enabled(FLOUR) else None,
        "sales_today": _sales(day, day),
        "sales_month": _sales(month, day),
        "money_today": _money_today(day),
        "customer_debt": _customer_debt(),
        "payables": balances["payable"],
        "advances": balances["advances"],
        "accounts": [
            {"account": account, "balance": money_balance(account)}
            for account in MoneyAccount.objects.filter(active=True).order_by("kind", "currency", "name")
        ],
        "attention": _attention(day),
    }
