"""Typed rows on entry screens: the person writes a product name (or picks it), a number and a price.

The browser shows suggestions from a <datalist>; the server finds the product by name or code
and reports problems per row, keeping what was typed.
"""

from decimal import Decimal, InvalidOperation

from django.db.models import Max

from apps.inventory.checks import counts_in_sacks, packed_weight_kg
from apps.inventory.models import Product
from apps.inventory.queries import on_hand
from apps.ui.formatting import format_qty


def _key(text):
    return " ".join(str(text or "").split()).casefold()


def to_number(text):
    """«1 000,5» → Decimal('1000.5'). Empty → None. Not a number → raises ValueError."""
    raw = str(text or "").replace(" ", "").replace(" ", "").replace(",", ".").strip()
    if not raw:
        return None
    try:
        value = Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError(raw) from exc
    if not value.is_finite():
        raise ValueError(raw)
    return value


def _last_prices(products):
    """Price per sack (or per kg for loose goods) from the latest sale of each product."""
    from apps.sales.models import SaleLine

    latest = (
        SaleLine.objects.filter(product__in=products, sale__document__reversal__isnull=True)
        .values("product_id")
        .annotate(last=Max("pk"))
    )
    ids = [row["last"] for row in latest]
    prices = {}
    for line in SaleLine.objects.filter(pk__in=ids).select_related("product"):
        product = line.product
        price = line.price
        if product.unit == Product.Unit.KG and product.package_kg:
            price = (price * product.package_kg).quantize(Decimal("0.01"))
        prices[product.pk] = price
    return prices


class Catalog:
    """Products offered on a screen, findable by name or code."""

    def __init__(self, products, *, with_prices=False):
        self.products = list(products)
        self.by_key = {}
        self.ambiguous = set()
        for product in self.products:
            for key in (_key(product.name), _key(product.sku)):
                if key in self.by_key and self.by_key[key].pk != product.pk:
                    self.ambiguous.add(key)
                self.by_key[key] = product
        stock = on_hand(self.products)
        prices = _last_prices(self.products) if with_prices else {}
        self.info = {}
        for product in self.products:
            quantity, bags = stock.get(product.pk, (Decimal("0"), None))
            sacks = counts_in_sacks(product)
            if product.unit == Product.Unit.KG and product.package_kg:
                left = f"{format_qty(bags or 0)} меш."
            elif product.unit == Product.Unit.BAG:
                left = f"{format_qty(quantity)} меш."
            else:
                left = f"{format_qty(quantity)} {product.get_unit_display()}"
            kg = packed_weight_kg(product, 1)
            self.info[product.name] = {
                "unit": "меш." if sacks else product.get_unit_display(),
                "kg": str(kg) if kg is not None else "",
                "stock": left,
                "price": f"{prices[product.pk].normalize():f}" if product.pk in prices else "",
            }

    def find(self, text):
        key = _key(text)
        if not key:
            return None, ""
        if key in self.ambiguous:
            return None, "Есть несколько товаров с таким названием. Укажите код товара."
        product = self.by_key.get(key)
        if product is None:
            return None, f"Товар «{text.strip()}» не найден. Выберите из подсказок."
        return product, ""


def read_rows(request, catalog, *, with_price=False):
    """Rows from the POST. Returns (rows for the service, rows to show again, has_errors)."""
    names = request.POST.getlist("product")
    counts = request.POST.getlist("count")
    prices = request.POST.getlist("price") if with_price else []
    rows, shown, bad = [], [], False
    for index, name in enumerate(names):
        count_text = counts[index] if index < len(counts) else ""
        price_text = prices[index] if index < len(prices) else ""
        row = {"product": name, "count": count_text, "price": price_text, "error": ""}
        shown.append(row)
        if not name.strip() and not count_text.strip() and not price_text.strip():
            continue
        product, error = catalog.find(name)
        if product is None:
            row["error"] = error or "Укажите товар."
            bad = True
            continue
        try:
            count = to_number(count_text)
            price = to_number(price_text) if with_price else None
        except ValueError:
            row["error"] = "Введите число."
            bad = True
            continue
        if count is None or count <= 0:
            row["error"] = "Укажите количество больше нуля."
            bad = True
            continue
        if with_price and (price is None or price <= 0):
            row["error"] = "Укажите цену."
            bad = True
            continue
        rows.append({"product": product, "count": count, "price": price})
    if not rows and not bad:
        bad = True
        if shown:
            shown[0]["error"] = "Добавьте хотя бы одну строку."
    return rows, shown, bad


def blank_rows(count=6):
    return [{"product": "", "count": "", "price": "", "error": ""} for _ in range(count)]


def finished_products():
    """What the mill packs and sells: products whose type is counted as finished goods."""
    return Product.objects.filter(active=True, kind=Product.Kind.FINISHED).order_by("name")
