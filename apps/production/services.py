from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.core.models import Document
from apps.core.quantities import q_qty
from apps.core.services import draft_document, post_document, require_active
from apps.inventory.checks import sack_pieces
from apps.inventory.models import Product
from apps.inventory.queries import stock_location, stock_qty
from apps.inventory.services import add_stock, lock_positions, resolve_location
from apps.production.models import InputLine, OutputLine, ProductionReport
from apps.production.recipes import recipe_inputs, recipes_for_outputs


def _place(row, product, location_key, warehouse_key):
    location = row.get(location_key)
    warehouse = row.get(warehouse_key)
    if location is None:
        if warehouse is None:
            raise ValidationError("Укажите склад.")
        location = resolve_location(warehouse)
    elif warehouse is not None and location.warehouse_id != warehouse.pk:
        raise ValidationError("Место хранения не относится к выбранному складу.")
    require_active(location)
    require_active(product)
    return location


def _stock_bags(product, bags):
    if product.unit == Product.Unit.BAG:
        return None
    return bags


def _apply_production(document, outputs, inputs):
    prepared = []
    pairs = []
    for product, location, packaging, quantity, bags in outputs:
        pieces = sack_pieces(product, quantity, bags) if packaging else None
        prepared.append((product, location, packaging, quantity, bags, pieces))
        pairs.append((location.id, product.id))
        if pieces and packaging is not None:
            pairs.append((packaging.id, product.sack_id))
    for product, location, quantity in inputs:
        pairs.append((location.id, product.id))
    lock_positions(pairs)
    for product, location, packaging, quantity, bags, pieces in prepared:
        add_stock(document, product, location, quantity, _stock_bags(product, bags))
        if pieces and packaging is not None:
            add_stock(document, product.sack, packaging, Decimal(-pieces), None)
    for product, location, quantity in inputs:
        add_stock(document, product, location, -quantity, None)


def _prepare_outputs(outputs, *, report=None, use_recipes=True):
    if not outputs:
        raise ValidationError("В выпуске нужна хотя бы одна строка продукции.")
    chosen = recipes_for_outputs({r["product"].pk for r in outputs}, report) if use_recipes else {}
    prepared = []
    legacy_sacks = {}
    for row in outputs:
        product = row["product"]
        quantity = q_qty(row["quantity"])
        if quantity <= 0:
            raise ValidationError("Количество должно быть больше нуля.")
        location = _place(row, product, "location", "warehouse")
        recipe = chosen.get(product.pk)
        expected = row.get("expected_recipe")
        if expected is not None and expected != (recipe.number if recipe else 0):
            raise ValidationError(f"Изменился рецепт «{product.name}». Проверьте обновлённый расход и повторите проведение.")
        bags = row.get("bags")
        packaging = None
        if recipe is None:
            pieces = sack_pieces(product, quantity, bags)
            if pieces:
                if row.get("packaging_location") or row.get("packaging_warehouse"):
                    packaging = _place(row, product.sack, "packaging_location", "packaging_warehouse")
                else:
                    require_active(product.sack)
                    packaging = stock_location(product.sack)
                    key = (product.sack_id, packaging.pk if packaging else None)
                    legacy_sacks[key] = legacy_sacks.get(key, 0) + pieces
                    if not packaging or legacy_sacks[key] > stock_qty(product.sack, packaging)[0]:
                        raise ValidationError(f"Не хватает пустых мешков «{product.sack.name}».")
            elif row.get("packaging_location") or row.get("packaging_warehouse"):
                raise ValidationError("Место мешков указывается, когда для муки задан пустой мешок.")
        prepared.append(dict(product=product, location=location, packaging_location=packaging,
                             quantity=quantity, bags=bags, recipe=recipe))
    return prepared


def _write_lines(report, outputs):
    for row in outputs:
        OutputLine.objects.create(report=report, **row)
    manual = set(report.inputs.filter(from_recipe=False).values_list("product_id", flat=True))
    for item, location, quantity in recipe_inputs(outputs, report.document.effective_date):
        if item.pk in manual:
            raise ValidationError(f"«{item.name}» уже списывается вручную. Проверьте расход по рецепту.")
        InputLine.objects.create(report=report, product=item, location=location, quantity=quantity, from_recipe=True)


@transaction.atomic
def record_production(*, effective_date, outputs, inputs=(), note="", actor=None, use_recipes=True):
    outputs = _prepare_outputs(outputs, use_recipes=use_recipes)
    document = draft_document(Document.Kind.PRODUCTION, effective_date, note, actor)
    report = ProductionReport.objects.create(document=document)
    for row in inputs:
        product = row["product"]
        quantity = q_qty(row["quantity"])
        if quantity <= 0:
            raise ValidationError("Количество должно быть больше нуля.")
        location = _place(row, product, "location", "warehouse")
        InputLine.objects.create(report=report, product=product, location=location, quantity=quantity)
    _write_lines(report, outputs)
    return _post_lines(report, document)


def _post_lines(report, document, *, repost=False):
    lines = list(report.outputs.select_related("product__sack", "location", "packaging_location", "recipe"))
    if not lines:
        raise ValidationError("В выпуске нужна хотя бы одна строка продукции.")
    outputs = [(r.product, r.location, r.packaging_location, r.quantity, r.bags) for r in lines]
    inputs = [(r.product, r.location, r.quantity) for r in report.inputs.select_related("product", "location")]
    _apply_production(document, outputs, inputs)
    post_document(document, snapshot={
        "repost": repost,
        "outputs": [
            {"product": row.product.sku, "quantity": row.quantity, "bags": row.bags,
             "recipe": row.recipe.number if row.recipe_id else None} for row in lines
        ],
        "inputs": [{"product": product.sku, "quantity": qty} for product, _location, qty in inputs],
    })
    report.document = document
    return report


@transaction.atomic
def repost_production(report, *, actor=None):
    document = Document.objects.select_for_update().get(pk=report.document_id)
    if document.state != Document.State.DRAFT:
        raise ValidationError("Повторно провести можно только черновик выпуска.")
    if document.stock_moves.exists():
        raise ValidationError("У черновика уже есть движения.")
    return _post_lines(report, document, repost=True)


def _output_place(product):
    """Where today's packed product goes: where it already lies, else a finished-goods warehouse that takes it."""
    from django.db.models import Q

    from apps.inventory.models import Warehouse

    location = stock_location(product)
    if location is not None:
        return location
    accepts = Q(category__isnull=True) | Q(category_id=product.category_id)
    warehouse = (
        Warehouse.objects.filter(accepts, active=True, kind=Warehouse.Kind.FINISHED).order_by("pk").first()
        or Warehouse.objects.filter(accepts, active=True).order_by("pk").first()
    )
    if warehouse is None:
        raise ValidationError(f"Нет склада, который принимает «{product.name}».")
    return resolve_location(warehouse)


def _daily_outputs(rows):
    """Convert the typed count to inventory units before resolving recipes."""
    from apps.inventory.checks import packed_quantity

    if not rows:
        raise ValidationError("Добавьте хотя бы одну строку выпуска.")
    outputs = []
    for row in rows:
        product = row["product"]
        count = Decimal(row["count"])
        if count <= 0 or count >= 10**15 or count != q_qty(count):
            raise ValidationError(f"«{product.name}» — укажите положительное количество с точностью до 0,001.")
        quantity, bags = packed_quantity(product, count)
        outputs.append({
            "product": product, "location": _output_place(product), "quantity": quantity, "bags": bags,
            "expected_recipe": row.get("expected_recipe"),
        })
    return outputs


@transaction.atomic
def record_daily_output(*, effective_date, rows, note="", actor=None):
    """The technologist's day: how many sacks of each product were packed.

    rows: [{"product": Product, "count": sacks for packed goods or kilograms for loose goods}].
    Places are chosen automatically. Empty sacks are taken from where they lie.
    """
    outputs = _daily_outputs(rows)
    return record_production(effective_date=effective_date, outputs=outputs, note=note, actor=actor)


@transaction.atomic
def update_daily_output(report, *, effective_date, rows, note="", actor=None):
    """Change a posted daily output under the same number and post it again.

    Refused when flour of this output was already sold or used and the stock would go below zero.
    """
    from apps.core.posting import unpost_document

    report = ProductionReport.objects.select_for_update().select_related("document").get(pk=report.pk)
    document = report.document
    if Document.objects.filter(reverses=document).exists():
        raise ValidationError("Выпуск отменён и остаётся в журнале. Изменить его нельзя.")
    if document.state == Document.State.POSTED:
        unpost_document(document, actor=actor, detail="Выпуск изменяется.")
    outputs = _prepare_outputs(_daily_outputs(rows), report=report)
    document = Document.objects.get(pk=document.pk)
    document.effective_date = effective_date
    document.note = note or ""
    document.save(update_fields=["effective_date", "note"])
    report = ProductionReport.objects.select_related("document").get(pk=report.pk)
    OutputLine.objects.filter(report=report).delete()
    InputLine.objects.filter(report=report, from_recipe=True).delete()
    _write_lines(report, outputs)
    return repost_production(report, actor=actor)
