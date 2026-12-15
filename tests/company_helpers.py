"""Helpers for tests that run as another company of config/companies.json."""

from pathlib import Path

from django.conf import settings as django_settings

from apps.core.models import User
from config.companies import company_settings, find_company

ROOT = Path(django_settings.BASE_DIR)


def use_company(settings, code, client=None):
    """Run one test as another company of config/companies.json. The cookie names change with
    it, so a signed-in client signs in again under the new name."""
    for name, value in company_settings(find_company(code) if code else None).items():
        setattr(settings, name, value)
    if client is not None:
        client.force_login(User.objects.get(username="boss"))
