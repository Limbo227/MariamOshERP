"""Лаборатория: паспорт поставки, анализы вагонов, контроль муки. Только наблюдение — ничего не блокирует."""

from datetime import date

from django import forms
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from apps.procurement.models import Shipment, ShipmentWagon
from apps.quality.models import FlourCheck, ShipmentPassport, WagonAnalysis
from apps.quality.services import (
    FLOUR_NORMS,
    STATUSES,
    WHEAT,
    flour_cells,
    flour_columns,
    flour_status,
    norm_text,
    wagon_status,
    wheat_cells,
    wheat_columns,
)
from apps.ui.fields import LooseDecimalField, StyledModelForm
from apps.ui.http import erp_page, pager

WHEAT_KEYS = [key for key, *_rest in WHEAT]


FLOUR_KEYS = ["moisture", "ash", "whiteness", "gluten", "idk"]


class PassportForm(StyledModelForm):
    class Meta:
        model = ShipmentPassport
        fields = ["number", "issued_on", *WHEAT_KEYS]
        field_classes = {key: LooseDecimalField for key in WHEAT_KEYS}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for key, _name, _unit, low, high, _drift, places in WHEAT:
            self.fields[key].help_text = f"Норма {norm_text(low, high, places)}"


class WagonAnalysisForm(StyledModelForm):
    class Meta:
        model = WagonAnalysis
        fields = ["analysed_on", *WHEAT_KEYS, "note"]
        field_classes = {key: LooseDecimalField for key in WHEAT_KEYS}
        widgets = {"note": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, passport=None, **kwargs):
        super().__init__(*args, **kwargs)
        for key, _name, _unit, low, high, _drift, places in WHEAT:
            hint = f"Норма {norm_text(low, high, places)}"
            given = getattr(passport, key) if passport else None
            if given is not None:
                hint += f" · паспорт {given:.{places}f}".replace(".", ",")
            self.fields[key].help_text = hint
        self.fields["note"].required = False


class FlourCheckForm(StyledModelForm):
    class Meta:
        model = FlourCheck
        fields = ["checked_on", "checked_at", "grade", *FLOUR_KEYS, "decision"]
        field_classes = {key: LooseDecimalField for key in FLOUR_KEYS}
        widgets = {
            "checked_at": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
            "decision": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["decision"].required = False
        self.fields["decision"].help_text = "Технолог пишет, если есть отклонение."


def _shipments():
    return Shipment.objects.select_related("order__supplier", "order__contract").prefetch_related(
        "order__lines__product"
    )


def _wheat_name(shipment):
    lines = list(shipment.order.lines.all())
    return lines[0].product.name if lines else "—"


@erp_page
def lab_wagons(request):
    """Every typed wagon with our analysis next to the delivery passport."""
    shipments = _shipments()
    chosen = request.GET.get("shipment") or ""
    if chosen.isdigit():
        shipments = shipments.filter(pk=chosen)
    wagons = (
        ShipmentWagon.objects.filter(shipment__in=shipments)
        .select_related("shipment__order__supplier", "shipment__order__contract")
        .prefetch_related("shipment__order__lines__product")
        .order_by("-shipment_id", "pk")
    )
    q = (request.GET.get("q") or "").strip()
    if q:
        wagons = wagons.filter(wagon_number__icontains=q)
    wagons = list(wagons)
    shipment_ids = {w.shipment_id for w in wagons}
    passports = {p.shipment_id: p for p in ShipmentPassport.objects.filter(shipment_id__in=shipment_ids)}
    analyses = {
        (a.shipment_id, a.wagon_number): a
        for a in WagonAnalysis.objects.filter(shipment_id__in=shipment_ids).select_related("analyst")
    }
    rows = []
    for wagon in wagons:
        passport = passports.get(wagon.shipment_id)
        analysis = analyses.get((wagon.shipment_id, wagon.wagon_number))
        rows.append(
            {
                "wagon": wagon,
                "shipment": wagon.shipment,
                "wheat": _wheat_name(wagon.shipment),
                "passport": passport,
                "analysis": analysis,
                "cells": wheat_cells(analysis, passport),
                "status": wagon_status(analysis, passport),
            }
        )
    counts = {status["code"]: 0 for status in STATUSES}
    for row in rows:
        counts[row["status"]["code"]] += 1
    only = request.GET.get("status") or ""
    if only:
        rows = [row for row in rows if row["status"]["code"] == only]
    page, query = pager(request, rows, per_page=40)
    return render(
        request,
        "ui/lab_wagons.html",
        {
            "rows": page,
            "page": page,
            "query": query,
            "columns": wheat_columns(),
            "tabs": [{**status, "count": counts[status["code"]]} for status in STATUSES],
            "total": sum(counts.values()),
            "only": only,
            "q": q,
            "shipment_id": chosen,
            "shipments": Shipment.objects.filter(wagons__isnull=False).distinct().order_by("-pk")[:60],
        },
    )


@erp_page
def lab_wagon(request, shipment_pk, number):
    shipment = get_object_or_404(_shipments(), pk=shipment_pk)
    wagon = get_object_or_404(ShipmentWagon, shipment=shipment, wagon_number=number)
    passport = ShipmentPassport.objects.filter(shipment=shipment).first()
    analysis = WagonAnalysis.objects.filter(shipment=shipment, wagon_number=number).first()
    if analysis is None:
        analysis = WagonAnalysis(shipment=shipment, wagon_number=number, analysed_on=timezone.localdate())
    form = WagonAnalysisForm(request.POST or None, instance=analysis, passport=passport)
    if request.method == "POST" and form.is_valid():
        saved = form.save(commit=False)
        saved.analyst = request.user
        saved.save()
        status = wagon_status(saved, passport)
        messages.success(request, f"Анализ вагона {number} сохранён: {status['label'].lower()}.")
        return redirect(request.POST.get("next") or reverse("lab_wagons"))
    return render(
        request,
        "ui/lab_wagon_form.html",
        {
            "form": form,
            "shipment": shipment,
            "wagon": wagon,
            "passport": passport,
            "wheat": _wheat_name(shipment),
            "next": request.GET.get("next") or "",
        },
    )


@erp_page
def lab_passport(request, shipment_pk):
    shipment = get_object_or_404(_shipments(), pk=shipment_pk)
    passport = ShipmentPassport.objects.filter(shipment=shipment).first() or ShipmentPassport(shipment=shipment)
    form = PassportForm(request.POST or None, instance=passport)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Паспорт качества поставки №{shipment.pk} сохранён.")
        return redirect(request.POST.get("next") or reverse("lab_wagons") + f"?shipment={shipment.pk}")
    return render(
        request,
        "ui/lab_passport_form.html",
        {"form": form, "shipment": shipment, "wheat": _wheat_name(shipment), "next": request.GET.get("next") or ""},
    )


def _day(value):
    try:
        return date.fromisoformat(value) if value else timezone.localdate()
    except ValueError:
        return timezone.localdate()


@erp_page
def lab_flour(request):
    day = _day(request.GET.get("day"))
    editing = None
    if (request.GET.get("edit") or "").isdigit():
        editing = FlourCheck.objects.filter(pk=request.GET["edit"]).first()
    now = timezone.localtime()
    initial = {"checked_on": day, "checked_at": now.strftime("%H:%M"), "grade": FlourCheck.Grade.TOP}
    form = FlourCheckForm(request.POST or None, instance=editing, initial=None if editing else initial)
    if request.method == "POST" and form.is_valid():
        check = form.save(commit=False)
        if check.analyst_id is None:
            check.analyst = request.user
        check.save()
        status = flour_status(check)
        messages.success(request, f"Проба {check.checked_at:%H:%M} ({check.get_grade_display()}) сохранена: {status['label'].lower()}.")
        return redirect(f"{reverse('lab_flour')}?day={check.checked_on:%Y-%m-%d}")
    checks = list(FlourCheck.objects.filter(checked_on=day).select_related("analyst"))
    rows = [{"check": check, "cells": flour_cells(check), "status": flour_status(check)} for check in checks]
    deviations = [row for row in rows if row["status"]["kind"] == "bad"]
    norms = [
        {"grade": label, "cells": flour_columns(value)} for value, label in FlourCheck.Grade.choices if value in FLOUR_NORMS
    ]
    return render(
        request,
        "ui/lab_flour.html",
        {
            "day": day,
            "form": form,
            "editing": editing,
            "rows": rows,
            "columns": flour_columns(),
            "deviations": deviations,
            "norms": norms,
        },
    )
