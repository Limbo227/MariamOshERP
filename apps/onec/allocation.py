"""A product line of a 1C invoice as a sale line: quantity × price = amount exactly.

1C gives the quantity and the sum of each product of an invoice. The price is the sum divided by
the quantity. When no price of four decimals gives the sum exactly (a day's retail sold at several
prices), the line becomes two: all units but one at the price, the last unit carries the rest. The
loader writes that into the sale's comment and lists it, so the person sees it.
"""

from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from apps.core.quantities import line_amount

CENT = Decimal("0.01")
PRICE = Decimal("0.0001")


class AllocationError(ValueError):
    pass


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
