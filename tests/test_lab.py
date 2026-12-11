"""Лаборатория и вагоны: паспорт поставки, анализ вагона, контроль муки. Ничего из этого не блокирует приёмку."""

from datetime import date
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.procurement.models import RailwayStation, Shipment
from apps.procurement.services import (
    declare_wagons,
    record_contract,
    record_purchase,
    record_shipment,
)
from apps.quality.models import FlourCheck, ShipmentPassport, WagonAnalysis
from apps.quality.services import wagon_states
from tests.test_document_pages import office  # noqa: F401

pytestmark = pytest.mark.django_db

DAY = date(2026, 11, 20)

PASSPORT = {
    "moisture": "13,1",
    "weed": "0,8",
    "grain_admixture": "2,0",
    "nature": "768",
    "vitreousness": "54",
    "gluten": "25,2",
    "idk": "74",
}


@pytest.fixture
def delivery(office):  # noqa: F811
    contract = record_contract(supplier=office.grain_supplier, number="292", contract_date=DAY, currency="RUB")
    order = record_purchase(
        supplier=office.grain_supplier,
        effective_date=DAY,
        lines=[{"product": office.wheat, "quantity": Decimal("140000"), "price": Decimal("19")}],
        currency="RUB",
        contract=contract,
        specification_number="1",
    )
    station = RailwayStation.objects.create(name="Кулунда")
    shipment = record_shipment(
        order=order, quantity=Decimal("140000"), departure_station=station, wagon_count=2, arrival_date=DAY
    )
    return shipment, station, order


def test_shipment_posts_with_wagons_left_blank_and_keeps_waybill_and_declaration(office, delivery):  # noqa: F811
    shipment, station, order = delivery
    c = office.client
    response = c.post(
        reverse("shipment_detail", args=[shipment.pk]),
        {
            "order": order.pk,
            "departure_station": station.pk,
            "quantity": "140000",
            "wagon_count": "2",
            "arrival_date": "2026-11-20",
            "declaration": "41713/261126/0045821",
            "action": "post",
        },
    )
    assert response.status_code == 302
    shipment.refresh_from_db()
    assert shipment.status == Shipment.Status.POSTED
    assert shipment.declaration == "41713/261126/0045821"
    response = c.post(
        reverse("shipment_wagons", args=[shipment.pk]),
        {"wagon_number": ["94051231", ""], "waybill": ["30558410", ""], "weight_kg": ["69800", ""]},
    )
    assert response.status_code == 302
    wagon = shipment.wagons.get()
    assert wagon.waybill == "30558410"
    page = c.get(reverse("shipment_detail", args=[shipment.pk])).content.decode()
    assert "30558410" in page and "Ждёт анализа" in page


def test_wagon_analysis_is_compared_with_the_delivery_passport(office, delivery):  # noqa: F811
    shipment, _station, _order = delivery
    declare_wagons(
        shipment,
        [{"wagon_number": "94051231", "weight_kg": "69800"}, {"wagon_number": "94051232", "weight_kg": "70200"}],
        complete=True,
    )
    c = office.client
    assert c.post(reverse("lab_passport", args=[shipment.pk]), {"number": "ПК-1241", **PASSPORT}).status_code == 302
    assert ShipmentPassport.objects.get(shipment=shipment).gluten == Decimal("25.20")

    good = {**PASSPORT, "moisture": "13,4", "analysed_on": "2026-11-27"}
    assert c.post(reverse("lab_wagon", args=[shipment.pk, "94051231"]), good).status_code == 302
    drift = {**PASSPORT, "nature": "752", "analysed_on": "2026-11-27"}
    assert c.post(reverse("lab_wagon", args=[shipment.pk, "94051232"]), drift).status_code == 302
    states = wagon_states(shipment)
    assert states["94051231"]["label"] == "В норме"
    assert states["94051232"]["label"] == "Расхождение с паспортом"

    low = {**PASSPORT, "gluten": "21,8", "analysed_on": "2026-11-27"}
    c.post(reverse("lab_wagon", args=[shipment.pk, "94051232"]), low)
    assert wagon_states(shipment)["94051232"]["label"] == "Ниже нормы"
    assert WagonAnalysis.objects.count() == 2

    # Retyping the wagon list keeps the analyses: they are kept by wagon number.
    declare_wagons(
        shipment,
        [{"wagon_number": "94051231", "weight_kg": "70000"}, {"wagon_number": "94051232", "weight_kg": "70000"}],
    )
    assert wagon_states(shipment)["94051231"]["label"] == "В норме"

    page = c.get(reverse("lab_wagons")).content.decode()
    assert "94051232" in page and "Ниже нормы" in page
    assert c.get(reverse("lab_wagons"), {"status": "bad"}).context["rows"].object_list[0]["wagon"].wagon_number == "94051232"


def test_partial_analysis_stays_in_progress(office, delivery):  # noqa: F811
    shipment, _station, _order = delivery
    declare_wagons(shipment, [{"wagon_number": "1", "weight_kg": "140000"}])
    office.client.post(reverse("lab_wagon", args=[shipment.pk, "1"]), {"moisture": "13,0", "analysed_on": "2026-11-27"})
    assert wagon_states(shipment)["1"]["label"] == "На анализе"


@pytest.mark.section("flour")
def test_flour_check_flags_values_outside_the_grade_norm(office):  # noqa: F811
    c = office.client
    url = reverse("lab_flour")
    assert c.get(url).status_code == 200
    ok = {"checked_on": "2026-11-28", "checked_at": "08:30", "grade": "TOP", "moisture": "14,2", "ash": "0,53", "whiteness": "55", "gluten": "28,6", "idk": "72"}
    bad = {**ok, "checked_at": "12:30", "ash": "0,56", "whiteness": "53"}
    assert c.post(url, ok).status_code == 302
    assert c.post(url, bad).status_code == 302
    page = c.get(url, {"day": "2026-11-28"})
    statuses = [row["status"]["label"] for row in page.context["rows"]]
    assert statuses == ["В норме", "Отклонение"]
    check = FlourCheck.objects.get(checked_at="12:30")
    edit = {**bad, "decision": "Поправил отбор на в/с. Повторная проба в 14:00"}
    c.post(f"{url}?day=2026-11-28&edit={check.pk}", edit)
    check.refresh_from_db()
    assert check.decision.startswith("Поправил отбор")
    assert FlourCheck.objects.count() == 2


@pytest.mark.section("flour")
def test_lab_is_in_the_sidebar(office):  # noqa: F811
    page = office.client.get(reverse("lab_wagons")).content.decode()
    assert "Лаборатория" in page and reverse("lab_flour") in page
