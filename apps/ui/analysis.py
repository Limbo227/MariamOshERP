"""Reports of the company: «Продажи», «Дебиторы» with a party's statement, «Движение запасов».

Each report has a period and filters on top, prints, and downloads as a file Excel opens (?export=csv).
«Денежный поток» is apps/ui/cashier.report_cashflow.
"""

from decimal import Decimal
from urllib.parse import urlencode

from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET

from apps.core.models import Currency, Party
from apps.finance import debtors as debts
from apps.inventory.models import Product, ProductCategory, Warehouse
from apps.inventory.reports import stock_movement
from apps.sales.reports import BY, month_label, sales_report
from apps.ui.access import has_right
from apps.ui.export import csv_response, wants_file
from apps.ui.fields import parse_day
from apps.ui.formatting import unit_label
from apps.ui.http import erp_page, reversed_ids
from apps.ui.related import document_links
from apps.ui.roles import BANK, CASH, PURCHASE, SALES


def report_period(request):
    """From the first of this month to today, unless the person chose. A reversed period is turned round."""
    today = timezone.localdate()
    start = parse_day(request.GET.get("date_from"), today.replace(day=1))
    end = parse_day(request.GET.get("date_to"), today)
    return (end, start) if end < start else (start, end)


def _chosen(model, value, **filters):
    if not value or not str(value).isdigit():
        return None
    return model.objects.filter(pk=value, **filters).first()


def _query(request, **changes):
    params = request.GET.copy()
    params.pop("export", None)
    for key, value in changes.items():
        if value in (None, ""):
            params.pop(key, None)
        else:
            params[key] = value
    return params.urlencode()


# ---------- Продажи ----------


@erp_page
def report_sales(request):
    start, end = report_period(request)
    by = request.GET.get("by") if request.GET.get("by") in BY else "customers"
    months_mode = request.GET.get("months") == "1"
    customer = _chosen(Party, request.GET.get("customer"))
    product = _chosen(Product, request.GET.get("product"))
    warehouse = _chosen(Warehouse, request.GET.get("warehouse"))
    rows, total, months = sales_report(start, end, by=by, customer=customer, product=product, warehouse=warehouse)
    sales_url = reverse("sale_list")
    period = {"date_from": start.isoformat(), "date_to": end.isoformat()}
    for row in rows:
        row.url = f"{sales_url}?{urlencode({**row.link, **period})}"
        row.month_values = [row.months.get(month) for month in months]
        for child in row.children:
            child.url = f"{sales_url}?{urlencode({**child.link, **period})}"
            child.month_values = [child.months.get(month) for month in months]
    total.month_values = [total.months.get(month) for month in months]
    if wants_file(request):
        return _sales_file(rows, total, months, by, months_mode, start, end)
    return render(
        request,
        "ui/report_sales.html",
        {
            "rows": rows,
            "total": total,
            "months": [month_label(month) for month in months],
            "months_mode": months_mode,
            "by": by,
            "by_tabs": [{"label": label, "query": _query(request, by=key), "active": key == by} for key, label in BY.items()],
            "date_from": start,
            "date_to": end,
            "customers": Party.objects.filter(is_customer=True).order_by("name"),
            "products": Product.objects.filter(sale_lines__isnull=False).distinct().order_by("name"),
            "warehouses": Warehouse.objects.order_by("name"),
            "customer": customer,
            "product": product,
            "warehouse": warehouse,
            "with_paid": total.paid is not None,
            "months_query": _query(request, months="" if months_mode else "1"),
            "export_query": _query(request, export="csv"),
        },
    )


def _sales_file(rows, total, months, by, months_mode, start, end):
    first = "Покупатель / товар" if by == "customers" else "Товар / покупатель"
    with_paid = total.paid is not None
    if months_mode:
        head = [first, *[month_label(month) for month in months], "Выручка"]
    else:
        head = [first, "Ед.", "Количество", "Вес, т", "Выручка", "Средняя цена"]
        if with_paid:
            head += ["Оплачено", "Долг по этим продажам"]
    out = [[f"Продажи с {start:%d.%m.%Y} по {end:%d.%m.%Y}"], head]

    def line(row, indent=""):
        if months_mode:
            return [indent + row.label, *row.month_values, row.revenue]
        cells = [indent + row.label, unit_label(row.unit), row.quantity if row.unit else "", row.tonnes, row.revenue, row.price]
        if with_paid:
            cells += [row.paid, row.debt]
        return cells

    for row in rows:
        out.append(line(row))
        out.extend(line(child, "    ") for child in row.children)
    out.append(line(total))
    return csv_response(f"prodazhi-{start:%Y%m%d}-{end:%Y%m%d}", out)


# ---------- Дебиторы ----------


def _debt_tabs(user):
    """The tabs this person may see: customers with sales, suppliers with purchases, the group and loans with money."""
    allowed = []
    if has_right(user, SALES):
        allowed.append("customers")
    if has_right(user, CASH) or has_right(user, BANK):
        allowed += ["group", "loans"]
    if has_right(user, PURCHASE):
        allowed.append("suppliers")
    return allowed


@erp_page
def report_debtors(request):
    start, end = report_period(request)
    allowed = _debt_tabs(request.user)
    tab = request.GET.get("tab") if request.GET.get("tab") in allowed else "all"
    q = (request.GET.get("q") or "").strip()
    only_open = request.GET.get("only") == "open"
    lines = [line for line in debts.debtors(start, end, q=q) if line.tab in allowed]
    everyone = debts.together(lines)
    if only_open:
        lines = [line for line in lines if line.closing]
        everyone = [line for line in everyone if line.closing]
    counts = {key: 0 for key in debts.TABS}
    counts["all"] = len(everyone)
    for line in lines:
        counts[line.tab] += 1
    shown = everyone if tab == "all" else [line for line in lines if line.tab == tab]
    period = {"date_from": start.isoformat(), "date_to": end.isoformat()}
    for line in shown:
        query = {**period, "currency": line.currency, **({} if tab == "all" else {"tab": tab})}
        line.url = f"{reverse('report_debtor', args=[line.party.pk])}?{urlencode(query)}"
    totals = debts.totals(shown)
    soms = [line.closing for line in shown if line.currency == "KGS"]
    if wants_file(request):
        return _debtors_file(shown, totals, start, end, debts.TABS[tab])
    tabs = [
        {"key": key, "label": label, "count": counts[key], "query": _query(request, tab="" if key == "all" else key)}
        for key, label in debts.TABS.items()
        if key == "all" or key in allowed
    ]
    return render(
        request,
        "ui/report_debtors.html",
        {
            "lines": shown,
            "totals": totals,
            "tabs": tabs,
            "tab": tab,
            "q": q,
            "only_open": only_open,
            "date_from": start,
            "date_to": end,
            "with_other": any(line.other for line in shown),
            "owed_to_us": sum((amount for amount in soms if amount > 0), Decimal(0)),
            "we_owe": -sum((amount for amount in soms if amount < 0), Decimal(0)),
            "export_query": _query(request, export="csv"),
        },
    )


def _debtors_file(lines, totals, start, end, title):
    head = ["Контрагент", "Валюта", f"На {start:%d.%m.%Y}", "За товар", "Передали деньги", "Получили деньги", "Прочее", f"На {end:%d.%m.%Y}"]
    out = [[f"Дебиторы: {title.lower()}, с {start:%d.%m.%Y} по {end:%d.%m.%Y}. Плюс — нам должны, минус — мы должны."], head]
    for line in lines:
        out.append([line.party.name, line.currency, line.opening, line.goods, line.given, line.received, line.other, line.closing])
    for total in totals:
        out.append(["Итого", total.currency, total.opening, total.goods, total.given, total.received, total.other, total.closing])
    return csv_response(f"debitory-{start:%Y%m%d}-{end:%Y%m%d}", out)


@erp_page
@require_GET
def report_group(request):
    start, end = report_period(request)
    parties = Party.objects.filter(is_group=True).order_by("name")
    party = _chosen(Party, request.GET.get("party"), is_group=True)
    currency = request.GET.get("currency") or Currency.KGS
    mode = request.GET.get("mode") or "all"
    if currency not in Currency.values or mode not in ("all", "goods", "money"):
        raise Http404
    context = {"parties": parties, "party": party, "currency": currency, "currencies": Currency.values,
               "date_from": start, "date_to": end, "mode": mode, "export_query": _query(request, export="csv")}
    if party:
        opening, rows, closing, totals = debts.group_statement(party, start, end, currency)
        shown = [row for row in rows if mode == "all" or row["type"] == mode]
        links = document_links(request.user, {row["source"] for row in shown})
        cancelled = reversed_ids(row["document_id"] for row in shown)
        for row in shown:
            row["url"] = links.get(row["source"])
            row["cancelled"] = row["document_id"] in cancelled
        context.update(opening=opening, rows=shown, closing=closing, absolute=abs(closing), totals=totals)
        if wants_file(request):
            out = [
                [f"Сверка с {party.name}, {start:%d.%m.%Y} — {end:%d.%m.%Y}, {currency}"],
                ["Общее сальдо на начало", opening], ["Обороты", "Передали", "Получили"],
                ["Товары", totals["goods_out"], totals["goods_in"]],
                ["Деньги", totals["money_out"], totals["money_in"]],
                ["Касса", totals["cash_out"], totals["cash_in"]],
                ["Банк", totals["bank_out"], totals["bank_in"]],
                ["Общее сальдо на конец (+ нам, − мы)", closing],
                [{"all": "Все операции", "goods": "Только товары", "money": "Только деньги"}[mode]],
                ["Дата", "Номер", "Операция", "Передали", "Получили", "Общее сальдо", "Основание"],
            ]
            for row in shown:
                out.append([row["effective_date"], row["document__number"], row["label"], row.get("out"),
                            row.get("in"), row["balance"], row["memo"]])
            return csv_response(f"group-{party.pk}-{start:%Y%m%d}-{end:%Y%m%d}", out)
    return render(request, "ui/report_group.html", context)


def _link_documents(user, rows):
    """A sale or a money document of the statement opens on click, for a person who may open it."""
    links = document_links(user, {row["document_id"] for row in rows})
    for row in rows:
        row["url"] = links.get(row["document_id"])


COLUMN_LABELS = {"goods": "За товар", "given": "Передали деньги", "received": "Получили деньги", "other": "Прочее"}


@erp_page
def report_debtor(request, pk):
    party = get_object_or_404(Party, pk=pk)
    start, end = report_period(request)
    currency = request.GET.get("currency") or "KGS"
    # Only the settlements of the tab it was opened from, and only those the person may see.
    allowed = _debt_tabs(request.user)
    tab = request.GET.get("tab") if request.GET.get("tab") in allowed else "all"
    lanes = debts.tab_lanes(party, allowed if tab == "all" else [tab])
    if not lanes:
        raise PermissionDenied
    opening, rows, closing = debts.statement(party, start, end, currency, lanes)
    for row in rows:
        row["column_label"] = COLUMN_LABELS[row["column"]]
    if wants_file(request):
        what = "" if tab == "all" else f" ({debts.TABS[tab].lower()})"
        out = [
            [f"{party.name}{what}: акт сверки с {start:%d.%m.%Y} по {end:%d.%m.%Y}, {currency}. Плюс — нам должны, минус — мы должны."],
            ["Дата", "Документ", "Что", "Сумма", "Остаток", "Комментарий"],
            [start, "", "На начало", "", opening, ""],
        ]
        for row in rows:
            out.append([row["effective_date"], row["document__number"], row["column_label"], row["signed"], row["balance"], row["document__note"]])
        out.append([end, "", "На конец", "", closing, ""])
        return csv_response(f"akt-sverki-{party.pk}-{start:%Y%m%d}-{end:%Y%m%d}", out)
    _link_documents(request.user, rows)
    cancelled = reversed_ids(row["document_id"] for row in rows)
    for row in rows:
        row["cancelled"] = row["document_id"] in cancelled
    back = reverse("report_debtors") + "?" + urlencode(
        {"date_from": start.isoformat(), "date_to": end.isoformat(), **({} if tab == "all" else {"tab": tab})}
    )
    return render(
        request,
        "ui/report_debtor.html",
        {
            "party": party,
            "tab": tab,
            "what": "" if tab == "all" else debts.TABS[tab].lower(),
            "rows": rows,
            "opening": opening,
            "closing": closing,
            "currency": currency,
            "date_from": start,
            "date_to": end,
            "back": back,
            "export_query": _query(request, export="csv"),
        },
    )


# ---------- Движение запасов ----------


@erp_page
def report_stock(request):
    start, end = report_period(request)
    warehouse = _chosen(Warehouse, request.GET.get("warehouse"))
    product = _chosen(Product, request.GET.get("product"))
    category = _chosen(ProductCategory, request.GET.get("category"))
    party = _chosen(Party, request.GET.get("party"))
    stores = stock_movement(start, end, warehouse=warehouse, product=product, category=category, party=party)
    moves_url = reverse("move_list")
    for store in stores:
        for line in store.lines:
            line.unit_label = unit_label(line.unit)
            line.url = f"{moves_url}?" + urlencode(
                {"warehouse": store.warehouse_id, "product": line.product_id, "date_from": start.isoformat(), "date_to": end.isoformat()}
            )
    if wants_file(request):
        out = [[f"Движение запасов с {start:%d.%m.%Y} по {end:%d.%m.%Y}" + (f", {party.name}" if party else "")]]
        out.append(["Склад / номенклатура", "Ед.", "Начало", "Приход", "Расход", "Конец"])
        for store in stores:
            out.append([store.name])
            for line in store.lines:
                balances = ("", "") if party else (line.opening, line.closing)
                out.append(["    " + line.name, line.unit_label, balances[0], line.incoming, line.outgoing, balances[1]])
        return csv_response(f"dvizhenie-zapasov-{start:%Y%m%d}-{end:%Y%m%d}", out)
    return render(
        request,
        "ui/report_stock.html",
        {
            "stores": stores,
            "date_from": start,
            "date_to": end,
            "warehouses": Warehouse.objects.order_by("name"),
            "products": Product.objects.order_by("name"),
            "categories": ProductCategory.objects.order_by("name"),
            "parties": Party.objects.filter(active=True).order_by("name"),
            "warehouse": warehouse,
            "product": product,
            "category": category,
            "party": party,
            "export_query": _query(request, export="csv"),
        },
    )
