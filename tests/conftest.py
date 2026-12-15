"""The whole suite runs as one company of config/companies.json: mo unless --erp-company says otherwise.

scripts\\check.ps1 runs it twice: as mo and as oil, a company without the «Мука» section.
The company's settings come from the same function config/settings.py uses; the database
stays the test database of .env. A test of a section's pages carries @pytest.mark.section(...)
and is skipped where that section is off.
"""

import pytest
from django.test.utils import override_settings

from config.companies import company_settings, find_company


def pytest_addoption(parser):
    parser.addoption(
        "--erp-company",
        default="mo",
        help="Код предприятия из config/companies.json, для которого идут тесты (по умолчанию mo).",
    )


def _company(config):
    return find_company(config.getoption("--erp-company"))


def pytest_report_header(config):
    company = _company(config)
    return f"Предприятие: {company.code} ({company.name}), разделы: {', '.join(sorted(company.sections)) or 'нет'}"


def pytest_runtest_setup(item):
    company = _company(item.config)
    for marker in item.iter_markers("section"):
        for section in marker.args:
            if not company.has(section):
                pytest.skip(f"раздел «{section}» выключен у {company.code}")


@pytest.fixture(scope="session", autouse=True)
def erp_company(request):
    company = _company(request.config)
    with override_settings(**company_settings(company)):
        yield company
