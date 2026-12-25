"""Per-product recipes, versioned material issues and access through the workplace."""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.core.models import Organization, User
from apps.core.posting import delete_document, unpost_document
from apps.core.services import record_opening, reverse_document
from apps.inventory.models import Product, ProductCategory, Warehouse
from apps.inventory.queries import stock_qty
from apps.production.models import ProductionReport, RecipeVersion
from apps.production.recipes import save_recipe
from apps.production.services import (
    record_daily_output,
    record_production,
    repost_production,
    update_daily_output,
)

pytestmark = [pytest.mark.django_db, pytest.mark.section("recipes")]
DAY = date(2026, 12, 10)


@pytest.fixture
def mill(client):
    Organization.objects.create(legal_name="Мельница")
    user = User.objects.create_user("master")
    user.groups.add(Group.objects.get_or_create(name="cashier")[0])
    client.force_login(user)
    raw = Warehouse.objects.create(name="Сырьё", code="raw")
    finished = Warehouse.objects.create(name="Продукция", code="fg", kind="FINISHED")
    flour = Product.objects.create(sku="BARS", name="1/C Барс 50 кг", unit="BAG", unit_weight_kg=50,
                                   category=ProductCategory.objects.get(code="FLOUR"))
    sack = Product.objects.create(sku="EMPTY", name="1/С Мешок Барс 50кг", unit="PCS",
                                  category=ProductCategory.objects.get(code="SACK"))
    thread = Product.objects.create(sku="THREAD", name="Нитка", unit="KG",
                                    category=ProductCategory.objects.create(code="THREAD", name="Нитки", kind="RAW"))
    wheat = Product.objects.create(sku="WHEAT", name="Пшеница", unit="KG",
                                   category=ProductCategory.objects.get(code="WHEAT"))
    record_opening(effective_date=DAY, stock=[
        {"product": product, "location": raw.locations.get(), "quantity": qty}
        for product, qty in [(sack, 100), (thread, 1), (wheat, 500)]
    ])
    return SimpleNamespace(client=client, user=user, flour=flour, sack=sack, thread=thread,
                           raw=raw, finished=finished, wheat=wheat)


def _rows(mill, count):
    return [{"product": mill.flour, "count": count}]


def _save(mill, amount="0.002", number=0):
    return save_recipe(product=mill.flour, lines=[(mill.sack, 1), (mill.thread, amount)],
                       author=mill.user, expected_version=number)


def _post():
    return {
        "version": "0", "lines-TOTAL_FORMS": "2", "lines-INITIAL_FORMS": "1",
        "lines-0-material": "1/С Мешок Барс 50кг · EMPTY", "lines-0-quantity": "1", "lines-0-unit": "PCS",
        "lines-1-material": "THREAD", "lines-1-quantity": "2", "lines-1-unit": "G",
    }


def test_suggestion_editor_and_cashier_production(mill):
    m = mill
    listing = m.client.get(reverse("recipe_list"))
    assert m.flour.name in listing.content.decode()
    url = reverse("recipe_edit", args=[m.flour.pk])
    form = m.client.get(url)
    assert m.sack.name in form.content.decode() and "Проверьте сорт" in form.content.decode()
    assert not any(row["sku"] == m.wheat.sku for row in form.context["items"].values())
    assert not RecipeVersion.objects.exists()
    assert m.client.post(url, _post()).status_code == 302
    version = RecipeVersion.objects.get()
    assert version.materials.get(product=m.thread).quantity == Decimal("0.002")
    assert m.client.post(url, _post()).status_code == 200
    assert RecipeVersion.objects.count() == 1
    page = m.client.get(reverse("recipe_detail", args=[m.flour.pk])).content.decode()
    assert m.thread.name in page and "Отключить" in page
    view = reverse("production_create")
    preview = m.client.get(view)
    assert len(preview.context["consumption"][m.flour.sku]["materials"]) == 2
    data = {"product": m.flour.name, "count": "10", "effective_date": DAY.isoformat()}
    stale = m.client.post(view, {**data, "recipe_versions": "{}"})
    assert "Изменился рецепт" in stale.context["error"] and not ProductionReport.objects.exists()
    assert stock_qty(m.sack)[0] == 100
    result = m.client.post(view, {**data, "recipe_versions": preview.context["recipe_versions"]})
    assert result.status_code == 302
    report = ProductionReport.objects.get()
    page = m.client.get(reverse("production_detail", args=[report.pk])).content.decode()
    assert "Списано по документу" in page and m.thread.name in page
    assert stock_qty(m.sack)[0] == 90
    assert stock_qty(m.thread)[0] == Decimal("0.98")
    assert stock_qty(m.wheat)[0] == 500


def test_operator_cannot_open_or_change_recipes(mill):
    m = mill
    _save(m)
    operator = User.objects.create_user("oper")
    operator.groups.add(Group.objects.get_or_create(name="operator")[0])
    m.client.force_login(operator)
    args = [m.flour.pk]
    assert m.client.get(reverse("recipe_list")).status_code == 403
    for name in ("recipe_detail", "recipe_edit"):
        assert m.client.get(reverse(name, args=args)).status_code == 403
    assert m.client.post(reverse("recipe_edit", args=args), {**_post(), "version": "1"}).status_code == 403
    assert m.client.post(reverse("recipe_disable", args=args), {"version": "1"}).status_code == 403
    assert RecipeVersion.objects.get().enabled


def test_version_history_adjustment_repost_and_return(mill):
    m = mill
    first = _save(m)
    report = record_daily_output(effective_date=DAY, rows=_rows(m, 10) + _rows(m, 5))
    assert report.inputs.count() == 2
    assert stock_qty(m.sack)[0] == 85
    second = _save(m, "0.005", 1)
    assert second.number == 2 and stock_qty(m.thread)[0] == Decimal("0.970")
    updated = update_daily_output(report, effective_date=DAY, rows=_rows(m, 25))
    assert updated.outputs.get().recipe == first
    assert stock_qty(m.thread)[0] == Decimal("0.950")
    unpost_document(updated.document)
    assert stock_qty(m.thread)[0] == 1
    repost_production(updated)
    assert stock_qty(m.thread)[0] == Decimal("0.950")
    new = record_daily_output(effective_date=DAY, rows=_rows(m, 10))
    assert new.outputs.get().recipe == second and stock_qty(m.thread)[0] == Decimal("0.900")
    delete_document(new.document)
    assert stock_qty(m.sack)[0] == 75
    reverse_document(updated.document, effective_date=DAY, note="Возврат")
    assert stock_qty(m.flour)[0] == 0
    assert stock_qty(m.sack)[0] == 100 and stock_qty(m.thread)[0] == 1


def test_stock_shortage_rolls_back_new_and_changed_output(mill):
    m = mill
    _save(m, "0.050")
    with pytest.raises(ValidationError, match="Нитка"):
        record_daily_output(effective_date=DAY, rows=_rows(m, 12) + _rows(m, 10))
    assert not ProductionReport.objects.exists() and stock_qty(m.sack)[0] == 100
    report = record_daily_output(effective_date=DAY, rows=_rows(m, 10))
    with pytest.raises(ValidationError, match="Нитка"):
        update_daily_output(report, effective_date=DAY, rows=_rows(m, 21))
    assert stock_qty(m.flour)[0] == 10 and stock_qty(m.sack)[0] == 90
    assert stock_qty(m.thread)[0] == Decimal("0.5")
    with pytest.raises(ValidationError, match="Не хватает"):
        record_daily_output(effective_date=date(2026, 12, 9), rows=_rows(m, 1))


@pytest.mark.parametrize("invalid", [
    {"lines-1-material": "EMPTY", "lines-1-unit": "PCS"},
    {"lines-1-material": "WHEAT"}, {"lines-1-material": "BARS"}, {"lines-0-quantity": "0.5"},
    {"lines-1-quantity": "0"}, {"lines-1-quantity": "0,5"}, {"lines-1-unit": "PCS"},
    {"lines-0-DELETE": "on", "lines-1-DELETE": "on"},
])
def test_form_errors_do_not_create_recipes(mill, invalid):
    response = mill.client.post(reverse("recipe_edit", args=[mill.flour.pk]), {**_post(), **invalid})
    assert response.status_code == 200 and not response.context["lines"].is_valid()
    assert not RecipeVersion.objects.exists()


def test_legacy_sack_is_consumed_once_and_original_output_stays_legacy(mill):
    m = mill
    m.flour.sack = m.sack
    m.flour.save()
    original = record_daily_output(effective_date=DAY, rows=_rows(m, 2))
    _save(m)
    updated = update_daily_output(original, effective_date=DAY, rows=_rows(m, 3))
    assert not updated.inputs.exists() and updated.outputs.get().recipe is None
    assert stock_qty(m.sack)[0] == 97 and stock_qty(m.thread)[0] == 1
    report = record_daily_output(effective_date=DAY, rows=_rows(m, 5))
    assert not report.outputs.get().packaging_location_id
    assert stock_qty(m.sack)[0] == 92
    assert m.client.post(reverse("recipe_disable", args=[m.flour.pk]), {"version": "1"}).status_code == 302
    record_daily_output(effective_date=DAY, rows=_rows(m, 2))
    assert stock_qty(m.sack)[0] == 92
    url = reverse("recipe_edit", args=[m.flour.pk])
    assert m.client.post(url, {**_post(), "version": "2", "lines-INITIAL_FORMS": "2"}).status_code == 302
    assert RecipeVersion.objects.count() == 3
    assert stock_qty(m.sack)[0] == 92


def test_historical_import_and_manual_consumption_are_preserved(mill):
    m = mill
    _save(m)
    data = dict(effective_date=DAY, outputs=[{"product": m.flour, "warehouse": m.finished, "quantity": 4}],
                inputs=[{"product": m.wheat, "warehouse": m.raw, "quantity": 25}])
    old = record_production(**data, use_recipes=False)
    update_daily_output(old, effective_date=DAY, rows=_rows(m, 6))
    assert stock_qty(m.sack)[0] == 100 and stock_qty(m.wheat)[0] == 475
    with pytest.raises(ValidationError, match="вручную"):
        record_production(**{**data, "inputs": [{"product": m.sack, "warehouse": m.raw, "quantity": 4}]})
    assert stock_qty(m.sack)[0] == 100


def test_legacy_weight_based_packing_uses_bag_count(mill):
    m = mill
    m.flour.unit = "KG"
    m.flour.package_kg = Decimal("50")
    m.flour.save()
    _save(m)
    record_daily_output(effective_date=DAY, rows=_rows(m, 4))
    assert stock_qty(m.flour) == (Decimal("200"), 4)
    assert stock_qty(m.sack)[0] == 96


def test_feature_switch_and_historical_recipe(mill, settings):
    m = mill
    _save(m)
    old = record_daily_output(effective_date=DAY, rows=_rows(m, 1))
    settings.ERP_SECTIONS = frozenset({"raw", "flour"})
    assert m.client.get(reverse("recipe_list")).status_code == 404
    record_daily_output(effective_date=DAY, rows=_rows(m, 10))
    update_daily_output(old, effective_date=DAY, rows=_rows(m, 5))
    assert stock_qty(m.sack)[0] == 95


def test_loose_output_and_litres_and_deleted_row(mill):
    m = mill
    oil = Product.objects.create(name="Масло", sku="OIL", category=m.thread.category, unit="L")
    record_opening(effective_date=DAY, stock=[{"product": oil, "location": m.raw.locations.get(), "quantity": 1}])
    loose = Product.objects.create(name="Россыпь", sku="LOOSE", category=m.flour.category, unit="KG")
    response = m.client.post(reverse("recipe_edit", args=[loose.pk]), {
        **_post(), "lines-INITIAL_FORMS": 0, "lines-0-DELETE": "on", "lines-1-material": oil.sku,
        "lines-1-unit": "ML", "lines-1-quantity": "20",
    })
    assert response.status_code == 302
    record_daily_output(effective_date=DAY, rows=[{"product": loose, "count": "2.5"}])
    assert stock_qty(oil)[0] == Decimal("0.95")
    assert stock_qty(m.sack)[0] == 100
    with pytest.raises(ValidationError):
        oil.unit = "KG"
        oil.save()


def test_missing_or_ambiguous_sack_does_not_guess(mill):
    m = mill
    Product.objects.create(name=m.sack.name, sku="EXTRA", category=m.sack.category, unit="PCS")
    page = m.client.get(reverse("recipe_edit", args=[m.flour.pk]))
    assert not page.context["hint"] and not page.context["lines"].initial
    assert not RecipeVersion.objects.exists()


def test_boss_can_edit_and_disable_and_inactive_material_stops_posting(mill):
    m = mill
    boss = User.objects.create_user("director")
    boss.groups.add(Group.objects.get_or_create(name="boss")[0])
    m.client.force_login(boss)
    assert m.client.post(reverse("recipe_edit", args=[m.flour.pk]), _post()).status_code == 302
    m.thread.active = False
    m.thread.save()
    with pytest.raises(ValidationError):
        record_daily_output(effective_date=DAY, rows=_rows(m, 1))
    assert stock_qty(m.sack)[0] == 100
    assert m.client.post(reverse("recipe_disable", args=[m.flour.pk]), {"version": "1"}).status_code == 302
    assert not RecipeVersion.objects.first().enabled
