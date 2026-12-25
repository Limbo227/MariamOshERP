"""Which section and which right each workplace page has, and whether it is open here.

Every page in apps/ui/urls.py is declared with page(SECTION, RIGHT, ...).

The section is the company's: the core is every company's; a section (config/companies.py SECTIONS)
is on only where config/companies.json lists it. A page of a section that is off answers 404 even
by a direct link.

The right is the person's (apps/ui/roles.py): a page answers 403 to a person without it, even by a
direct link. The menu, «Создать», the tabs and the home page leave out what either refuses: they
ask page_enabled(), page_allowed() or enabled() here.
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
RECIPES = "recipes"
WAREHOUSE_ISSUES = "warehouse_issues"
MILL_FEED = "mill_feed"


def enabled(section):
    if section == MILL_FEED:
        return {WAREHOUSE_ISSUES, MILL_FEED}.issubset(settings.ERP_SECTIONS)
    if section == RECIPES:
        return FLOUR in settings.ERP_SECTIONS and RECIPES in settings.ERP_SECTIONS
    return section == CORE or section in settings.ERP_SECTIONS


def page(section, right, route, view, kwargs=None, name=None):
    """path() for a workplace page of the given section, open to people with the given right."""
    from apps.ui.roles import needed

    if section != CORE and section not in SECTIONS:
        raise ImproperlyConfigured(f"Неизвестный раздел {section!r} у страницы {name!r}.")
    try:
        needed(right)
    except ValueError as exc:
        raise ImproperlyConfigured(f"{exc} Страница {name!r}.") from exc

    @wraps(view)
    def gated(request, *args, **kwargs):
        if not enabled(section):
            raise Http404("Этого раздела нет у предприятия.")
        # A visitor who has not signed in goes on to the view, which sends them to the sign-in page.
        if request.user.is_authenticated:
            from apps.ui.access import allows
            from apps.ui.http import forbidden

            if not allows(request.user, right):
                return forbidden(request, right)
        return view(request, *args, **kwargs)

    gated.erp_section = section
    gated.erp_right = right
    return path(route, gated, kwargs, name=name)


@cache
def page_info():
    """URL name → (section, right), read from apps/ui/urls.py."""
    from apps.ui.urls import urlpatterns

    return {
        pattern.name: (pattern.callback.erp_section, pattern.callback.erp_right)
        for pattern in urlpatterns
        if pattern.name
    }


def page_sections():
    """URL name → section."""
    return {name: section for name, (section, _right) in page_info().items()}


def page_enabled(url_name):
    """Pages outside apps/ui/urls.py (sign-in, admin) belong to no section."""
    info = page_info().get(url_name)
    return enabled(info[0] if info else CORE)


def page_allowed(url_name, user):
    """Is the page on in this company and open to this person? Pages outside apps/ui/urls.py: yes."""
    from apps.ui.access import allows

    info = page_info().get(url_name)
    if info is None:
        return True
    section, right = info
    return enabled(section) and allows(user, right)


def section_flags():
    """For templates: {"raw": True, "flour": False}."""
    return {section: enabled(section) for section in SECTIONS}
