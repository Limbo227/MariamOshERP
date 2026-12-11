"""Which section each workplace page belongs to, and whether that section is on here.

Every page in apps/ui/urls.py is declared with page(SECTION, ...). The core is every company's;
a section (config/companies.py SECTIONS) is on only where config/companies.json lists it. A
page of a section that is off answers 404 even by a direct link, and the menu, «Создать» and
the home page leave it out: they all ask page_enabled() or enabled() here.
"""

from functools import cache, wraps

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.http import Http404
from django.urls import path

from config.companies import SECTIONS

CORE = "core"
RAW = "raw"  # «Сырьё и вагоны»: договоры, спецификации, поставки и вагоны, анализы вагонов
FLOUR = "flour"  # «Мука»: выпуск муки, контроль муки


def enabled(section):
    return section == CORE or section in settings.ERP_SECTIONS


def page(section, route, view, kwargs=None, name=None):
    """path() for a workplace page of the given section."""
    if section != CORE and section not in SECTIONS:
        raise ImproperlyConfigured(f"Неизвестный раздел {section!r} у страницы {name!r}.")

    @wraps(view)
    def gated(request, *args, **kwargs):
        if not enabled(section):
            raise Http404("Этого раздела нет у предприятия.")
        return view(request, *args, **kwargs)

    gated.erp_section = section
    return path(route, gated, kwargs, name=name)


@cache
def page_sections():
    """URL name → section, read from apps/ui/urls.py."""
    from apps.ui.urls import urlpatterns

    return {pattern.name: pattern.callback.erp_section for pattern in urlpatterns if pattern.name}


def page_enabled(url_name):
    """Pages outside apps/ui/urls.py (sign-in, admin) belong to no section."""
    return enabled(page_sections().get(url_name, CORE))


def section_flags():
    """For templates: {"raw": True, "flour": False}."""
    return {section: enabled(section) for section in SECTIONS}
