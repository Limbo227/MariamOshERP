"""Never run one company's program on another company's database.

The database keeps the code of its company in the table company_stamp. The Windows service
(config/wsgi.py) and migrate (apps/core/management/commands/migrate.py) compare it with
ERP_COMPANY before they touch anything:

    ERP_COMPANY   database                       result
    not set       no code                        runs, as before multi-company
    not set       code X                         refused: start it with ERP_COMPANY=X
    A             code A                         runs
    A             code B                         refused
    A             empty (no tables)              migrate runs and writes A; the site waits for it
    A             older database without code    refused: manage.py bind_company A, once

Raw SQL on purpose: the table may not exist yet, and nothing here may depend on a model.
"""

from dataclasses import dataclass

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import connections

TABLE = "company_stamp"


@dataclass(frozen=True)
class DatabaseState:
    empty: bool  # nothing migrated yet
    has_table: bool  # company_stamp exists
    code: str  # "" when the database is not bound


def expected_code():
    company = settings.ERP_COMPANY
    return company.code if company is not None else ""


def read_state(using="default"):
    connection = connections[using]
    with connection.cursor() as cursor:
        tables = set(connection.introspection.table_names(cursor))
        if "django_migrations" not in tables:
            return DatabaseState(empty=True, has_table=False, code="")
        if TABLE not in tables:
            return DatabaseState(empty=False, has_table=False, code="")
        cursor.execute(f"SELECT code FROM {TABLE} ORDER BY id LIMIT 1")
        row = cursor.fetchone()
    return DatabaseState(empty=False, has_table=True, code=row[0] if row else "")


def _name(using):
    return connections[using].settings_dict["NAME"]


def problem(state, expected, using="default", *, migrating=False):
    """What is wrong with running `expected` (ERP_COMPANY, "" if none) on this database; "" if nothing."""
    database = _name(using)
    if not expected:
        if state.code:
            return (
                f"База {database} принадлежит предприятию {state.code}. "
                f"Запустите программу с ERP_COMPANY={state.code}."
            )
        return ""
    if state.code == expected:
        return ""
    if state.code:
        return (
            f"База {database} принадлежит предприятию {state.code}, а запущено предприятие {expected} "
            f"(ERP_COMPANY). Проверьте файл секретов {expected}.env: в нём чужая база."
        )
    if state.empty:
        if migrating:
            return ""
        return f"База {database} пустая. Сначала выполните migrate с ERP_COMPANY={expected}."
    return (
        f"База {database} ещё не привязана к предприятию. Если это база {expected}, "
        f"выполните один раз: manage.py bind_company {expected} (с ERP_COMPANY={expected})."
    )


def verify(using="default"):
    """Raise when this program may not run on this database. Called when the site starts."""
    message = problem(read_state(using), expected_code(), using)
    if message:
        raise ImproperlyConfigured(message)


def write_stamp(code, using="default"):
    with connections[using].cursor() as cursor:
        cursor.execute(f"INSERT INTO {TABLE} (code, bound_at, singleton) VALUES (%s, NOW(), TRUE)", [code])
