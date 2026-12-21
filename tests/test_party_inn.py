"""ИНН of a contractor: optional, any country, a repeat is asked about once."""

import pytest
from django.urls import reverse

from apps.core.models import Party, User
from apps.ui.access import ensure_boss_group


@pytest.fixture
def boss(client):
    user = User.objects.create_user("boss", password="Boss-pass-1")
    user.groups.add(ensure_boss_group())
    client.force_login(user)
    return client

# ---- ИНН ----


PARTY = {"name": "ТОО «Астык»", "is_supplier": "on", "active": "on"}


@pytest.mark.django_db
def test_inn_of_any_country_is_kept_without_spaces(boss):
    for inn in ("01405 2010 00123", "7701234567", "770123456789", "kz 123456789012"):
        boss.post(reverse("party_create"), {**PARTY, "name": inn, "inn": inn})
    assert sorted(Party.objects.values_list("inn", flat=True)) == sorted(
        ["01405201000123", "7701234567", "770123456789", "KZ123456789012"]
    )


@pytest.mark.django_db
def test_a_repeated_inn_is_asked_about_once(boss):
    Party.objects.create(name="Астык", inn="123456789012", is_supplier=True)
    first = boss.post(reverse("party_create"), {**PARTY, "inn": "1234 5678 9012"})
    assert first.status_code == 200
    assert "ИНН 123456789012 уже есть у контрагента «Астык»" in first.content.decode()
    assert Party.objects.count() == 1
    second = boss.post(reverse("party_create"), {**PARTY, "inn": "1234 5678 9012", "confirm_inn": "123456789012"})
    assert second.status_code == 302
    assert Party.objects.filter(inn="123456789012").count() == 2


@pytest.mark.django_db
def test_editing_a_party_does_not_warn_about_its_own_inn(boss):
    party = Party.objects.create(name="Астык", inn="123456789012", is_supplier=True)
    response = boss.post(reverse("party_edit", args=[party.pk]), {**PARTY, "inn": "123456789012"})
    assert response.status_code == 302


@pytest.mark.django_db
def test_parties_are_found_by_inn(boss):
    Party.objects.create(name="Астык", inn="123456789012", is_supplier=True)
    Party.objects.create(name="Нан", inn="", is_customer=True)
    rows = boss.get(reverse("party_list"), {"q": "5678 9012"}).context["page"].object_list
    assert [party.name for party in rows] == ["Астык"]
    detail = boss.get(reverse("party_detail", args=[Party.objects.get(name="Астык").pk])).content.decode()
    assert "123456789012" in detail
