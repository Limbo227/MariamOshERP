from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from apps.core.models import FrozenLine


class RecipeVersion(models.Model):
    """Each change is a new version. Existing reports keep their original version."""

    product = models.ForeignKey("inventory.Product", on_delete=models.PROTECT, related_name="recipe_versions")
    number = models.PositiveIntegerField("Версия")
    enabled = models.BooleanField("Применять при выпуске", default=True)
    author = models.ForeignKey("core.User", null=True, on_delete=models.PROTECT, related_name="recipe_versions")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "recipe_version"
        ordering = ["-number"]
        constraints = [models.UniqueConstraint(fields=["product", "number"], name="recipe_product_version")]
        verbose_name = "Версия рецепта"
        verbose_name_plural = "Версии рецептов"


class RecipeMaterial(models.Model):
    recipe = models.ForeignKey(RecipeVersion, on_delete=models.CASCADE, related_name="materials")
    product = models.ForeignKey("inventory.Product", on_delete=models.PROTECT, related_name="recipe_uses")
    quantity = models.DecimalField("Расход на единицу", max_digits=15, decimal_places=3)

    class Meta:
        db_table = "recipe_material"
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(fields=["recipe", "product"], name="recipe_material_once"),
            models.CheckConstraint(condition=Q(quantity__gt=0), name="recipe_material_positive"),
        ]
        verbose_name = "Материал рецепта"
        verbose_name_plural = "Материалы рецепта"


class ProductionReport(models.Model):
    document = models.OneToOneField("core.Document", on_delete=models.PROTECT, related_name="production")

    class Meta:
        db_table = "production_report"
        verbose_name = "Выпуск"
        verbose_name_plural = "Выпуски"

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Выпуск не изменяется.")
        if self.document.state != self.document.State.DRAFT:
            raise ValidationError("Выпуск создаётся до проведения.")
        return super().save(*args, **kwargs)

    def __str__(self):
        return str(self.document)


class OutputLine(FrozenLine):
    recipe = models.ForeignKey(RecipeVersion, null=True, blank=True, on_delete=models.PROTECT, related_name="outputs")
    report = models.ForeignKey(ProductionReport, on_delete=models.PROTECT, related_name="outputs")
    product = models.ForeignKey("inventory.Product", on_delete=models.PROTECT, related_name="output_lines")
    location = models.ForeignKey("inventory.StorageLocation", on_delete=models.PROTECT, related_name="output_lines")
    packaging_location = models.ForeignKey(
        "inventory.StorageLocation", null=True, blank=True, on_delete=models.PROTECT, related_name="packaging_outputs"
    )
    quantity = models.DecimalField("Количество", max_digits=18, decimal_places=3)
    bags = models.PositiveIntegerField("Мешки", null=True, blank=True)

    class Meta:
        db_table = "output_line"
        constraints = [models.CheckConstraint(condition=Q(quantity__gt=0), name="output_qty")]
        verbose_name = "Строка выпуска"
        verbose_name_plural = "Строки выпуска"

    def document_for_edit(self):
        return self.report.document

    def clean(self):
        from apps.inventory.checks import ensure_location, ensure_packaging, sack_pieces

        ensure_packaging(self.product, self.quantity, self.bags)
        ensure_location(self.product, self.location)
        if not self.product_id:
            return
        if self.recipe_id:
            if self.recipe.product_id != self.product_id or self.packaging_location_id:
                raise ValidationError("Проверьте рецепт продукции. Тара списывается в составе рецепта.")
            return
        pieces = sack_pieces(self.product, self.quantity, self.bags)
        if pieces and not self.packaging_location_id:
            raise ValidationError("Укажите, откуда списать пустые мешки.")
        if self.packaging_location_id and not pieces:
            raise ValidationError("Место мешков указывается, когда для муки задан пустой мешок.")
        if self.packaging_location_id:
            ensure_location(self.product.sack, self.packaging_location)


class InputLine(FrozenLine):
    from_recipe = models.BooleanField(default=False)
    report = models.ForeignKey(ProductionReport, on_delete=models.PROTECT, related_name="inputs")
    product = models.ForeignKey("inventory.Product", on_delete=models.PROTECT, related_name="input_lines")
    location = models.ForeignKey("inventory.StorageLocation", on_delete=models.PROTECT, related_name="input_lines")
    quantity = models.DecimalField("Количество", max_digits=18, decimal_places=3)

    class Meta:
        db_table = "input_line"
        constraints = [models.CheckConstraint(condition=Q(quantity__gt=0), name="input_qty")]
        verbose_name = "Строка расхода"
        verbose_name_plural = "Строки расхода"

    def document_for_edit(self):
        return self.report.document

    def clean(self):
        from apps.inventory.checks import ensure_location

        ensure_location(self.product, self.location)
