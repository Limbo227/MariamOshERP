"""Laboratory records. Monitoring only: they never block a delivery, a receipt or a sale."""

from django.conf import settings
from django.db import models


def _value(label):
    return models.DecimalField(label, max_digits=8, decimal_places=2, null=True, blank=True)


class WheatIndicators(models.Model):
    moisture = _value("Влажность, %")
    weed = _value("Сорная примесь, %")
    grain_admixture = _value("Зерновая примесь, %")
    nature = _value("Натура, г/л")
    vitreousness = _value("Стекловидность, %")
    gluten = _value("Клейковина, %")
    idk = _value("Качество клейковины (ИДК), ед.")

    class Meta:
        abstract = True


class ShipmentPassport(WheatIndicators):
    """The supplier's quality passport for one delivery."""

    shipment = models.OneToOneField("procurement.Shipment", on_delete=models.CASCADE, related_name="passport")
    number = models.CharField("Номер паспорта", max_length=60, blank=True)
    issued_on = models.DateField("Дата паспорта", null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "quality_shipment_passport"
        verbose_name = "Паспорт качества поставки"
        verbose_name_plural = "Паспорта качества"


class WagonAnalysis(WheatIndicators):
    """Our lab's measurement of one wagon, compared with the delivery passport.

    Kept by wagon number, so retyping the wagon list of a delivery does not lose it.
    """

    shipment = models.ForeignKey("procurement.Shipment", on_delete=models.CASCADE, related_name="wagon_analyses")
    wagon_number = models.CharField("Номер вагона", max_length=40)
    analysed_on = models.DateField("Дата анализа")
    analyst = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="wagon_analyses"
    )
    note = models.TextField("Комментарий", blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "quality_wagon_analysis"
        constraints = [
            models.UniqueConstraint(fields=["shipment", "wagon_number"], name="one_analysis_per_wagon"),
        ]
        ordering = ["shipment_id", "wagon_number"]
        verbose_name = "Анализ вагона"
        verbose_name_plural = "Анализы вагонов"


class FlourCheck(models.Model):
    """A flour sample taken during the shift."""

    class Grade(models.TextChoices):
        TOP = "TOP", "в/с"
        FIRST = "FIRST", "1 с"

    checked_on = models.DateField("Дата")
    checked_at = models.TimeField("Время пробы")
    grade = models.CharField("Сорт", max_length=8, choices=Grade.choices)
    moisture = _value("Влажность, %")
    ash = _value("Зольность, %")
    whiteness = _value("Белизна, ед. РЗ-БПЛ")
    gluten = _value("Клейковина, %")
    idk = _value("ИДК, ед.")
    decision = models.TextField("Решение технолога", blank=True)
    analyst = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="flour_checks"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "quality_flour_check"
        ordering = ["checked_on", "checked_at", "pk"]
        verbose_name = "Проба муки"
        verbose_name_plural = "Пробы муки"
