"""Касса и банк: расход по статье, кассовая книга, подотчёт, оплата покупателя."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.urls import reverse

from apps.core.models import Organization, Party, User
from apps.core.services import record_opening
from apps.finance.models import (
    CashOperation,
    ExpenseCategory,
    MoneyAccount,
    MoneyDocument,
    PaymentMethod,
)
from apps.finance.queries import money_balance, party_amount
from apps.ui.access import ensure_boss_group

pytestmark = pytest.mark.django_db

DAY = date(2026, 11, 28)
OWN = "1031520000048321"


@pytest.fixture
def desk(db, client):
    Organization.objects.create(legal_name="Мариам-Ош")
    cash = MoneyAccount.objects.create(name="Касса", kind=MoneyAccount.Kind.CASH)
    bank = MoneyAccount.objects.create(name="Мбанк KGS", kind=MoneyAccount.Kind.BANK)
    record_opening(effective_date=date(2026, 11, 1), money=[{"account": cash, "amount": "100000"}])
    customer = Party.objects.create(name="ОсОО «Нан-Ордо»", is_customer=True)
    supplier = Party.objects.create(name="ТОО Агрохолдинг", is_supplier=True)
    worker = Party.objects.create(name="Токтогулов Э.", is_employee=True)
    user = User.objects.create_user("admin2", password="Admin-pass-1")
    user.groups.add(ensure_boss_group())
    client.force_login(user)
    return SimpleNamespace(
        client=client,
        cash=cash,
        bank=bank,
        customer=customer,
        supplier=supplier,
        worker=worker,
        electricity=ExpenseCategory.objects.get(code="ELECTRICITY"),
        fuel=ExpenseCategory.objects.get(code="FUEL"),
    )


def test_expense_by_article_leaves_the_cash_desk_and_shows_in_the_cash_book(desk):
    response = desk.client.post(
        reverse("expense_create"),
        {
            "article": desk.fuel.pk,
            "account": desk.cash.pk,
            "amount": "12500",
            "effective_date": "2026-11-28",
            "counterparty": "АЗС «Ак-Жол»",
            "note": "Дизель для погрузчика, 120 л",
        },
    )
    assert response.status_code == 302
    assert response["Location"] == f"{reverse('cash_book')}?account={desk.cash.pk}"
    money = MoneyDocument.objects.get(operation__code="expense")
    assert money.expense_category == desk.fuel
    assert money.counterparty == "АЗС «Ак-Жол»"
    assert money_balance(desk.cash) == Decimal("87500.00")

    page = desk.client.get(reverse("cash_book"), {"account": desk.cash.pk, "date_from": "2026-11-28", "date_to": "2026-11-28"})
    assert page.status_code == 200
    body = page.content.decode()
    assert "ГСМ" in body and "АЗС «Ак-Жол»" in body
    assert page.context["opening"] == Decimal("100000.00")
    assert page.context["spent"] == Decimal("12500.00")
    assert page.context["closing"] == Decimal("87500.00")
    assert page.context["rows"][0]["balance"] == Decimal("87500.00")


def test_customer_pays_by_qr_to_the_bank_and_cash_is_refused_there(desk):
    url = reverse("customer_receipt_create")
    refused = desk.client.post(
        url,
        {"party": desk.customer.pk, "account": desk.bank.pk, "payment_method": "CASH", "amount": "5000", "effective_date": "2026-11-28"},
    )
    assert refused.status_code == 200
    assert "Наличные принимаются в кассу" in refused.content.decode()
    done = desk.client.post(
        url,
        {"party": desk.customer.pk, "account": desk.bank.pk, "payment_method": "QR", "amount": "5000", "effective_date": "2026-11-28"},
    )
    assert done.status_code == 302
    money = MoneyDocument.objects.get(operation__effect=CashOperation.Effect.RECEIVE_FROM_PARTY)
    assert money.payment_method == PaymentMethod.QR
    assert money_balance(desk.bank) == Decimal("5000.00")
    # Paid before buying: an advance from the customer.
    assert party_amount(desk.customer, "receivable", "we_owe", "KGS") == Decimal("5000.00")


def test_accountable_money_is_issued_reported_and_returned(desk):
    client = desk.client
    assert client.post(
        reverse("accountable_issue"),
        {"party": desk.worker.pk, "account": desk.cash.pk, "amount": "40000", "effective_date": "2026-11-28", "note": "Таможня"},
    ).status_code == 302
    assert money_balance(desk.cash) == Decimal("60000.00")
    listing = client.get(reverse("accountable_list"))
    advance = listing.context["rows"][0]["item"]
    assert listing.context["rows"][0]["left"] == Decimal("40000.00")

    assert client.post(
        reverse("accountable_report"),
        {"advance": advance.pk, "article": desk.fuel.pk, "amount": "30000", "effective_date": "2026-11-29"},
    ).status_code == 302
    # The report does not touch the cash desk: the money left when it was issued.
    assert money_balance(desk.cash) == Decimal("60000.00")
    assert client.get(reverse("accountable_list")).context["rows"][0]["left"] == Decimal("10000.00")

    assert client.post(
        reverse("accountable_return"),
        {"party": desk.worker.pk, "account": desk.cash.pk, "amount": "10000", "effective_date": "2026-11-29"},
    ).status_code == 302
    assert money_balance(desk.cash) == Decimal("70000.00")
    assert client.get(reverse("accountable_list")).context["rows"] == []


def test_finance_pages_open(desk):
    for name in ("cash_book", "accountable_list", "accountable_issue", "accountable_report", "accountable_return", "customer_debts", "expense_create", "customer_receipt_create"):
        assert desk.client.get(reverse(name)).status_code == 200, name
