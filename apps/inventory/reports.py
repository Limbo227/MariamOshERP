"""The report «Движение запасов»: every warehouse, under it every product: at the start, in, out, at the end.

Quantities are in the product's own unit. A cancellation counts on the side of what it cancels, with a
minus: a cancelled receipt lowers «Приход», so the start plus in minus out is still the end.

With a party chosen only the goods that came from it or went to it are counted: receipts from a
supplier, shipments to a customer. Balances are not a party's, so they are left empty then.
"""

from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import Q

from apps.core.models import Document
from apps.inventory.models import StockMove

ZERO = Decimal("0")


@dataclass
class Line:
    product_id: int
    name: str
    unit: str
    opening: Decimal = ZERO
    incoming: Decimal = ZERO
    outgoing: Decimal = ZERO

    @property
    def closing(self):
        return self.opening + self.incoming - self.outgoing


@dataclass
class Store:
    warehouse_id: int
    name: str
    lines: list = field(default_factory=list)


def _party_filter(party):
    own = Q(document__issue__customer=party) | Q(document__receipt__supplier=party)
    cancelled = Q(document__reverses__issue__customer=party) | Q(document__reverses__receipt__supplier=party)
    return own | cancelled


def stock_movement(start, end, *, warehouse=None, product=None, category=None, party=None):
    moves = StockMove.objects.filter(effective_date__lte=end)
    if warehouse is not None:
        moves = moves.filter(location__warehouse=warehouse)
    if product is not None:
        moves = moves.filter(product=product)
    if category is not None:
        moves = moves.filter(product__category=category)
    if party is not None:
        moves = moves.filter(_party_filter(party), effective_date__gte=start)
    rows = moves.values(
        "qty_delta",
        "effective_date",
        "document__kind",
        "product_id",
        "product__name",
        "product__unit",
        "location__warehouse_id",
        "location__warehouse__name",
    )
    stores = {}
    for move in rows:
        store = stores.get(move["location__warehouse_id"])
        if store is None:
            store = stores[move["location__warehouse_id"]] = Store(move["location__warehouse_id"], move["location__warehouse__name"])
            store.index = {}
        line = store.index.get(move["product_id"])
        if line is None:
            line = store.index[move["product_id"]] = Line(move["product_id"], move["product__name"], move["product__unit"])
        delta = move["qty_delta"]
        if move["effective_date"] < start:
            line.opening += delta
            continue
        cancelling = move["document__kind"] == Document.Kind.REVERSAL
        if (delta > 0) != cancelling:
            line.incoming += delta
        else:
            line.outgoing -= delta
    result = []
    for store in sorted(stores.values(), key=lambda store: store.name):
        store.lines = sorted(
            (line for line in store.index.values() if line.opening or line.incoming or line.outgoing),
            key=lambda line: line.name,
        )
        del store.index
        if store.lines:
            result.append(store)
    return result
