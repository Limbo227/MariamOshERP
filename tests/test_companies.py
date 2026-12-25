"""One program, several companies: the list, settings, cookies, sections, guard, numbers, ИНН."""

import json
import runpy

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.urls import reverse

from apps.core.models import User
from apps.ui.access import ensure_boss_group
from config.companies import SECTIONS, company_settings, find_company, load_companies
from tests.company_helpers import ROOT, use_company


@pytest.fixture
def boss(client):
    user = User.objects.create_user("boss", password="Boss-pass-1")
    user.groups.add(ensure_boss_group())
    client.force_login(user)
    return client


# ---- the list ----


def test_the_list_holds_the_four_companies():
    companies = {company.code: company for company in load_companies()}
    assert list(companies) == ["mo", "dy", "oil", "feed"]
    assert [company.port for company in companies.values()] == [8000, 8001, 8002, 8003]
    assert companies["mo"].prefix == "МО" and companies["mo"].station == "Ош"
    assert companies["dy"].station == companies["feed"].station == "Манас"
    assert companies["oil"].station == ""
    assert companies["mo"].sections == companies["dy"].sections == {
        "raw", "flour", "recipes", "warehouse_issues", "mill_feed"
    }
    assert companies["oil"].sections == companies["feed"].sections == {"raw", "warehouse_issues"}
    assert companies["mo"].service == "MariamERP" and companies["oil"].service == "MariamERP-oil"
    assert len({company.color for company in companies.values()}) == 4


def _write_list(tmp_path, rows):
    path = tmp_path / "companies.json"
    path.write_text(json.dumps({"companies": rows}, ensure_ascii=False), encoding="utf-8")
    return path


ROW = {"code": "aa", "name": "А", "prefix": "А", "color": "#123456", "port": 9000, "sections": []}


@pytest.mark.parametrize(
    ("rows", "text"),
    [
        ([ROW, {**ROW, "code": "bb", "prefix": "Б"}], "повторяется port"),
        ([{**ROW, "sections": ["oil"]}], "неизвестные разделы oil"),
        ([{**ROW, "prefix": "мо"}], "префикс"),
        ([{**ROW, "colour": "#123456"}], "неизвестные поля colour"),
        ([{**ROW, "code": "A-1"}], "код"),
        ([], "непустой список"),
    ],
)
def test_a_mistake_in_the_list_stops_the_program(tmp_path, rows, text):
    with pytest.raises(ImproperlyConfigured, match=text):
        load_companies(_write_list(tmp_path, rows))


def test_an_unknown_company_is_named_in_the_error():
    with pytest.raises(ImproperlyConfigured, match=r"Неизвестное предприятие ERP_COMPANY='mpz'. Есть: mo, dy, oil, feed"):
        find_company("mpz")


# ---- settings: ERP_COMPANY and the secrets file ----


def _run_settings(monkeypatch, tmp_path, company=None, secrets=None, **env):
    """config/settings.py as the service would read it, with this computer's .env kept out."""
    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: False)
    for name in ("ERP_COMPANY", "ERP_TRIAL_DATABASE", "DJANGO_SECRET_KEY", "POSTGRES_DB"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ERP_SECRETS_DIR", str(tmp_path))
    if company:
        monkeypatch.setenv("ERP_COMPANY", company)
    if secrets is not None:
        (tmp_path / f"{company}.env").write_text(secrets, encoding="utf-8")
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return runpy.run_path(str(ROOT / "config" / "settings.py"))


SECRETS = "DJANGO_SECRET_KEY=oil-key\nPOSTGRES_DB=erp_oil\nPOSTGRES_USER=erp_oil\nPOSTGRES_PASSWORD=pw\nPOSTGRES_PORT=5432\n"


def test_erp_company_reads_only_its_own_secrets_file(monkeypatch, tmp_path):
    # Even with another database in the environment (as in .env), the secrets file decides.
    values = _run_settings(monkeypatch, tmp_path, "oil", SECRETS, POSTGRES_DB="ebb_erp", DJANGO_SECRET_KEY="mo-key")
    assert values["SECRET_KEY"] == "oil-key"
    assert values["DATABASES"]["default"]["NAME"] == "erp_oil"
    assert values["DATABASES"]["default"]["TEST"]["NAME"] == "test_erp_oil"
    assert values["ERP_COMPANY"].code == "oil"
    assert values["ERP_SECTIONS"] == {"raw", "warehouse_issues"}
    assert values["ERP_NUMBER_PREFIX"] == "МПЗ"


def test_an_unknown_company_stops_the_start(monkeypatch, tmp_path):
    with pytest.raises(ImproperlyConfigured, match="Неизвестное предприятие ERP_COMPANY='x1'"):
        _run_settings(monkeypatch, tmp_path, "x1")


def test_a_missing_secrets_file_or_line_stops_the_start(monkeypatch, tmp_path):
    with pytest.raises(ImproperlyConfigured, match="Нет файла секретов"):
        _run_settings(monkeypatch, tmp_path, "dy")
    with pytest.raises(ImproperlyConfigured, match="не задано: POSTGRES_PASSWORD"):
        _run_settings(monkeypatch, tmp_path, "dy", "DJANGO_SECRET_KEY=k\nPOSTGRES_DB=d\nPOSTGRES_USER=u\n")


def test_without_erp_company_it_runs_as_before(monkeypatch, tmp_path):
    values = _run_settings(monkeypatch, tmp_path, DJANGO_SECRET_KEY="test-only", POSTGRES_DB="ebb_erp")
    assert values["ERP_COMPANY"] is None
    assert values["ERP_SECTIONS"] == set(SECTIONS)
    assert values["ERP_NUMBER_PREFIX"] == ""
    assert values["SESSION_COOKIE_NAME"] == "sessionid" and values["CSRF_COOKIE_NAME"] == "csrftoken"
    assert values["DATABASES"]["default"]["NAME"] == "ebb_erp"


def test_a_trial_database_must_be_a_copy_of_the_company_database(monkeypatch, tmp_path):
    values = _run_settings(monkeypatch, tmp_path, "oil", SECRETS, ERP_TRIAL_DATABASE="erp_oil_trial_20261212")
    assert values["DATABASES"]["default"]["NAME"] == "erp_oil_trial_20261212"
    with pytest.raises(ImproperlyConfigured, match="ERP_TRIAL_DATABASE"):
        _run_settings(monkeypatch, tmp_path, "oil", SECRETS, ERP_TRIAL_DATABASE="erp_mo")


# ---- cookies ----


def test_every_company_has_its_own_cookies():
    names = [company_settings(company) for company in load_companies()]
    sessions = {row["SESSION_COOKIE_NAME"] for row in names}
    csrf = {row["CSRF_COOKIE_NAME"] for row in names}
    assert len(sessions) == len(csrf) == 4
    assert "erp_mo_session" in sessions and "erp_oil_csrf" in csrf
    assert not sessions & {"sessionid"} and not csrf & {"csrftoken"}


@pytest.mark.django_db
def test_signing_in_sets_the_cookies_of_this_company_only(client, erp_company):
    User.objects.create_user("boss", password="Boss-pass-1").groups.add(ensure_boss_group())
    page = client.get(reverse("login"))
    assert f"erp_{erp_company.code}_csrf" in page.cookies
    response = client.post(reverse("login"), {"username": "boss", "password": "Boss-pass-1"})
    assert response.status_code == 302
    assert f"erp_{erp_company.code}_session" in response.cookies
    assert "sessionid" not in response.cookies and "messages" not in response.cookies


def test_no_script_reads_the_csrf_cookie_by_name():
    scripts = [path for path in (ROOT / "static" / "js").glob("*.js")]
    assert scripts
    for path in scripts:
        text = path.read_text(encoding="utf-8")
        assert "csrftoken" not in text and "document.cookie" not in text, path.name


# ---- sections ----


def test_every_page_names_its_section():
    from apps.ui.urls import urlpatterns

    known = {"core", *SECTIONS}
    for pattern in urlpatterns:
        assert getattr(pattern.callback, "erp_section", None) in known, pattern.name


def test_the_section_pages_are_marked_as_agreed():
    from apps.ui.sections import page_sections

    sections = page_sections()
    for name in ("shipment_list", "contract_list", "specification_list", "wheat_summary", "lab_wagons", "station_list", "shipment_expense_create", "report_shipments"):
        assert sections[name] == "raw", name
    for name in ("production_list", "production_create", "lab_flour"):
        assert sections[name] == "flour", name
    for name in ("purchase_list", "purchase_detail", "receipt_list", "sale_list", "stock_list", "finance_home", "party_list", "report_procurement"):
        assert sections[name] == "core", name


@pytest.mark.django_db
def test_a_section_that_is_off_is_not_in_the_menu_and_answers_404(boss, settings):
    use_company(settings, "oil", boss)
    for name in ("production_list", "production_create", "lab_flour", "recipe_list"):
        assert boss.get(reverse(name)).status_code == 404, name
    menu = boss.get("/").content.decode()  # the workplace draws every section's lists and «Создать»
    assert "Производство" not in menu and "Выпуск продукции" not in menu and "Выпуск за день" not in menu
    assert "Контроль муки" not in menu and reverse("production_list") not in menu and reverse("lab_flour") not in menu
    # «Лаборатория» keeps one page, so it opens «Анализы вагонов» directly.
    assert "Лаборатория" in menu and reverse("lab_wagons") in menu
    assert "Поставки и вагоны" in menu and "Закупка сырья" in menu
    home = boss.get(reverse("dashboard")).content.decode()
    assert "Выпуск муки сегодня" not in home and reverse("production_list") not in home
    lab = boss.get(reverse("lab_wagons")).content.decode()
    assert reverse("lab_flour") not in lab


@pytest.mark.django_db
def test_a_company_with_flour_has_its_pages(boss, settings):
    use_company(settings, "dy", boss)
    assert boss.get(reverse("production_list")).status_code == 200
    assert boss.get(reverse("recipe_list")).status_code == 200
    assert "Выпуск продукции" in boss.get("/").content.decode()
    assert "Выпуск муки сегодня" in boss.get(reverse("dashboard")).content.decode()


@pytest.mark.django_db
def test_without_raw_materials_the_wagons_are_gone(boss, settings):
    settings.ERP_SECTIONS = frozenset({"flour"})
    assert boss.get(reverse("shipment_list")).status_code == 404
    assert boss.get(reverse("station_list")).status_code == 404
    menu = boss.get("/").content.decode()
    assert "Закупка сырья" not in menu and "Анализы вагонов" not in menu and "Производство" in menu
    assert reverse("lab_flour") in menu
    assert "Закупка товаров" in menu and "Расход по поставке" not in menu
    assert "Входящие поставки" not in boss.get(reverse("dashboard")).content.decode()
    expense = boss.get(reverse("expense_create")).content.decode()
    assert "Поставка сырья" not in expense


# ---- the company on the screen and the switcher ----


@pytest.mark.django_db
def test_the_company_is_named_on_the_sign_in_page_and_in_the_title(client, erp_company):
    html = client.get(reverse("login")).content.decode()
    assert f'<meta name="erp-company" content="{erp_company.code}">' in html
    assert erp_company.name in html and erp_company.color in html
    assert f"<title>Вход — {erp_company.name} ERP</title>" in html


def test_no_company_name_is_written_in_a_template():
    for path in (ROOT / "templates").rglob("*.html"):
        text = path.read_text(encoding="utf-8")
        for name in ("Мариам", "MARIAM", "Учёт мельницы", "Дан-Юг"):
            assert name not in text, f"{path.name}: {name}"


@pytest.mark.django_db
def test_the_switcher_lists_all_four_companies_on_their_ports(boss, settings):
    use_company(settings, "mo", boss)
    response = boss.get("/", HTTP_HOST="127.0.0.1:8000")
    companies = response.context["company_switcher"]
    assert [row["code"] for row in companies] == ["mo", "dy", "oil", "feed"]
    assert [row["url"] for row in companies] == [f"http://127.0.0.1:{port}/" for port in (8000, 8001, 8002, 8003)]
    assert [row["current"] for row in companies] == [True, False, False, False]
    html = response.content.decode()
    assert html.count("data-company-link=") == 4 and "Комбикорм" in html


@pytest.mark.django_db
def test_the_switcher_needs_a_company_and_access(client, settings):
    from apps.ui.companies import switcher

    clerk = User.objects.create_user("clerk", password="Clerk-pass-1")
    request = type("R", (), {"user": clerk, "scheme": "http", "get_host": lambda self: "127.0.0.1:8000"})()
    assert switcher(request) == []
    use_company(settings, None)
    clerk.groups.add(ensure_boss_group())
    request.user = User.objects.get(pk=clerk.pk)
    assert switcher(request) == []
