from django.apps import AppConfig


class OnecConfig(AppConfig):
    """Loading a year of 1C reports into a clean company base. No tables, no pages."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.onec"
    label = "onec"
    verbose_name = "Загрузка из 1С"
