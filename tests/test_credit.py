"""Кредит или займ, который берём мы: долг кредитору, погашение, проценты — расход, налоги по статьям."""

from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError

from apps.core.models import Organization, Party
from apps.core.posting import delete_document
from apps.core.services import record_opening
from apps.finance.cashflow import cash_flow
from apps.finance.models import CashOperation, ExpenseCategory, ExpenseGroup, MoneyAccount, OpenItem
from apps.finance.queries import money_balance
from apps.finance.services import loan_balance, record_money

pytestmark = pytest.mark.django_db

D = Decimal
DAY = date(2026, 10, 7)


@pytest.fixture
def bank(db):
    Organization.objects.create(legal_name="Дан-Юг")
    account = MoneyAccount.objects.create(name="Элдик, сом", kind=MoneyAccount.Kind.BANK)
    record_opening(effective_date=date(2026, 9, 30), money=[{"account": account, "amount": "1000"}])
    return account


@pytest.fixture
def fund(db):
    # A lender has no role of its own: it is a supplier (of money). Its credit is in the loans lane.
    return Party.objects.create(name="Фонд развития", is_supplier=True)


def money(code, amount, account, **extra):
    operation = CashOperation.objects.get(code=code)
    return record_money(
        operation=operation,
        account=account,
        amount=amount,
        effective_date=extra.pop("day", DAY),
        **extra,
    )


def test_a_credit_taken_is_money_in_and_a_debt_to_the_lender(bank, fund):
    money("loan-take", "40000000", bank, party=fund)
    money("loan-take", "10000000", bank, party=fund, day=date(2026, 11, 9))
    assert money_balance(bank) == D("50001000")
    assert loan_balance(fund) == D("-50000000")
    owed = OpenItem.objects.filter(party=fund, lane=OpenItem.Lane.LOAN, side=OpenItem.Side.WE_OWE)
    assert sum(item.amount for item in owed) == D("50000000")


def test_a_repayment_makes_the_debt_smaller_and_never_more_than_it(bank, fund):
    money("loan-take", "40000000", bank, party=fund)
    money("loan-repay", "15000000", bank, party=fund, day=date(2026, 12, 10))
    assert loan_balance(fund) == D("-25000000")
    assert money_balance(bank) == D("25001000")
    with pytest.raises(ValidationError, match="больше долга"):
        money("loan-repay", "25000001", bank, party=fund, day=date(2026, 12, 11))


def test_interest_is_an_expense_not_a_repayment(bank, fund):
    money("loan-take", "40000000", bank, party=fund)
    money(
        "expense",
        "372602.74",
        bank,
        expense_category=ExpenseCategory.objects.get(code="INTEREST"),
        counterparty="Фонд",
    )
    assert loan_balance(fund) == D("-40000000")
    assert money_balance(bank) == D("39628397.26")


def test_a_credit_needs_the_lender(bank):
    with pytest.raises(ValidationError, match="кто дал кредит"):
        money("loan-take", "1000", bank)


def test_a_credit_and_its_repayment_are_loans_in_the_money_report(bank, fund):
    money("loan-take", "40000000", bank, party=fund)
    money("loan-repay", "5000000", bank, party=fund)
    report = cash_flow([bank], DAY, DAY)
    assert [row["key"] for row in report["money_in"]] == ["loans"]
    assert [row["key"] for row in report["money_out"]] == ["loans"]
    assert report["total_in"] == D("40000000") and report["total_out"] == D("5000000")


def test_a_repayment_can_be_deleted_and_the_debt_comes_back(bank, fund):
    money("loan-take", "40000000", bank, party=fund)
    paid = money("loan-repay", "5000000", bank, party=fund)
    delete_document(paid.document)
    assert loan_balance(fund) == D("-40000000")


def test_taxes_are_one_group_with_an_article_per_tax():
    taxes = ExpenseGroup.objects.get(code="tax")
    codes = set(ExpenseCategory.objects.filter(group=taxes).values_list("code", flat=True))
    assert {
        "TAX_SOCIAL",
        "TAX_PENSION",
        "TAX_PERSONAL",
        "TAX_SALES",
        "TAX_VAT",
        "TAX_VAT_IMPORT",
    } <= codes
    assert {"TAX_PROFIT", "TAX_PROPERTY", "TAX_LAND", "TAX_CUSTOMS", "TAX"} <= codes
    assert ExpenseCategory.objects.get(code="TAX").name == "Прочие налоги и сборы"
    assert ExpenseCategory.objects.get(code="INTEREST").group.code == "taxes"
    for code in ("RESERVE_SERVICES", "POWER_REFUND", "RETURNS"):
        assert ExpenseCategory.objects.get(code=code).is_income
