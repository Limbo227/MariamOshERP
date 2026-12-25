"""The companies this one program serves, from config/companies.json.

One company = one database, one Windows service, one port on 127.0.0.1. The list holds no
passwords: each company's database and SECRET_KEY are in its own secrets file, outside Git
(<ERP_SECRETS_DIR>/<code>.env). ERP_COMPANY=<code> picks the company when Django starts.

Companies differ only by what this list says: name, colour, number prefix, port, default
station and the sections switched on. A section is a process some companies have and others
do not. Its pages and tables are code; the list only switches it on.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

COMPANIES_FILE = Path(__file__).resolve().parent / "companies.json"

# Every section the code knows. The core (stock, buying goods, sales, money, debts,
# directories) is not a section: every company has it.
SECTIONS = {
    "raw": "Сырьё и вагоны",
    "flour": "Мука",
    "recipes": "Рецепты готовой продукции",
    "warehouse_issues": "Расходные накладные и сверка предприятий",
    "mill_feed": "Подача зерна на мельницу",
}

# Without ERP_COMPANY the program runs from .env as before: every section, no number prefix.
LEGACY_NAME = "Mariam ERP"
LEGACY_COLOR = "#475569"

_FIELDS = {"code", "name", "subtitle", "prefix", "color", "port", "station", "sections", "service"}
_REQUIRED = {"code", "name", "prefix", "color", "port", "sections"}
_CODE = re.compile(r"^[a-z][a-z0-9]{1,15}$")
_PREFIX = re.compile(r"^[A-ZА-ЯЁ0-9]{1,6}$")
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
_SERVICE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


@dataclass(frozen=True)
class Company:
    code: str
    name: str
    subtitle: str
    prefix: str
    color: str
    port: int
    station: str
    sections: frozenset
    service: str

    def has(self, section):
        return section in self.sections


def _problem(text):
    return ImproperlyConfigured(f"{COMPANIES_FILE.name}: {text}")


def _company(row, index):
    where = f"предприятие №{index + 1}"
    if not isinstance(row, dict):
        raise _problem(f"{where} должно быть объектом.")
    unknown = set(row) - _FIELDS
    if unknown:
        raise _problem(f"{where}: неизвестные поля {', '.join(sorted(unknown))}.")
    missing = _REQUIRED - set(row)
    if missing:
        raise _problem(f"{where}: не заданы поля {', '.join(sorted(missing))}.")
    code = row["code"]
    if not isinstance(code, str) or not _CODE.match(code):
        raise _problem(f"{where}: код «{code}» — от 2 до 16 латинских строчных букв и цифр, с буквы.")
    where = f"предприятие «{code}»"
    name = row["name"]
    if not isinstance(name, str) or not name.strip():
        raise _problem(f"{where}: пустое название.")
    prefix = row["prefix"]
    if not isinstance(prefix, str) or not _PREFIX.match(prefix):
        raise _problem(f"{where}: префикс «{prefix}» — до 6 заглавных букв или цифр.")
    color = row["color"]
    if not isinstance(color, str) or not _COLOR.match(color):
        raise _problem(f"{where}: цвет «{color}» пишется как #1d4ed8.")
    port = row["port"]
    if not isinstance(port, int) or isinstance(port, bool) or not 1024 <= port <= 65535:
        raise _problem(f"{where}: порт «{port}» — число от 1024 до 65535.")
    sections = row["sections"]
    if not isinstance(sections, list) or len(set(sections)) != len(sections):
        raise _problem(f"{where}: разделы — список без повторов.")
    unknown = [section for section in sections if section not in SECTIONS]
    if unknown:
        known = ", ".join(SECTIONS)
        raise _problem(f"{where}: неизвестные разделы {', '.join(map(str, unknown))}. Есть: {known}.")
    service = row.get("service", f"MariamERP-{code}")
    if not isinstance(service, str) or not _SERVICE.match(service):
        raise _problem(f"{where}: имя службы «{service}» — латинские буквы, цифры, точка, дефис.")
    for field in ("subtitle", "station"):
        if not isinstance(row.get(field, ""), str):
            raise _problem(f"{where}: поле {field} — строка.")
    return Company(
        code=code,
        name=name.strip(),
        subtitle=row.get("subtitle", "").strip(),
        prefix=prefix,
        color=color.lower(),
        port=port,
        station=row.get("station", "").strip(),
        sections=frozenset(sections),
        service=service,
    )


def load_companies(path=COMPANIES_FILE):
    """All companies of the list, checked. A mistake in the file stops Django from starting."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise ImproperlyConfigured(f"Нет списка предприятий {path}.") from None
    except ValueError as exc:
        raise _problem(f"не читается как JSON: {exc}") from None
    rows = data.get("companies") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        raise _problem("нужен непустой список «companies».")
    companies = tuple(_company(row, index) for index, row in enumerate(rows))
    for field in ("code", "port", "prefix", "service"):
        values = [getattr(company, field) for company in companies]
        twice = sorted({str(value) for value in values if values.count(value) > 1})
        if twice:
            raise _problem(f"повторяется {field}: {', '.join(twice)}.")
    return companies


def find_company(code, companies=None):
    companies = load_companies() if companies is None else companies
    for company in companies:
        if company.code == code:
            return company
    known = ", ".join(company.code for company in companies)
    raise ImproperlyConfigured(
        f"Неизвестное предприятие ERP_COMPANY={code!r}. Есть: {known} (config/companies.json)."
    )


def company_settings(company):
    """Django settings that follow from the company. Shared by config/settings.py and the tests.

    Cookie names differ per company: a browser keeps cookies per host, not per port, so with
    one name a sign-in at 127.0.0.1:8002 would replace the session of 127.0.0.1:8000.
    """
    if company is None:
        return {
            "ERP_COMPANY": None,
            "ERP_SECTIONS": frozenset(SECTIONS),
            "ERP_NUMBER_PREFIX": "",
            "ERP_DEFAULT_STATION": "",
            "SESSION_COOKIE_NAME": "sessionid",
            "CSRF_COOKIE_NAME": "csrftoken",
        }
    return {
        "ERP_COMPANY": company,
        "ERP_SECTIONS": company.sections,
        "ERP_NUMBER_PREFIX": company.prefix,
        "ERP_DEFAULT_STATION": company.station,
        "SESSION_COOKIE_NAME": f"erp_{company.code}_session",
        "CSRF_COOKIE_NAME": f"erp_{company.code}_csrf",
    }


def secrets_directory(base_dir, environ):
    """Folder of the secrets files: ERP_SECRETS_DIR, otherwise MariamERP-secrets next to the code
    (C:\\MariamERP-secrets on the server, beside C:\\MariamERP and C:\\MariamERP-logs)."""
    configured = (environ.get("ERP_SECRETS_DIR") or "").strip()
    return Path(configured) if configured else Path(base_dir).resolve().parent / "MariamERP-secrets"
