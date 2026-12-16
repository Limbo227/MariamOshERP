"""Goods of a month spread over the month's invoices.

1C gives the goods of a customer only per month (product, quantity, revenue), and the invoices
only as a date and a sum. Every invoice keeps its date and its exact sum; the month's goods are
laid out along the same sums in invoice order. Quantities are whole numbers, and each product's
total and each invoice's total come out exactly as in 1C. Prices inside one invoice may differ a
little from the real ones.
"""

from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from apps.core.quantities import line_amount

CENT = Decimal("0.01")
PRICE = Decimal("0.0001")


class AllocationError(ValueError):
    pass


def _whole(value):
    return int(value.to_integral_value(rounding=ROUND_HALF_UP))


def allocate(invoices, products):
    """invoices: [(key, amount)] in date order. products: [(product, quantity, revenue)].

    Returns {key: [(product, quantity, amount)]}: the goods of each invoice.
    """
    total = sum((amount for _key, amount in invoices), Decimal("0"))
    revenue = sum((rev for _p, _q, rev in products), Decimal("0"))
    if total != revenue:
        raise AllocationError(f"Сумма накладных {total} не равна выручке за товары {revenue}.")
    lines = {key: [] for key, _amount in invoices}
    if not invoices:
        return lines
    start = Decimal("0")
    bounds = []
    for key, amount in invoices:
        bounds.append((key, start, start + amount))
        start += amount
    left = Decimal("0")
    for product, quantity, rev in products:
        if quantity <= 0 or rev <= 0:
            raise AllocationError(f"«{product}»: количество {quantity}, выручка {rev}.")
        price = rev / quantity

        def units(offset, product_rev=rev, product_qty=quantity, product_price=price):
            if offset >= product_rev:
                return _whole(product_qty)
            return min(_whole(offset / product_price), _whole(product_qty))

        right = left + rev
        for key, low, high in bounds:
            lo, hi = max(low, left), min(high, right)
            if hi <= lo:
                continue
            count = units(hi - left) - units(lo - left)
            lines[key].append([product, count, hi - lo])
        left = right
    for key, _amount in invoices:
        _fold_empty(lines[key])
    _give_empty_invoices_a_unit(lines)
    return {key: [tuple(row) for row in rows if row[1] > 0] for key, rows in lines.items()}


def _fold_empty(rows):
    """A slice too small for one unit adds its money to the biggest line of the same invoice."""
    keep = [row for row in rows if row[1] > 0]
    if not keep:
        return
    biggest = max(keep, key=lambda row: row[1])
    for row in rows:
        if row[1] == 0 and row[2] > 0:
            biggest[2] += row[2]
            row[2] = Decimal("0")


def _give_empty_invoices_a_unit(lines):
    """An invoice smaller than one unit of anything takes one unit from the invoice that has most of it."""
    for key, rows in lines.items():
        if any(row[1] > 0 for row in rows):
            continue
        money = sum((row[2] for row in rows), Decimal("0"))
        donor = None
        for other_key, other_rows in lines.items():
            if other_key == key:
                continue
            for row in other_rows:
                if row[1] >= 2 and (donor is None or row[1] > donor[1]):
                    donor = row
        if donor is None:
            raise AllocationError("Накладная меньше одной единицы товара, и взять товар не у кого.")
        donor[1] -= 1
        for row in rows:
            row[2] = Decimal("0")
        rows.append([donor[0], 1, money])


def priced(quantity, amount):
    """[(quantity, price, amount)] for one product of an invoice so that amount = quantity × price exactly.

    One line when the price divides evenly, otherwise the last unit carries the remainder.
    """
    quantity = Decimal(quantity)
    amount = Decimal(amount).quantize(CENT)
    if quantity <= 0 or amount <= 0:
        raise AllocationError("Количество и сумма должны быть больше нуля.")
    price = (amount / quantity).quantize(PRICE, rounding=ROUND_HALF_UP)
    if price > 0 and line_amount(quantity, price) == amount:
        return [(quantity, price, amount)]
    if quantity == 1:
        return [(quantity, amount, amount)]
    price = (amount / quantity).quantize(PRICE, rounding=ROUND_DOWN)
    first = line_amount(quantity - 1, price)
    rest = amount - first
    while rest <= 0 and price > PRICE:
        price -= PRICE
        first = line_amount(quantity - 1, price)
        rest = amount - first
    if price <= 0 or rest <= 0:
        raise AllocationError(f"Сумма {amount} слишком мала для {quantity} единиц.")
    return [(quantity - 1, price, first), (Decimal("1"), rest, rest)]
