from decimal import Decimal

from django.core.exceptions import ValidationError

from apps.inventory.models import Product


def ensure_whole(product, quantity):
    """Pieces and sacks are counted whole: 10 000,5 sacks is a typo, not a quantity."""
    if product is None or quantity is None:
        return
    if product.unit in (Product.Unit.PCS, Product.Unit.BAG):
        value = Decimal(quantity)
        if value != value.to_integral_value():
            unit = "мешков" if product.unit == Product.Unit.BAG else "штук"
            raise ValidationError(f"«{product.name}» считается в {unit}: укажите целое число.")


def ensure_packaging(product, quantity, bags):
    if product is None:
        return
    ensure_whole(product, quantity)
    if product.unit == Product.Unit.KG and product.package_kg:
        if bags is None or bags <= 0:
            raise ValidationError("Для товара с массой мешка укажите число мешков.")
        if quantity != product.package_kg * bags:
            raise ValidationError("Масса должна равняться числу мешков на массу одного мешка.")
        return
    if product.unit == Product.Unit.BAG:
        if product.unit_weight_kg is None or product.unit_weight_kg <= 0:
            raise ValidationError("Укажите массу одного мешка, кг.")
        if bags is not None and bags != quantity:
            raise ValidationError("Для товара в мешках количество и есть число мешков. Вес мешка в сумму не умножают.")
        return
    if bags is not None:
        raise ValidationError("Число мешков заполняется для товара в мешках или с указанной массой мешка.")


def packed_quantity(product, count):
    """What a screen row means in stock terms.

    The person types one number: sacks for packed goods, kilograms for loose goods.
    Returns (quantity, bags) the way stock rows store them.
    """
    count = Decimal(count)
    if product.unit == Product.Unit.BAG:
        ensure_whole(product, count)
        return count, None
    if product.unit == Product.Unit.KG and product.package_kg:
        if count != count.to_integral_value():
            raise ValidationError(f"«{product.name}» фасуется в мешки: укажите целое число мешков.")
        return product.package_kg * count, int(count)
    ensure_whole(product, count)
    return count, None


def packed_weight_kg(product, count):
    """Kilograms behind a typed number, for totals on screen. None when the unit has no weight."""
    count = Decimal(count)
    if product.unit == Product.Unit.BAG:
        return (product.unit_weight_kg or Decimal("0")) * count
    if product.unit == Product.Unit.KG and product.package_kg:
        return product.package_kg * count
    if product.unit == Product.Unit.KG:
        return count
    return None


def counts_in_sacks(product):
    return product.unit == Product.Unit.BAG or (product.unit == Product.Unit.KG and bool(product.package_kg))


def sack_pieces(product, quantity, bags):
    """How many empty sacks a packed output consumes. Bag stock uses its quantity once."""
    if product is None or not product.sack_id:
        return None
    if product.unit == Product.Unit.BAG:
        whole = Decimal(quantity)
        if whole != whole.to_integral_value():
            raise ValidationError("Для товара в мешках количество должно быть целым числом мешков.")
        return int(whole)
    if not bags:
        return None
    return int(bags)


def ensure_location(product, location):
    if product is None or location is None:
        return
    allowed = location.warehouse.category_id
    if allowed is None or product.category_id == allowed:
        return
    raise ValidationError(
        f"Склад «{location.warehouse}» принимает только категорию «{location.warehouse.category}»."
    )
