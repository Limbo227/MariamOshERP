"""What follows from the company in the list: the prefix of new numbers, the destination station."""

import pytest
from django.core.management import call_command
from django.db import transaction

from apps.core.services import next_number
from apps.procurement.models import RailwayStation
from tests.company_helpers import use_company

# ---- numbers ----


@pytest.mark.django_db
def test_new_numbers_carry_the_company_prefix_and_go_on_from_the_old_ones(settings):
    from apps.core.models import Document, NumberSequence

    use_company(settings, "mo")
    NumberSequence.objects.create(kind=Document.Kind.PURCHASE, last=123)
    with transaction.atomic():
        assert next_number(Document.Kind.PURCHASE) == "МО-PUR-000124"
        assert next_number(Document.Kind.RECEIPT) == "МО-RCP-000001"
    use_company(settings, "oil")
    with transaction.atomic():
        assert next_number(Document.Kind.MONEY) == "МПЗ-MON-000001"
    use_company(settings, None)
    with transaction.atomic():
        assert next_number(Document.Kind.PURCHASE) == "PUR-000125"


# ---- the destination station ----


def _shipment_form():
    from apps.ui.flow import ShipmentForm

    return ShipmentForm()


@pytest.mark.django_db
@pytest.mark.parametrize(("code", "station"), [("mo", "Ош"), ("dy", "Манас"), ("feed", "Манас")])
def test_the_destination_is_the_company_station_until_one_is_used(settings, code, station):
    use_company(settings, code)
    RailwayStation.objects.create(name="Ош")
    RailwayStation.objects.create(name="Манас")
    form = _shipment_form()
    assert form.fields["destination_station"].initial == RailwayStation.objects.get(name=station).pk
    assert f"станция предприятия — {station}" in form.fields["destination_station"].help_text


@pytest.mark.django_db
def test_a_company_without_its_own_station_gets_none(settings):
    use_company(settings, "oil")
    RailwayStation.objects.create(name="Манас")
    form = _shipment_form()
    assert form.fields["destination_station"].initial is None
    assert form.fields["destination_station"].help_text == "Подставляется последняя использованная."


@pytest.mark.django_db
def test_the_station_command_adds_the_company_station_once(settings):
    use_company(settings, "dy")
    call_command("seed_company_station", verbosity=0)
    call_command("seed_company_station", verbosity=0)
    assert list(RailwayStation.objects.values_list("name", flat=True)) == ["Манас"]
