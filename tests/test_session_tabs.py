"""Workplace tabs: the working window at «/», pages drawn without their menu inside a tab."""

import pytest
from django.urls import reverse

from apps.core.models import User
from apps.ui.access import ensure_boss_group

pytestmark = pytest.mark.django_db

IN_TAB = {"HTTP_SEC_FETCH_DEST": "iframe"}
ON_ITS_OWN = {"HTTP_SEC_FETCH_DEST": "document"}


@pytest.fixture
def boss(client):
    user = User.objects.create_user("boss", password="Boss-pass-1")
    user.groups.add(ensure_boss_group())
    client.force_login(user)
    return client


def test_the_workplace_opens_at_the_root_with_home_pinned(boss):
    response = boss.get("/", **ON_ITS_OWN)
    html = response.content.decode()
    assert response.status_code == 200
    assert 'id="ws"' in html and 'data-home="/home/"' in html
    assert 'data-limit="15"' in html and 'data-live="8"' in html
    assert "js/workspace.js" in html
    assert reverse("dashboard") == "/home/"
    assert boss.get(reverse("dashboard")).status_code == 200


def test_the_workplace_inside_a_tab_shows_home_instead(boss):
    response = boss.get("/", **IN_TAB)
    assert response.status_code == 302 and response.url == reverse("dashboard")


def test_a_page_in_a_tab_has_no_sidebar_and_no_top_bar(boss):
    response = boss.get(reverse("shipment_list"), **IN_TAB)
    html = response.content.decode()
    assert response.status_code == 200
    assert '<html lang="ru" class="embedded">' in html
    assert "<aside" not in html and 'aria-label="Разделы"' not in html
    assert "data-tab-title" in html and 'data-section="wheat"' in html
    assert "js/embedded.js" in html


def test_a_page_opened_on_its_own_keeps_its_menu(boss):
    response = boss.get(reverse("shipment_list"), **ON_ITS_OWN)
    html = response.content.decode()
    assert response.status_code == 200
    assert 'class="embedded"' not in html
    assert "<aside" in html and 'aria-label="Разделы"' in html
    assert boss.get(reverse("shipment_list")).content.decode().count("<aside") == 1


def test_styles_and_scripts_are_fetched_anew_after_a_change(boss):
    import os
    import re

    from django.conf import settings

    html = boss.get("/", **ON_ITS_OWN).content.decode()
    mtime = int(os.path.getmtime(settings.BASE_DIR / "static" / "css" / "app.css"))
    assert f"/static/css/app.css?v={mtime}" in html
    assert re.search(r"/static/js/workspace\.js\?v=\d+", html)


def test_only_this_site_may_frame_the_pages(boss):
    response = boss.get(reverse("stock_list"), **IN_TAB)
    assert response["X-Frame-Options"] == "SAMEORIGIN"
    assert "Sec-Fetch-Dest" in response["Vary"]


def test_every_menu_page_opens_in_a_tab(boss):
    from apps.ui.navigation import BLOCKS
    from apps.ui.sections import page_enabled

    for block in BLOCKS:
        for name, _label in [link for group in block["groups"] for link in group["items"] + group.get("create", [])]:
            if not page_enabled(name):
                continue
            response = boss.get(reverse(name), **IN_TAB)
            assert response.status_code == 200, name
            assert "<aside" not in response.content.decode(), name


def test_signing_in_opens_the_workplace(client):
    user = User.objects.create_user("boss", password="Boss-pass-1")
    user.groups.add(ensure_boss_group())
    response = client.post(reverse("login"), {"username": "boss", "password": "Boss-pass-1"})
    assert response.status_code == 302 and response.url == reverse("workspace")


def test_a_lapsed_session_in_a_tab_signs_in_the_whole_window(client):
    response = client.get(reverse("shipment_list"), **IN_TAB)
    assert response.status_code == 302 and response.url.startswith(reverse("login"))
    page = client.get(response.url, **IN_TAB).content.decode()
    assert "window.top.location.replace" in page and "next=/" in page


def test_the_workplace_needs_the_boss_group(client):
    clerk = User.objects.create_user("clerk", password="Clerk-pass-1")
    client.force_login(clerk)
    assert client.get("/").status_code == 403
