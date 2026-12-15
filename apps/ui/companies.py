"""The company this program runs as, for the pages: name, colour, prefix, and the switcher.

Everything comes from config/companies.json through settings. No company name is written in a
template: the sign-in page, the sidebar and the window title take it from here.
"""

from django.conf import settings
from django.http.request import split_domain_port

from apps.ui.access import can_switch_company
from apps.ui.sections import section_flags
from config.companies import LEGACY_COLOR, LEGACY_NAME


def current_company():
    company = settings.ERP_COMPANY
    if company is None:
        return {"code": "", "name": LEGACY_NAME, "subtitle": "", "prefix": "", "badge": "M", "color": LEGACY_COLOR, "title": LEGACY_NAME}
    return {
        "code": company.code,
        "name": company.name,
        "subtitle": company.subtitle,
        "prefix": company.prefix,
        "badge": company.prefix,
        "color": company.color,
        "title": f"{company.name} ERP",
    }


def switcher(request):
    """Companies of the list, each on its own port of this same host. Empty without ERP_COMPANY:
    then nobody knows which of them this is."""
    company = settings.ERP_COMPANY
    if company is None or not can_switch_company(getattr(request, "user", None)):
        return []
    host, _port = split_domain_port(request.get_host())
    return [
        {
            "code": other.code,
            "name": other.name,
            "subtitle": other.subtitle,
            "prefix": other.prefix,
            "color": other.color,
            "url": f"{request.scheme}://{host}:{other.port}/",
            "current": other.code == company.code,
        }
        for other in settings.ERP_COMPANIES
    ]


def company_context(request):
    return {"erp_company": current_company(), "erp_sections": section_flags()}
