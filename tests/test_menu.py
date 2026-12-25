"""The workplace like 1C: blocks on the top bar, «Избранное» and the open windows on the left,
the star in a page's title, and «Войти как» for checking the roles on this computer."""

import json
import re

import pytest
from django.contrib.auth import SESSION_KEY
from django.contrib.auth.models import Group
from django.urls import reverse

from apps.core.models import User
from apps.ui.models import Workplace

pytestmark = pytest.mark.django_db

WHOLE = {"HTTP_SEC_FETCH_DEST": "document"}
IN_TAB = {"HTTP_SEC_FETCH_DEST": "iframe"}


def person(client, login, *roles):
    user = User.objects.create_user(login, first_name=login.capitalize(), password="Menu-pass-1")
    for code in roles:
        user.groups.add(Group.objects.get(name=code))
    client.force_login(user)
    return user


def workplace(client):
    response = client.get("/", **WHOLE)
    assert response.status_code == 200
    return response.content.decode()


def favorites(client):
    html = workplace(client)
    found = re.search(r'<script id="ws-favorites" type="application/json">(.*?)</script>', html, re.S)
    return json.loads(found.group(1))


def titles(client):
    return [item["title"] for item in favorites(client)]


def star(client, url, title=""):
    return client.post(reverse("favorite_toggle"), {"url": url, "title": title})


# ---- the top bar ----


def test_the_top_bar_has_the_blocks_of_the_role_and_their_panels(client):
    person(client, "kassir", "cashier")
    html = workplace(client)
    for block in ("dashboard", "finance", "sales", "stock"):
        assert f'data-block="{block}"' in html, block
    assert 'id="ws-panel-finance"' in html and reverse("deposit_create") in html
    assert reverse("purchase_list") not in html and reverse("bank_statements") not in html
    assert 'id="ws-fav-list"' in html and 'id="ws-strip"' in html


def test_operator_has_no_production_or_recipes_in_menu(client, settings):
    person(client, "oper", "operator")
    html = workplace(client)
    assert 'data-block="buying"' in html and 'data-block="finance"' in html
    assert 'data-block="sales"' not in html
    for name in ("production_list", "production_create"):
        assert f'href="{reverse(name)}"' not in html
        assert client.get(reverse(name)).status_code == (403 if "flour" in settings.ERP_SECTIONS else 404)
    assert 'data-block="production"' not in html and reverse("recipe_list") not in html
    enabled = {"flour", "recipes"}.issubset(settings.ERP_SECTIONS)
    assert client.get(reverse("recipe_list")).status_code == (403 if enabled else 404)


def test_cashier_sees_recipes_only_where_enabled(client, settings):
    person(client, "kassir", "cashier")
    html = workplace(client)
    if {"flour", "recipes"}.issubset(settings.ERP_SECTIONS):
        assert 'data-block="production"' in html and reverse("recipe_list") in html
    else:
        assert reverse("recipe_list") not in html


def test_a_page_says_which_block_it_belongs_to(client):
    person(client, "boss", "boss")
    assert 'data-block="buying"' in client.get(reverse("receipt_list"), **IN_TAB).content.decode()
    assert 'data-block="finance"' in client.get(reverse("cash_book"), **IN_TAB).content.decode()


# ---- «Избранное» ----


def test_a_new_person_starts_with_the_favorites_of_their_role(client):
    person(client, "kassir", "cashier")
    assert titles(client)[:3] == ["Поступления в кассу", "Расходы из кассы", "Кассовая книга"]
    assert "Взнос наличных в банк" in titles(client)
    assert not Workplace.objects.exists()


def test_the_bank_finds_its_money_lists_under_bank_words(client):
    person(client, "oper", "operator")
    kept = favorites(client)
    assert "Поступления на счета" in [item["title"] for item in kept]
    assert "Списания со счетов" in [item["title"] for item in kept]
    assert {"url": reverse("payment_create"), "title": "Оплата поставщику", "create": True} in kept


def test_a_favorite_the_person_may_not_open_is_not_shown(client):
    kassir = person(client, "kassir", "cashier")
    Workplace.objects.create(
        user=kassir,
        favorites=[
            {"url": reverse("bank_statements"), "title": "Выписки"},
            {"url": "/no/such/page/", "title": "Нет"},
            {"url": reverse("stock_list"), "title": "Склад"},
        ],
    )
    assert titles(client) == ["Остатки"]


def test_the_star_adds_a_page_and_takes_it_out(client):
    kassir = person(client, "kassir", "cashier")
    added = star(client, reverse("move_list"), "что угодно")
    assert added.status_code == 200 and added.json()["on"] is True
    assert added.json()["items"][-1] == {"url": reverse("move_list"), "title": "Движения", "create": False}
    assert Workplace.objects.get(user=kassir).favorites[-1] == {"url": reverse("move_list"), "title": "Движения"}
    removed = star(client, reverse("move_list"))
    assert removed.json()["on"] is False
    assert reverse("move_list") not in [item["url"] for item in favorites(client)]


def test_taking_out_every_favorite_leaves_the_list_empty(client):
    person(client, "kassir", "cashier")
    for item in favorites(client):
        star(client, item["url"])
    assert favorites(client) == []
    assert Workplace.objects.get().favorites == []


def test_any_page_may_be_a_favorite_under_its_own_title(client):
    person(client, "kassir", "cashier")
    response = star(client, reverse("cash_book") + "?account=7&next=/home/", "  Касса  Дан-Юг \n")
    assert response.json()["items"][-1] == {"url": reverse("cash_book") + "?account=7", "title": "Касса Дан-Юг", "create": False}


def test_the_star_refuses_what_cannot_be_a_favorite(client):
    person(client, "kassir", "cashier")
    for url in ("https://example.com/", "//example.com/home/", "/no/such/page/", reverse("bank_statements"), reverse("workspace"), reverse("dashboard")):
        response = star(client, url, "x")
        assert response.status_code == 400, url
        assert "error" in response.json()
    assert client.get(reverse("favorite_toggle")).status_code == 405
    assert not Workplace.objects.exists()


def test_the_order_of_favorites_is_kept(client):
    person(client, "oper", "operator")
    urls = [item["url"] for item in favorites(client)]
    response = client.post(reverse("favorite_order"), {"url": [urls[-1], urls[0], "/no/such/page/"]})
    assert [item["url"] for item in response.json()["items"]] == [urls[-1], urls[0], *urls[1:-1]]
    assert [item["url"] for item in favorites(client)][:2] == [urls[-1], urls[0]]


def test_favorites_are_each_persons_own(client):
    from django.test import Client

    person(client, "kassir", "cashier")
    star(client, reverse("move_list"))
    other = Client()
    person(other, "kassir2", "cashier")
    assert "Движения" not in titles(other) and "Движения" in titles(client)


# ---- the star in a page's title and in the panels ----


def test_the_star_in_a_page_title_shows_whether_the_page_is_a_favorite(client):
    person(client, "kassir", "cashier")
    on = client.get(reverse("cash_in"), **IN_TAB).content.decode()
    assert "data-favorite-star" in on and 'aria-pressed="true"' in on
    off = client.get(reverse("move_list"), **IN_TAB).content.decode()
    assert "data-favorite-star" in off and 'aria-pressed="false"' in off
    assert "data-page-nav" in off and "js/favorites.js" in off


def test_no_star_on_the_home_page_or_a_refused_page(client):
    person(client, "kassir", "cashier")
    assert "data-favorite-star" not in client.get(reverse("dashboard"), **IN_TAB).content.decode()
    refused = client.get(reverse("bank_statements"), **IN_TAB)
    assert refused.status_code == 403 and "data-favorite-star" not in refused.content.decode()


def test_the_panels_mark_the_favorites(client):
    person(client, "kassir", "cashier")
    html = workplace(client)
    assert re.search(r'class="fav-star fav-star-sm is-on" data-star data-url="' + reverse("cash_in") + '"', html)
    assert re.search(r'class="fav-star fav-star-sm" data-star data-url="' + reverse("move_list") + '"', html)


# ---- names that follow the cash desk or the bank ----


def test_the_money_lists_are_named_for_the_cash_desk_or_the_bank(client):
    from django.test import Client

    person(client, "oper", "operator")
    assert "Поступления на счета" in client.get(reverse("cash_in")).content.decode()
    assert "Списания со счетов" in client.get(reverse("cash_out")).content.decode()
    assert "Движение по счетам" in client.get(reverse("cash_book")).content.decode()
    kassir = Client()
    person(kassir, "kassir", "cashier")
    assert "Поступления в кассу" in kassir.get(reverse("cash_in")).content.decode()
    assert "Кассовая книга" in kassir.get(reverse("cash_book")).content.decode()


# ---- the home page of a cashier or an operator ----


def test_the_home_page_offers_what_the_person_may_create(client):
    person(client, "kassir", "cashier")
    html = client.get(reverse("dashboard"), **IN_TAB).content.decode()
    assert "Создать" in html and reverse("deposit_create") in html and reverse("sale_create") in html
    assert reverse("purchase_create") not in html and reverse("convert_create") not in html


# ---- «Войти как»: checking the roles on this computer ----


@pytest.fixture
def root(client):
    user = User.objects.create_superuser("root", password="Root-pass-1")
    client.force_login(user)
    return user


def signed_in(client):
    return User.objects.get(pk=client.session[SESSION_KEY])


def test_login_as_is_off_without_debug(client, root, settings):
    settings.DEBUG = False
    assert "Войти как" not in workplace(client)
    assert client.post(reverse("check_as"), {"role": "cashier"}).status_code == 404
    assert signed_in(client) == root
    assert not User.objects.filter(username="test-cashier").exists()


def test_a_superuser_sees_the_workplace_as_a_cashier_and_comes_back(client, root, settings):
    settings.DEBUG = True
    assert "Войти как" in workplace(client)
    response = client.post(reverse("check_as"), {"role": "cashier"})
    assert response.status_code == 302 and response.url == reverse("workspace")
    trial = signed_in(client)
    assert trial.username == "test-cashier" and not trial.is_superuser
    assert list(trial.groups.values_list("name", flat=True)) == ["cashier"]
    assert not trial.has_usable_password()
    html = workplace(client)
    assert "Проверка: программа глазами" in html and "Вернуться: root" in html
    assert 'data-block="finance"' in html and reverse("bank_statements") not in html
    assert client.get(reverse("bank_statements")).status_code == 403
    # Straight on to another role, then back.
    client.post(reverse("check_as"), {"role": "operator"})
    assert signed_in(client).username == "test-operator"
    back = client.post(reverse("check_back"))
    assert back.status_code == 302 and signed_in(client) == root
    assert "Проверка: программа глазами" not in workplace(client)


def test_login_as_a_real_person_with_a_role(client, root, settings):
    settings.DEBUG = True
    kassir = User.objects.create_user("kassir", first_name="Айгуль")
    kassir.groups.add(Group.objects.get(name="cashier"))
    assert "Айгуль — Кассир" in workplace(client)
    client.post(reverse("check_as"), {"person": kassir.pk})
    assert signed_in(client) == kassir


def test_only_a_superuser_starts_checking_and_never_as_a_superuser(client, root, settings):
    settings.DEBUG = True
    other_root = User.objects.create_superuser("root2", password="Root-pass-2")
    assert client.post(reverse("check_as"), {"person": other_root.pk}).status_code == 404
    assert client.post(reverse("check_as"), {"role": "nobody"}).status_code == 404
    from django.test import Client

    kassir = Client()
    person(kassir, "kassir", "cashier")
    assert "Войти как" not in workplace(kassir)
    assert kassir.post(reverse("check_as"), {"role": "boss"}).status_code == 404
    assert kassir.post(reverse("check_back")).status_code == 404
