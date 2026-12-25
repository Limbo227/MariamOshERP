"""The report «Дебиторы»: what every party owed at the start, what changed in the period, what is owed at the end.

Columns: goods (sales, receipts), money given, money received, other (openings entered later, offsets).
Plus means the party owes us, minus means we owe the party. «Подотчёт» is not here: it is money of our
own people, not a debt between companies.

Each tab counts its own settlement, as 1C keeps them apart: «Покупатели» the customers' debts,
«Поставщики» the suppliers', «Займы» the loans. A company of the group is one line in its own tab with
everything we have with it. «Все» puts every settlement of a party in one line.

A cancelled document stays in the period with its cancellation, so the two add up to nothing.
"""

from dataclasses import dataclass
from decimal import Decimal

from apps.core.models import Document, Party
from apps.finance.models import OpenItem

ZERO = Decimal("0")
LANES = (OpenItem.Lane.RECEIVABLE, OpenItem.Lane.PAYABLE, OpenItem.Lane.GROUP, OpenItem.Lane.LOAN)

TABS = {
    "all": "Все",
    "customers": "Покупатели",
    "group": "Предприятия группы",
    "suppliers": "Поставщики",
    "loans": "Займы",
}
LANE_TABS = {
    OpenItem.Lane.RECEIVABLE: "customers",
    OpenItem.Lane.PAYABLE: "suppliers",
    OpenItem.Lane.LOAN: "loans",
    OpenItem.Lane.GROUP: "group",
}


def item_tab(party, lane):
    """The tab a settlement belongs to. A company of the group keeps all of them in its own tab."""
    return "group" if party.is_group else LANE_TABS[lane]


def tab_lanes(party, tabs):
    """The settlements of a party that the tabs `tabs` show."""
    return {lane for lane in LANES if item_tab(party, lane) in tabs}


@dataclass
class Line:
    party: Party
    currency: str
    tab: str = "all"
    opening: Decimal = ZERO
    goods: Decimal = ZERO  # + we sold or shipped to them, − they delivered to us
    given: Decimal = ZERO  # money we gave: +
    received: Decimal = ZERO  # money we got: −
    other: Decimal = ZERO  # opening balances entered later, offsets
    url: str = ""

    @property
    def closing(self):
        return self.opening + self.goods + self.given + self.received + self.other

    @property
    def shown(self):
        """Worth a line: something owed at either end or something moved."""
        return bool(self.opening or self.goods or self.given or self.received or self.other or self.closing)

    def add(self, other):
        for name in ("opening", "goods", "given", "received", "other"):
            setattr(self, name, getattr(self, name) + getattr(other, name))


def _column(kind, side):
    if kind == Document.Kind.MONEY:
        return "given" if side == OpenItem.Side.THEY_OWE else "received"
    if kind in (Document.Kind.OPENING, Document.Kind.SETTLEMENT):
        return "other"
    return "goods"


def _items(end, party=None, lanes=LANES):
    rows = OpenItem.objects.filter(lane__in=lanes, effective_date__lte=end)
    if party is not None:
        rows = rows.filter(party=party)
    return rows.values(
        "pk",
        "party_id",
        "currency",
        "lane",
        "side",
        "amount",
        "effective_date",
        "memo",
        "document_id",
        "document__number",
        "document__kind",
        "document__note",
        "document__reverses__kind",
        "document__reverses_id",
    ).order_by("effective_date", "pk")


def classify(row, start):
    """(column, signed amount) of an open item for a period that starts on `start`."""
    signed = row["amount"] if row["side"] == OpenItem.Side.THEY_OWE else -row["amount"]
    kind = row["document__kind"]
    if row["effective_date"] < start or (kind == Document.Kind.OPENING and row["effective_date"] == start):
        return "opening", signed
    if kind == Document.Kind.REVERSAL:
        # A cancellation goes to the column of what it cancels: money received and its cancellation stay in «Получили».
        original = row["document__reverses__kind"]
        side = OpenItem.Side.WE_OWE if row["side"] == OpenItem.Side.THEY_OWE else OpenItem.Side.THEY_OWE
        return _column(original, side), signed
    return _column(kind, row["side"]), signed


def _order(lines):
    return sorted(lines, key=lambda line: (line.currency != "KGS", line.currency, -abs(line.closing), line.party.name))


def debtors(start, end, *, q=""):
    """One line per party, currency and tab (item_tab), for every party with a debt or a movement."""
    lines = {}
    rows = list(_items(end))
    parties = Party.objects.in_bulk({row["party_id"] for row in rows})
    for row in rows:
        party = parties[row["party_id"]]
        if q and q.lower() not in party.name.lower():
            continue
        tab = item_tab(party, row["lane"])
        key = (party.pk, row["currency"], tab)
        line = lines.get(key)
        if line is None:
            line = lines[key] = Line(party=party, currency=row["currency"], tab=tab)
        column, signed = classify(row, start)
        setattr(line, column, getattr(line, column) + signed)
    return _order(line for line in lines.values() if line.shown)


def together(lines):
    """The tab «Все»: every line of a party in one."""
    result = {}
    for line in lines:
        key = (line.party.pk, line.currency)
        if key not in result:
            result[key] = Line(party=line.party, currency=line.currency)
        result[key].add(line)
    return _order(line for line in result.values() if line.shown)


def totals(lines):
    """One line of totals per currency, soms first."""
    result = {}
    for line in lines:
        result.setdefault(line.currency, Line(party=None, currency=line.currency)).add(line)
    return [result[currency] for currency in sorted(result, key=lambda c: (c != "KGS", c))]


def statement(party, start, end, currency="KGS", lanes=LANES):
    """A party's documents in the period with the running balance: an act of reconciliation."""
    opening = ZERO
    rows = []
    for row in _items(end, party, lanes):
        if row["currency"] != currency:
            continue
        column, signed = classify(row, start)
        if column == "opening":
            opening += signed
            continue
        rows.append({**row, "column": column, "signed": signed})
    balance = opening
    for row in rows:
        balance += row["signed"]
        row["balance"] = balance
    return opening, rows, balance


def group_statement(party, start, end, currency):
    """Read-only. One open item per settlement effect, never add the MoneyMove a second time."""
    from apps.finance.models import MoneyAccount, MoneyDocument

    lanes = (OpenItem.Lane.GROUP, OpenItem.Lane.RECEIVABLE, OpenItem.Lane.PAYABLE)
    opening, rows, closing = statement(party, start, end, currency=currency, lanes=lanes)
    sources = {r["document__reverses_id"] or r["document_id"] for r in rows}
    accounts = dict(MoneyDocument.objects.filter(document_id__in=sources)
                    .values_list("document_id", "account__kind"))
    totals = dict.fromkeys(("goods_out", "goods_in", "money_out", "money_in",
                           "cash_out", "cash_in", "bank_out", "bank_in"), ZERO)
    labels = {Document.Kind.RECEIPT: "Приёмка", Document.Kind.ISSUE: "Передача товара",
              Document.Kind.SALE: "Продажа", Document.Kind.OPENING: "Начальный остаток",
              Document.Kind.SETTLEMENT: "Зачёт"}
    for row in rows:
        original = row["document__reverses_id"]
        source = original or row["document_id"]
        kind = row["document__reverses__kind"] or row["document__kind"]
        amount = row["signed"]
        row["source"] = source
        row["type"] = "other"
        label = labels.get(kind, row["memo"])
        if row["column"] != "other":
            # Show a reversal as negative turnover on the same side, even in a later period.
            out = (amount > 0) != bool(original)
            side = "out" if out else "in"
            value = amount if out else -amount
            if kind == Document.Kind.MONEY:
                row["type"] = "money"
                cash = accounts.get(source) == MoneyAccount.Kind.CASH
                label = "Касса" if cash else "Банк"
                totals[("cash_" if cash else "bank_") + side] += value
            else:
                row["type"] = "goods"
            totals[row["type"] + "_" + side] += value
            row[side] = value
        else:
            row["out" if amount > 0 else "in"] = abs(amount)
        row["label"] = ("Сторно · " if original else "") + label
    return opening, rows, closing, totals
