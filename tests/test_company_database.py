"""A company's program never runs on another company's database (apps/core/company_guard.py)."""

import runpy

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection

from apps.core.company_guard import DatabaseState, problem, read_state, verify
from apps.core.models import Organization
from tests.company_helpers import ROOT, use_company

# ---- the database of another company ----


def _set_stamp(code):
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM company_stamp")
        if code:
            cursor.execute("INSERT INTO company_stamp (code, bound_at, singleton) VALUES (%s, NOW(), TRUE)", [code])


@pytest.mark.parametrize(
    ("expected", "state", "migrating", "text"),
    [
        ("", DatabaseState(False, True, ""), False, ""),
        ("", DatabaseState(False, False, ""), False, ""),
        ("", DatabaseState(False, True, "dy"), False, "принадлежит предприятию dy. Запустите программу с ERP_COMPANY=dy"),
        ("mo", DatabaseState(False, True, "mo"), False, ""),
        ("mo", DatabaseState(False, True, "dy"), False, "принадлежит предприятию dy, а запущено предприятие mo"),
        ("mo", DatabaseState(False, True, "dy"), True, "принадлежит предприятию dy, а запущено предприятие mo"),
        ("mo", DatabaseState(True, False, ""), True, ""),
        ("mo", DatabaseState(True, False, ""), False, "пустая"),
        ("mo", DatabaseState(False, False, ""), True, "bind_company mo"),
        ("mo", DatabaseState(False, True, ""), False, "bind_company mo"),
    ],
)
def test_the_guard_compares_erp_company_with_the_database(expected, state, migrating, text):
    message = problem(state, expected, migrating=migrating)
    assert (text in message) if text else message == ""
    assert bool(message) == bool(text)


@pytest.mark.django_db
def test_the_service_does_not_start_on_another_company_database(settings, monkeypatch):
    from django.db import connections

    use_company(settings, "mo")
    _set_stamp("dy")
    assert read_state().code == "dy"
    monkeypatch.setattr(connections, "close_all", lambda: None)
    with pytest.raises(ImproperlyConfigured, match="принадлежит предприятию dy"):
        runpy.run_path(str(ROOT / "config" / "wsgi.py"))
    _set_stamp("mo")
    verify()


@pytest.mark.django_db
def test_migrate_refuses_another_company_database(settings):
    use_company(settings, "oil")
    _set_stamp("mo")
    with pytest.raises(CommandError, match="принадлежит предприятию mo, а запущено предприятие oil"):
        call_command("migrate", verbosity=0)
    use_company(settings, None)
    with pytest.raises(CommandError, match="Запустите программу с ERP_COMPANY=mo"):
        call_command("migrate", verbosity=0)


@pytest.mark.django_db
def test_an_older_database_is_bound_once_by_hand(settings):
    use_company(settings, "mo")
    _set_stamp("")
    Organization.objects.create(legal_name="ОсОО «Мариам-Ош»")
    with pytest.raises(CommandError, match="bind_company mo"):
        call_command("migrate", verbosity=0)
    with pytest.raises(CommandError, match="запущено предприятие mo"):
        call_command("bind_company", "dy", "--yes", verbosity=0)
    call_command("bind_company", "mo", "--yes", verbosity=0)
    assert read_state().code == "mo"
    use_company(settings, "dy")
    with pytest.raises(CommandError, match="уже привязана к предприятию mo"):
        call_command("bind_company", "dy", "--yes", verbosity=0)
