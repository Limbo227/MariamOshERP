"""The report «Продажи»: what was sold in a period, by customer and its goods or by product and its customers.

Quantity is in the product's own unit (sacks, kilograms), weight in tonnes, revenue in soms. A customer's
line also says how much of these sales is paid: what was set off against them up to the end of the
period. The months mode puts each month's revenue in its own column.

Cancelled sales and their cancellations are left out.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from django.db.models import Sum

from apps.finance.models import Allocation, OpenItem
from apps.inventory.weights import weight_kg
from apps.sales.models import SaleLine

ZERO = Decimal("0")
THOUSAND = Decimal("1000")
BY = {"customers": "По покупателям", "products": "По товарам"}


@dataclass
class Row:
    key: object
    label: str
    unit: str = ""
    quantity: Decimal = ZERO
    kg: Decimal = ZERO
    revenue: Decimal = ZERO
    paid: Decimal | None = None
    months: dict = field(default_factory=dict)  # (year, month) → revenue
    children: list = field(default_factory=list)
    link: dict = field(default_factory=dict)  # filters that open this row's sales

    @property
    def tonnes(self):
        return self.kg / THOUSAND

    @property
    def price(self):
        """Average price of one unit. A row of mixed units has none."""
        return self.revenue / self.quantity if self.unit and self.quantity else None

    @property
    def debt(self):
        return None if self.paid is None else self.revenue - self.paid

    def add(self, line, kg, month):
        self.quantity += line["quantity"]
        self.kg += kg
        self.revenue += line["amount"]
        self.months[month] = self.months.get(month, ZERO) + line["amount"]


def months_between(start, end):
    result = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        result.append((year, month))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return result


def _lines(start, end, customer=None, product=None, warehouse=None):
    rows = SaleLine.objects.filter(
        sale__document__state="POSTED",
        sale__document__reversal__isnull=True,
        sale__document__effective_date__gte=start,
        sale__document__effective_date__lte=end,
    )
    if customer is not None:
        rows = rows.filter(sale__customer=customer)
    if product is not None:
        rows = rows.filter(product=product)
    if warehouse is not None:
        rows = rows.filter(issues__issue__warehouse=warehouse).distinct()
    return rows.values(
        "sale_id",
        "sale__document_id",
        "sale__document__effective_date",
        "sale__customer_id",
        "sale__customer__name",
        "product_id",
        "product__name",
        "product__unit",
        "product__unit_weight_kg",
        "quantity",
        "amount",
    )


def _paid(document_ids, end):
    """Of each sale, what was set off against it up to `end`."""
    items = dict(
        OpenItem.objects.filter(
            document_id__in=document_ids, side=OpenItem.Side.THEY_OWE, lane=OpenItem.Lane.RECEIVABLE
        ).values_list("pk", "document_id")
    )
    paid = defaultdict(lambda: ZERO)
    rows = (
        Allocation.objects.filter(they_owe_id__in=items, effective_date__lte=end, reversal_of__isnull=True, reversal__isnull=True)
        .values("they_owe_id")
        .annotate(total=Sum("amount"))
    )
    for row in rows:
        paid[items[row["they_owe_id"]]] += row["total"]
    return paid


def sales_report(start, end, *, by="customers", customer=None, product=None, warehouse=None):
    """(rows, total, months): rows of the first level with their children, the grand total, the month columns."""
    lines = list(_lines(start, end, customer, product, warehouse))
    by_customers = by != "products"
    # Paid is of whole sales: with a product or a warehouse chosen part of a sale is shown, so it is not.
    with_paid = by_customers and product is None and warehouse is None
    paid_of_sale = _paid({line["sale__document_id"] for line in lines}, end) if with_paid else {}
    groups = {}
    counted = set()
    total = Row(key=None, label="Итого")
    for line in lines:
        kg = weight_kg(line["product__unit"], line["quantity"], line["product__unit_weight_kg"]) or ZERO
        day = line["sale__document__effective_date"]
        month = (day.year, day.month)
        customer_row = (line["sale__customer_id"], line["sale__customer__name"], {"customer": line["sale__customer_id"]})
        product_row = (line["product_id"], line["product__name"], {"product": line["product_id"]})
        top, child = (customer_row, product_row) if by_customers else (product_row, customer_row)
        group = groups.get(top[0])
        if group is None:
            group = groups[top[0]] = Row(key=top[0], label=top[1], link=top[2])
            group.index = {}
            if with_paid:
                group.paid = ZERO
            if not by_customers:
                group.unit = line["product__unit"]
        sub = group.index.get(child[0])
        if sub is None:
            # A child is always one product: a product of the customer or a customer of the product.
            sub = group.index[child[0]] = Row(key=child[0], label=child[1], link={**top[2], **child[2]}, unit=line["product__unit"])
        group.add(line, kg, month)
        sub.add(line, kg, month)
        total.add(line, kg, month)
        if with_paid and line["sale__document_id"] not in counted:
            counted.add(line["sale__document_id"])
            group.paid += paid_of_sale.get(line["sale__document_id"], ZERO)
    rows = sorted(groups.values(), key=lambda row: -row.revenue)
    for row in rows:
        row.children = sorted(row.index.values(), key=lambda child: -child.revenue)
        del row.index
    if with_paid:
        total.paid = sum((row.paid for row in rows), ZERO)
    return rows, total, months_between(start, end)


def month_label(month):
    names = ("янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек")
    year, number = month
    return f"{names[number - 1]} {year}" if year != date.today().year else names[number - 1]
