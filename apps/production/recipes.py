"""Recipes per unit entered on the production screen. All quantities use inventory units."""
from collections import defaultdict
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Prefetch, Sum

from apps.core.quantities import q_qty
from apps.core.services import require_active
from apps.inventory.checks import ensure_whole
from apps.inventory.models import Product, StockMove, StorageLocation
from apps.production.models import RecipeMaterial, RecipeVersion


def recipes_enabled():
    return {"flour", "recipes"}.issubset(settings.ERP_SECTIONS)


def materials():
    return Product.objects.filter(
        active=True, kind__in=[Product.Kind.PACKAGING, Product.Kind.RAW], package_kg__isnull=True,
        unit__in=[Product.Unit.PCS, Product.Unit.KG, Product.Unit.L],
    ).order_by("name", "pk")


def versions():
    lines = RecipeMaterial.objects.select_related("product").order_by("pk")
    return RecipeVersion.objects.select_related("author").prefetch_related(Prefetch("materials", queryset=lines))


def latest_recipes(product_ids):
    if not recipes_enabled() or not product_ids:
        return {}
    current = versions().filter(product_id__in=product_ids).order_by("product_id", "-number").distinct("product_id")
    return {recipe.product_id: recipe for recipe in current}


@transaction.atomic
def save_recipe(*, product, lines, author, expected_version, enabled=True):
    """Lock the product even for the very first version. Refuse edits based on stale forms."""
    if not recipes_enabled():
        raise ValidationError("Рецепты отключены для предприятия.")
    product = Product.objects.select_for_update().get(pk=product.pk)
    require_active(product)
    if product.kind != Product.Kind.FINISHED:
        raise ValidationError("Рецепт создаётся для готовой продукции.")
    old = versions().filter(product=product).first()
    number = old.number if old else 0
    if expected_version != number:
        raise ValidationError("Рецепт уже изменён. Обновите страницу и проверьте актуальные нормы.")
    if not enabled:
        if not old or not old.enabled:
            raise ValidationError("Нет действующего рецепта.")
        lines = [(row.product, row.quantity) for row in old.materials.all()]
    if not lines:
        raise ValidationError("Добавьте хотя бы один материал.")
    allowed = materials().in_bulk([item.pk for item, _ in lines]) if enabled else {}
    values = {}
    for item, quantity in lines:
        if enabled and item.pk not in allowed:
            raise ValidationError(f"«{item.name}» недоступен. Выберите активную тару или материал.")
        if item.pk in values:
            raise ValidationError(f"«{item.name}» уже есть в рецепте. Укажите суммарное количество в одной строке.")
        quantity = Decimal(quantity)
        if not quantity.is_finite() or not 0 < quantity < 10**12 or quantity != q_qty(quantity):
            raise ValidationError(f"«{item.name}» — укажите норму больше нуля с точностью до 0,001.")
        ensure_whole(item, quantity)
        values[item.pk] = quantity
    if old and old.enabled == enabled and values == {r.product_id: r.quantity for r in old.materials.all()}:
        return old
    version = RecipeVersion.objects.create(product=product, number=number + 1, enabled=enabled, author=author)
    RecipeMaterial.objects.bulk_create([
        RecipeMaterial(recipe=version, product_id=pk, quantity=qty) for pk, qty in values.items()
    ])
    return version


def recipes_for_outputs(product_ids, report=None):
    # None is meaningful: products already in an old report keep their pre-recipe behaviour.
    chosen = latest_recipes(product_ids)
    if report is not None:
        original = report.outputs.prefetch_related(Prefetch("recipe", queryset=versions()))
        chosen.update({row.product_id: row.recipe for row in original})
    return chosen


def recipe_inputs(outputs, effective_date):
    """Aggregate before checking whole units and available stock, including repeated output rows."""
    needed = defaultdict(Decimal)
    items = {}
    for row in outputs:
        recipe = row["recipe"]
        if not recipe or not recipe.enabled:
            continue
        units = row.get("bags") if row["product"].package_kg else row["quantity"]
        if not units:
            raise ValidationError("Укажите количество мешков выпуска.")
        for line in recipe.materials.all():
            require_active(line.product)
            items[line.product_id] = line.product
            needed[line.product_id] += Decimal(units) * line.quantity
    if not needed:
        return []
    # Keep the existing single-location rule. Never draw earlier stock from a later receipt.
    balances = (
        StockMove.objects.filter(product_id__in=needed, location__active=True, location__warehouse__active=True,
                                 effective_date__lte=effective_date)
        .values("product_id", "location_id").annotate(total=Sum("qty_delta"))
        .filter(total__gt=0).order_by("-total", "location_id")
    )
    best = {}
    for row in balances:
        best.setdefault(row["product_id"], row)
    locations = StorageLocation.objects.select_related("warehouse").in_bulk([v["location_id"] for v in best.values()])
    result = []
    for pk, qty in needed.items():
        item = items[pk]
        if qty >= 10**15 or qty != q_qty(qty):
            raise ValidationError(f"«{item.name}» — проверьте расход. Склад учитывает количество с точностью до 0,001.")
        ensure_whole(item, qty)
        balance = best.get(pk)
        available = balance["total"] if balance else Decimal(0)
        if available < qty:
            raise ValidationError(
                f"Не хватает «{item.name}». Нужно {qty.normalize():f} {item.get_unit_display()}, "
                f"доступно в одном месте хранения {available.normalize():f} на {effective_date:%d/%m/%Y}."
            )
        result.append((item, locations[balance["location_id"]], q_qty(qty)))
    return result
