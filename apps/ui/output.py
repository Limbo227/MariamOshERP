"""Выпуск продукции: the technologist types what was packed today, product by product."""

import json
from decimal import Decimal

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.core.models import Document
from apps.core.posting import delete_document
from apps.inventory.checks import counts_in_sacks, packed_weight_kg
from apps.inventory.models import Product, StockMove
from apps.production.models import OutputLine, ProductionReport
from apps.production.recipes import recipes_for_outputs
from apps.production.services import record_daily_output, update_daily_output
from apps.ui.fields import parse_day
from apps.ui.formatting import format_qty, unit_label
from apps.ui.http import erp_page, error_text, pager
from apps.ui.lines import Catalog, blank_rows, finished_products, read_rows


def _catalog():
    return Catalog(finished_products().select_related("sack"))


def _consumption(catalog, report):
    products = catalog.products
    recipes = recipes_for_outputs([p.pk for p in products], report)
    result = {}
    for p in products:
        version = recipes.get(p.pk)
        if version:
            rows = [(line.product, line.quantity) for line in version.materials.all()] if version.enabled else []
        elif p.sack_id and counts_in_sacks(p):
            rows = [(p.sack, 1)]
        else:
            rows = []
        data = {
            "version": version.number if version else None,
            "materials": [
                {"id": item.pk, "name": item.name, "unit": unit_label(item.unit), "rate": str(qty)}
                for item, qty in rows
            ],
        }
        for label in (p.name, p.sku):
            matched, _error = catalog.find(label)
            if matched == p:
                result[label] = data
    return result, json.dumps({pk: v.number for pk, v in recipes.items() if v})


def _shown_count(product, line):
    """The number the technologist typed back then: sacks for packed goods, quantity otherwise."""
    if product.unit == Product.Unit.KG and product.package_kg and line.bags:
        return line.bags
    return line.quantity


def _summary(report):
    sacks = 0
    kg = Decimal("0")
    for line in report.outputs.all():
        product = line.product
        if counts_in_sacks(product):
            sacks += int(_shown_count(product, line))
        weight = packed_weight_kg(product, _shown_count(product, line))
        if weight is not None:
            kg += weight
    return sacks, kg


@erp_page
def production_list(request):
    reports = (
        ProductionReport.objects.select_related("document", "document__reversal")
        .prefetch_related(Prefetch("outputs", queryset=OutputLine.objects.select_related("product").order_by("pk")))
        .exclude(document__kind="REVERSAL")
        .order_by("-document__effective_date", "-pk")
    )
    page, query = pager(request, reports, per_page=30)
    rows = []
    for report in page:
        sacks, kg = _summary(report)
        rows.append(
            {
                "report": report,
                "sacks": sacks,
                "kg": kg,
                "products": ", ".join(line.product.name for line in report.outputs.all()),
                "cancelled": hasattr(report.document, "reversal"),
            }
        )
    return render(request, "ui/production_list.html", {"rows": rows, "page": page, "query": query})


def _rows_from_report(report):
    rows = []
    for line in report.outputs.select_related("product").order_by("pk"):
        rows.append(
            {"product": line.product.name, "count": format_qty(_shown_count(line.product, line)), "price": "", "error": ""}
        )
    return rows


def _output_page(request, report=None):
    """One table for a new day and for a day already posted (1C style: open, change, post again)."""
    catalog = _catalog()
    if report is not None:
        effective_date = report.document.effective_date
        note = report.document.note
        shown = _rows_from_report(report)
        while len(shown) < 6:
            shown.extend(blank_rows(1))
        locked = (
            "Выпуск отменён и остаётся в журнале. Изменить или удалить его нельзя."
            if Document.objects.filter(reverses=report.document).exists()
            else ""
        )
    else:
        effective_date = timezone.localdate()
        note = ""
        shown = blank_rows(8)
        locked = ""
    error = ""
    if request.method == "POST" and not locked:
        note = (request.POST.get("note") or "").strip()
        typed = parse_day(request.POST.get("effective_date"))
        if typed is None:
            error = "Укажите дату выпуска в виде ДД/ММ/ГГГГ."
        else:
            effective_date = typed
        rows, shown, bad = read_rows(request, catalog)
        if "recipe_versions" in request.POST:
            try:
                seen = json.loads(request.POST["recipe_versions"])
            except (ValueError, RecursionError):
                seen = None
            if isinstance(seen, dict):
                for row in rows:
                    row["expected_recipe"] = seen.get(str(row["product"].pk), 0)
            else:
                error = "Обновите страницу и проверьте состав выпуска."
        if not bad and not error:
            try:
                if report is not None:
                    saved = update_daily_output(
                        report, effective_date=effective_date, rows=rows, note=note, actor=request.user
                    )
                else:
                    saved = record_daily_output(effective_date=effective_date, rows=rows, note=note, actor=request.user)
            except ValidationError as exc:
                error = error_text(exc)
            else:
                sacks, kg = _summary(saved)
                verb = "изменён и проведён заново" if report is not None else "проведён"
                messages.success(
                    request,
                    f"Выпуск {saved.document.number} {verb}: {format_qty(sacks)} мешков, {format_qty(kg)} кг. "
                    "Складские движения записаны.",
                )
                return redirect("production_list")
        elif bad and not error:
            error = "Проверьте строки, отмеченные красным."
        while len(shown) < 6:
            shown.extend(blank_rows(1))
    consumption, recipe_versions = _consumption(catalog, report)
    context = {
        "catalog": catalog,
        "catalog_info": catalog.info,
        "consumption": consumption,
        "recipe_versions": recipe_versions,
        "rows": shown,
        "effective_date": effective_date,
        "note": note,
        "error": error,
        "report": report,
        "locked": locked,
    }
    if report is not None:
        context.update(
            {
                "state": "cancelled" if locked else "posted",
                "materials_used": StockMove.objects.filter(document=report.document, qty_delta__lt=0)
                .select_related("product", "location__warehouse")
                .order_by("product__name"),
                "doc_menu": []
                if locked
                else [
                    {"label": "Новый выпуск", "url": reverse("production_create")},
                    {
                        "label": "Удалить",
                        "url": reverse("production_delete", args=[report.pk]),
                        "post": True,
                        "danger": True,
                        "confirm": "Удалить выпуск? Продукция уйдёт со склада, материалы вернутся.",
                    },
                ],
            }
        )
    return render(request, "ui/production_form.html", context)


@erp_page
def production_create(request):
    return _output_page(request)


@erp_page
def production_detail(request, pk):
    """The day opened from the journal: the same table it was typed in."""
    report = get_object_or_404(ProductionReport.objects.select_related("document", "document__actor"), pk=pk)
    return _output_page(request, report)


@erp_page
@require_POST
def production_delete(request, pk):
    report = get_object_or_404(ProductionReport.objects.select_related("document"), pk=pk)
    number = report.document.number
    try:
        delete_document(report.document, actor=request.user)
    except ValidationError as exc:
        messages.error(request, error_text(exc))
        return redirect("production_detail", pk)
    messages.success(request, f"Выпуск {number} удалён: продукция снята со склада, материалы вернулись.")
    return redirect("production_list")
