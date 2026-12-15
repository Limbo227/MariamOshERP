from django.apps import AppConfig
from django.db.models.signals import post_migrate


def _role_groups(sender, **kwargs):
    # Groups are auth's table: act after auth's post_migrate, when the table exists.
    if sender.label != "auth":
        return
    from apps.ui.access import ensure_role_groups

    ensure_role_groups(using=kwargs.get("using", "default"))


class UiConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.ui"
    label = "ui"
    verbose_name = "Рабочее место"

    def ready(self):
        post_migrate.connect(_role_groups, dispatch_uid="erp-role-groups")
