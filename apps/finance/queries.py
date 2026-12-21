from decimal import Decimal

from django.db.models import Q, Sum

from apps.core.quantities import MONEY
from apps.finance.models import Allocation, MoneyMove, OpenItem


def item_remaining(item):
    used = (
        Allocation.objects.filter(
            Q(we_owe=item) | Q(they_owe=item),
            reversal_of__isnull=True,
            reversal__isnull=True,
        ).aggregate(total=Sum("amount"))["total"]
        or Decimal("0")
    )
    return (item.amount - used).quantize(MONEY)


def remaining_of(items):
    """{item pk: what is left of it} for many items in one query; the same rule as item_remaining."""
    ids = {item.pk for item in items}
    used = {}
    if ids:
        allocations = Allocation.objects.filter(
            Q(we_owe_id__in=ids) | Q(they_owe_id__in=ids),
            reversal_of__isnull=True,
            reversal__isnull=True,
        ).values_list("we_owe_id", "they_owe_id", "amount")
        for we_owe_id, they_owe_id, amount in allocations:
            if we_owe_id in ids:
                used[we_owe_id] = used.get(we_owe_id, Decimal("0")) + amount
            if they_owe_id in ids and they_owe_id != we_owe_id:
                used[they_owe_id] = used.get(they_owe_id, Decimal("0")) + amount
    return {item.pk: (item.amount - used.get(item.pk, Decimal("0"))).quantize(MONEY) for item in items}


def party_position(party):
    """Open debts of one party, by kind of settlement and currency."""

    lanes = {lane: {} for lane in OpenItem.Lane.values}
    items = []
    all_items = list(OpenItem.objects.filter(party=party).order_by("effective_date", "pk"))
    remaining = remaining_of(all_items)
    for item in all_items:
        left = remaining[item.pk]
        if left <= 0:
            continue
        items.append((item, left))
        bucket = lanes[item.lane].setdefault(item.currency, {"we_owe": Decimal("0"), "they_owe": Decimal("0")})
        key = "we_owe" if item.side == OpenItem.Side.WE_OWE else "they_owe"
        bucket[key] += left
    return {
        "payable": lanes[OpenItem.Lane.PAYABLE],
        "receivable": lanes[OpenItem.Lane.RECEIVABLE],
        "accountable": lanes[OpenItem.Lane.ACCOUNTABLE],
        "group": lanes[OpenItem.Lane.GROUP],
        "loan": lanes[OpenItem.Lane.LOAN],
        "items": items,
    }


def party_amount(party, lane, side, currency):
    return party_position(party)[lane].get(currency, {}).get(side, Decimal("0"))


def money_balance(account):
    return MoneyMove.objects.filter(account=account).aggregate(total=Sum("amount_delta"))["total"] or Decimal("0")


def supplier_balances():
    """Open supplier debt and advances, split by currency.

    The remainder is the same rule as item_remaining: the posted amount minus
    allocations that are not reversals and have not themselves been reversed.
    """
    items = list(OpenItem.objects.filter(lane=OpenItem.Lane.PAYABLE).only("id", "amount", "side", "currency"))
    remaining = remaining_of(items)
    payable = {}
    advances = {}
    for item in items:
        left = remaining[item.pk]
        if left <= 0:
            continue
        bucket = payable if item.side == OpenItem.Side.WE_OWE else advances
        bucket[item.currency] = bucket.get(item.currency, Decimal("0")) + left
    return {"payable": _money_rows(payable), "advances": _money_rows(advances)}


def _money_rows(bucket):
    return [
        {"currency": currency, "amount": amount.quantize(MONEY)}
        for currency, amount in sorted(bucket.items())
    ]

