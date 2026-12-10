"""One list of types (Типы номенклатуры) for products and warehouses.

The former «категория» becomes the type the user keeps; the former fixed «тип» becomes
how a type is counted. Nothing is deleted. Existing data decides each type's rule:
the products already in it, otherwise its code. A product whose own rule differs from
the rest of its type moves to a new type with the same name and its rule in brackets,
so no product changes how it is counted.
"""

from collections import Counter

import django.db.models.deletion
from django.db import migrations, models

KIND_CHOICES = [
    ("GRAIN", "Зерно (по договору, вагонами)"),
    ("RAW", "Сырьё и материалы"),
    ("PACKAGING", "Тара и упаковка"),
    ("FINISHED", "Готовая продукция"),
]
KIND_LABEL = dict(KIND_CHOICES)
KIND_BY_CODE = {
    "GRAIN": "GRAIN",
    "WHEAT": "GRAIN",
    "FG": "FINISHED",
    "FLOUR": "FINISHED",
    "BYPRODUCT": "FINISHED",
    "PACK": "PACKAGING",
    "PACKAGING": "PACKAGING",
    "SACK": "PACKAGING",
}


def give_types_a_rule(apps, schema_editor):
    ProductCategory = apps.get_model("inventory", "ProductCategory")
    Product = apps.get_model("inventory", "Product")
    Warehouse = apps.get_model("inventory", "Warehouse")
    for category in ProductCategory.objects.order_by("pk"):
        kinds = Counter(Product.objects.filter(category=category).values_list("kind", flat=True))
        if kinds:
            top = max(kinds.values())
            kind = sorted(k for k, n in kinds.items() if n == top)[0]
        else:
            kind = KIND_BY_CODE.get(category.code.upper(), "RAW")
        ProductCategory.objects.filter(pk=category.pk).update(kind=kind)
    for product in Product.objects.select_related("category").exclude(category__isnull=True).order_by("pk"):
        category = ProductCategory.objects.get(pk=product.category_id)
        if product.kind == category.kind:
            continue
        code = f"{category.code}-{product.kind}"[:40]
        sibling, _created = ProductCategory.objects.get_or_create(
            code=code,
            defaults={
                "name": f"{category.name} ({KIND_LABEL[product.kind].lower()})"[:80],
                "kind": product.kind,
                "active": category.active,
                "description": f"Выделен из типа «{category.name}» при объединении типов и категорий.",
            },
        )
        Product.objects.filter(pk=product.pk).update(category=sibling)
    for warehouse in Warehouse.objects.exclude(category__isnull=True):
        kind = ProductCategory.objects.get(pk=warehouse.category_id).kind
        side = "FINISHED" if kind == "FINISHED" else "RAW"
        if warehouse.kind != side:
            Warehouse.objects.filter(pk=warehouse.pk).update(kind=side)


class Migration(migrations.Migration):

    dependencies = [
        ("inventory", "0005_product_kind"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="productcategory",
            options={"ordering": ["name"], "verbose_name": "Тип номенклатуры", "verbose_name_plural": "Типы номенклатуры"},
        ),
        migrations.AddField(
            model_name="productcategory",
            name="kind",
            field=models.CharField(choices=KIND_CHOICES, default="RAW", max_length=12, verbose_name="Как учитывается"),
        ),
        migrations.AlterField(
            model_name="product",
            name="category",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="products",
                to="inventory.productcategory",
                verbose_name="Тип",
            ),
        ),
        migrations.AlterField(
            model_name="product",
            name="kind",
            field=models.CharField(choices=KIND_CHOICES, default="RAW", max_length=12, verbose_name="Как учитывается"),
        ),
        migrations.AlterField(
            model_name="productcategory",
            name="active",
            field=models.BooleanField(default=True, verbose_name="Действует"),
        ),
        migrations.AlterField(
            model_name="warehouse",
            name="category",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="warehouses",
                to="inventory.productcategory",
                verbose_name="Тип номенклатуры",
            ),
        ),
        migrations.AlterField(
            model_name="warehouse",
            name="kind",
            field=models.CharField(
                choices=[("RAW", "Сырьё"), ("FINISHED", "Готовая продукция")],
                default="RAW",
                max_length=8,
                verbose_name="Сырьё или готовая продукция",
            ),
        ),
        migrations.AddConstraint(
            model_name="productcategory",
            constraint=models.CheckConstraint(
                condition=models.Q(kind__in=["GRAIN", "RAW", "PACKAGING", "FINISHED"]), name="product_type_kind"
            ),
        ),
        migrations.RunPython(give_types_a_rule, migrations.RunPython.noop),
    ]
