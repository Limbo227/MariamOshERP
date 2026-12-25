from django import template

from apps.ui.formatting import format_money, format_qty, format_rate, unit_label

register = template.Library()


@register.filter
def money(value):
    return format_money(value)


@register.filter
def qty(value):
    return format_qty(value)


@register.filter
def dmy(value):
    """A date as ДД/ММ/ГГГГ. Takes a date or the text of one (also 2026-12-02); empty otherwise."""
    from apps.ui.fields import DATE_FORMAT, parse_day

    day = parse_day(value)
    return day.strftime(DATE_FORMAT) if day else ""


@register.filter
def unit(code):
    return unit_label(code)


@register.filter
def rate(value):
    return format_rate(value)


@register.filter
def friendly(value):
    from apps.ui.http import friendly as friendly_text

    return friendly_text(value)


@register.filter
def friendly_list(errors):
    """Each error once, in plain words."""
    from apps.ui.http import friendly as friendly_text

    seen = []
    for error in errors or []:
        text = friendly_text(error)
        if text and text not in seen:
            seen.append(text)
    return seen


@register.filter
def decimals(value, places=1):
    """13.40 with 1 place -> «13,4». Lab values are shown with the precision of their indicator."""
    if value is None or value == "":
        return "—"
    from decimal import Decimal

    return f"{Decimal(value):.{int(places)}f}".replace(".", ",")


@register.filter
def pct(value):
    """74.5 -> «74,5%». Empty when the order has no planned quantity."""
    if value is None or value == "":
        return "—"
    from decimal import Decimal

    text = f"{Decimal(value):f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text.replace(".", ",") + "%"


@register.filter
def tons(value):
    """Kilograms shown as tonnes: 2 000 000 -> «2 000 т»."""
    if value is None or value == "":
        return ""
    from decimal import Decimal

    return f"{format_qty(Decimal(value) / Decimal(1000))} т"


def _url_name(request):
    match = getattr(request, "resolver_match", None)
    return match.url_name if match else ""


SECTIONS = {
    "dashboard": {"dashboard", "workspace"},
    "wheat": {
        "wheat_summary",
        "wheat_export",
        "contract_list",
        "contract_create",
        "contract_detail",
        "contract_edit",
        "specification_list",
        "specification_start",
        "specification_create",
        "shipment_list",
        "shipment_create",
        "shipment_detail",
        "shipment_edit",
        "shipment_wagons",
        "shipment_status",
        "shipment_delete",
        "specification_status",
    },
    "goods": {"materials_monitor", "purchase_list", "purchase_create", "receipt_list", "receipt_create", "receipt_detail", "receipt_delete", "incoming_invoice", "incoming_edit"},
    "finance": {
        "finance_home",
        "payment_create",
        "customer_receipt_create",
        "transfer_create",
        "convert_create",
        "expense_create",
        "shipment_expense_create",
        "money_detail",
        "money_delete",
        "bank_list",
        "cash_list",
        "cash_book",
        "accountable_list",
        "accountable_issue",
        "accountable_report",
        "accountable_return",
        "bank_statements",
        "bank_statement_delete",
        "deposit_create",
        "cash_in",
        "cash_out",
        "group_out_create",
        "group_in_create",
        "loan_give",
        "loan_return",
        "loan_withhold",
        "income_create",
        "settlements",
        "settlement_opening",
    },
    "stock": {"stock_list", "move_list", "issue_list", "issue_create", "issue_detail", "issue_edit"},
    "reports": {
        "report_month",
        "report_procurement",
        "report_shipments",
        "report_suppliers",
        "report_money",
        "report_cashflow",
        "report_sales",
        "report_debtors",
        "report_debtor",
        "report_group",
        "report_stock",
    },
    "production": {
        "production_list", "production_create", "production_detail", "production_delete",
        "recipe_list", "recipe_detail", "recipe_edit", "recipe_disable",
    },
    "lab": {"lab_wagons", "lab_wagon", "lab_passport", "lab_flour"},
    "sales": {"sale_list", "sale_create", "sale_detail", "sale_print", "sale_delete", "sale_customer", "customer_debts"},
}


def current_section(request):
    """Which sidebar item a page belongs to. A purchase page follows its order: spec → wheat, order → goods."""
    name = _url_name(request)
    for section, names in SECTIONS.items():
        if name in names:
            return section
    if name in ("purchase_detail", "purchase_edit", "purchase_delete"):
        from apps.procurement.models import PurchaseOrder

        pk = request.resolver_match.kwargs.get("pk")
        contract = PurchaseOrder.objects.filter(pk=pk).values_list("contract_id", flat=True).first()
        return "wheat" if contract else "goods"
    return "directories"


@register.simple_tag
def section_of(request):
    if not hasattr(request, "_ui_section"):
        request._ui_section = current_section(request)
    return request._ui_section


@register.simple_tag
def section_class(request, section):
    if section_of(request) == section:
        return "block rounded-md bg-teal-brand/20 px-3 py-1.5 text-sm font-medium text-white no-underline"
    return "block rounded-md px-3 py-1.5 text-sm text-slate-300 no-underline hover:bg-navy-800 hover:text-white"


@register.simple_tag
def nav_class(request, *names):
    if _url_name(request) in names:
        return "block rounded-md bg-teal-brand/20 px-3 py-1.5 text-sm font-medium text-white no-underline"
    return "block rounded-md px-3 py-1.5 text-sm text-slate-300 no-underline hover:bg-navy-800 hover:text-white"


@register.simple_tag
def tab_class(request, *names):
    if _url_name(request) in names:
        return "whitespace-nowrap border-b-2 border-teal-brand px-3 py-2 text-sm font-semibold text-teal-800 no-underline"
    return "whitespace-nowrap border-b-2 border-transparent px-3 py-2 text-sm text-slate-600 no-underline hover:text-slate-900"


def _url_allowed(url, request):
    from urllib.parse import urlsplit

    from django.urls import Resolver404, resolve

    from apps.ui.sections import page_allowed

    try:
        name = resolve(urlsplit(url).path).url_name
    except Resolver404:
        return True
    return name is None or page_allowed(name, request.user)


@register.filter
def if_allowed(url, request):
    """The url if the person may open its page, else "" (an action the person cannot use is not shown)."""
    return url if url and _url_allowed(url, request) else ""


@register.filter
def allowed(items, request):
    """Menu items [{label, url, ...}] whose page the person may open (apps/ui/sections.page_allowed)."""
    return [item for item in items or () if _url_allowed(item.get("url", ""), request)]


@register.simple_tag
def sidebar(request):
    from apps.ui.navigation import sidebar as build

    return build(section_of(request), _url_name(request), request.user)


@register.simple_tag
def money_word(request, name):
    """A money list's name for this person: «Кассовая книга» at the cash desk, «Движение по счетам» at the bank."""
    from apps.ui.navigation import money_word as word

    return word(name, request.user)


@register.simple_tag
def block_of(request):
    """The block of the workplace's top bar this page belongs to (apps/ui/navigation.py)."""
    from apps.ui.navigation import BLOCK_OF_SECTION

    return BLOCK_OF_SECTION.get(section_of(request), "")


@register.simple_tag
def favorite_star(request):
    """The star in a page's title: adds the page to «Избранное» or takes it out (static/js/favorites.js)."""
    from django.middleware.csrf import get_token
    from django.urls import reverse
    from django.utils.html import format_html

    from apps.ui.favorites import star

    state = star(request)
    if state is None:
        return ""
    return format_html(
        '<button type="button" class="fav-star{}" data-favorite-star data-url="{}" data-action="{}" data-csrf="{}" '
        'aria-pressed="{}" title="{}">{}<span class="sr-only">Избранное</span></button>',
        " is-on" if state["on"] else "",
        state["url"],
        reverse("favorite_toggle"),
        get_token(request),
        "true" if state["on"] else "false",
        "Убрать из избранного" if state["on"] else "Добавить в избранное",
        icon("star", "h-5 w-5"),
    )


# Line icons (24×24, stroke = currentColor). Same set as the UI prototype.
_ICONS = {
    "home": '<path d="M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
    "wheat": '<path d="M12 21V8"/><path d="M12 14c-3 0-5-2-5-5 3 0 5 2 5 5z"/><path d="M12 14c3 0 5-2 5-5-3 0-5 2-5 5z"/><path d="M12 9c-2.4 0-4-1.7-4-4 2.4 0 4 1.7 4 4z"/><path d="M12 9c2.4 0 4-1.7 4-4-2.4 0-4 1.7-4 4z"/>',
    "box": '<path d="M21 8 12 3 3 8v8l9 5 9-5zM3 8l9 5 9-5M12 13v8"/>',
    "factory": '<path d="M3 21V10l6 4v-4l6 4V5h6v16zM3 21h18M7 17h2M12 17h2M17 17h2"/>',
    "cart": '<path d="M3 4h2l2.4 11.2a1 1 0 0 0 1 .8h9.3a1 1 0 0 0 1-.8L20.5 8H6.2"/><circle cx="9" cy="20" r="1.3"/><circle cx="17" cy="20" r="1.3"/>',
    "wallet": '<path d="M4 7h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2zM4 7l11-3v3M16 13.5h.01"/>',
    "stack": '<path d="M12 3 3 7.5l9 4.5 9-4.5zM3 12l9 4.5 9-4.5M3 16.5 12 21l9-4.5"/>',
    "chart": '<path d="M4 20V11M10 20V5M16 20v-7M21 20H3"/>',
    "flask": '<path d="M9 3h6M10 3v6l-5.6 9.6A1.6 1.6 0 0 0 5.8 21h12.4a1.6 1.6 0 0 0 1.4-2.4L14 9V3M7.5 15h9"/>',
    "book": '<path d="M4 4.5A1.5 1.5 0 0 1 5.5 3H20v15H5.5A1.5 1.5 0 0 0 4 19.5zM4 19.5A1.5 1.5 0 0 0 5.5 21H20"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "x": '<path d="M6 6l12 12M18 6 6 18"/>',
    "link": '<path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7"/><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7"/>',
    "print": '<path d="M7 9V3h10v6M7 18H5a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2M7 14h10v7H7z"/>',
    "download": '<path d="M12 4v11M7 10.5l5 5 5-5M4 20h16"/>',
    "check": '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
    "menu": '<path d="M4 6h16M4 12h16M4 18h16"/>',
    "logout": '<path d="M15 4h4v16h-4M10 8l-4 4 4 4M6 12h11"/>',
    "star": '<path d="m12 3.6 2.6 5.3 5.8.8-4.2 4.1 1 5.8L12 16.9l-5.2 2.7 1-5.8-4.2-4.1 5.8-.8z"/>',
    "back": '<path d="M19 12H5M11 6l-6 6 6 6"/>',
    "forward": '<path d="M5 12h14M13 6l6 6-6 6"/>',
    "eye": '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/>',
}


@register.simple_tag
def icon(name, size="h-5 w-5"):
    from django.utils.html import format_html
    from django.utils.safestring import mark_safe

    return format_html(
        '<svg class="{} shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{}</svg>',
        size,
        mark_safe(_ICONS.get(name, "")),
    )
