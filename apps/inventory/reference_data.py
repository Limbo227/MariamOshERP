"""Repeatable reference rows. Safe to run more than once."""

UNITS = (
    ("PCS", "шт"),
    ("KG", "кг"),
    ("L", "литр"),
    ("BAG", "мешок"),
)

# Old migrations read this tuple as (code, name, role, description). Keep its shape.
CATEGORIES = (
    ("WHEAT", "Пшеница", "WHEAT", "Зерно"),
    ("FLOUR", "Мука", "FLOUR", "Фасованная и нефасованная мука"),
    ("BYPRODUCT", "Отруби", "BYPRODUCT", "Побочный продукт помола"),
    ("PACKAGING", "Упаковка", "OTHER", "Мешки и упаковочные материалы"),
    ("MATERIAL", "Материалы", "MATERIAL", ""),
    ("SACK", "Пустой мешок", "SACK", ""),
    ("OTHER", "Прочее", "OTHER", ""),
)

# How each reference type is counted (тип номенклатуры → ItemKind).
CATEGORY_KINDS = {
    "WHEAT": "GRAIN",
    "FLOUR": "FINISHED",
    "BYPRODUCT": "FINISHED",
    "PACKAGING": "PACKAGING",
    "MATERIAL": "RAW",
    "SACK": "PACKAGING",
    "OTHER": "RAW",
}


def seed_units(model):
    for code, name in UNITS:
        model.objects.update_or_create(code=code, defaults={"name": name, "active": True})


def seed_categories(model):
    """Add the reference types that are missing. Types already in the base keep their own settings."""
    for code, name, _role, description in CATEGORIES:
        model.objects.get_or_create(
            code=code,
            defaults={"name": name, "kind": CATEGORY_KINDS[code], "description": description, "active": True},
        )
