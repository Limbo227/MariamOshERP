"""Виды операций: добавить, изменить, отключить, удалить; новый вид выбирается в форме документа."""

from datetime import date
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.core.models import Organization, Party, User
from apps.finance.models import CashOperation, MoneyAccount, MoneyDocument
from apps.finance.queries import money_balance
from apps.ui.access import ensure_boss_group

pytestmark = pytest.mark.django_db


@pytest.fixture
def boss(db, client):
    Organization.objects.create(legal_name="Мариам-Ош")
    user = User.objects.create_user("boss", password="Boss-pass-1")
    user.groups.add(ensure_boss_group())
    client.force_login(user)
    return client


def _new(client, **values):
    data = {"name": "Взнос учредителя", "effect": "RECEIVE_FROM_PARTY", "active": "on"}
    data.update(values)
    return client.post(reverse("operation_create"), data)


def test_a_new_operation_is_added_and_chosen_in_its_form(boss):
    assert _new(boss).status_code == 302
    operation = CashOperation.objects.get(name="Взнос учредителя")
    assert operation.effect == CashOperation.Effect.RECEIVE_FROM_PARTY and operation.code.startswith("op-")

    bank = MoneyAccount.objects.create(name="Мбанк KGS", kind=MoneyAccount.Kind.BANK)
    founder = Party.objects.create(name="Эргешев Д.", is_customer=True)
    form = boss.get(reverse("customer_receipt_create"))
    assert "Вид операции" in form.content.decode() and "Взнос учредителя" in form.content.decode()
    response = boss.post(
        reverse("customer_receipt_create"),
        {
            "operation": operation.pk,
            "party": founder.pk,
            "account": bank.pk,
            "payment_method": "TRANSFER",
            "amount": "1000000",
            "effective_date": "02/12/2026",
        },
    )
    assert response.status_code == 302
    assert MoneyDocument.objects.get().operation == operation
    assert money_balance(bank) == Decimal("1000000.00")


def test_an_operation_is_renamed_switched_off_and_deleted(boss):
    _new(boss, name="Аренда склада", effect="PAY_EXPENSE")
    operation = CashOperation.objects.get(name="Аренда склада")
    response = boss.post(
        reverse("operation_edit", args=[operation.pk]),
        {"name": "Аренда склада №2", "effect": "PAY_EXPENSE", "code": operation.code, "active": "on"},
    )
    assert response.status_code == 302
    operation.refresh_from_db()
    assert operation.name == "Аренда склада №2"
    boss.post(reverse("operation_toggle", args=[operation.pk]))
    operation.refresh_from_db()
    assert not operation.active
    boss.post(reverse("operation_delete", args=[operation.pk]))
    assert not CashOperation.objects.filter(pk=operation.pk).exists()


def test_a_transfer_needs_both_ends(boss):
    page = _new(boss, name="Инкассация", effect="TRANSFER")
    assert page.status_code == 200 and "откуда и куда" in page.content.decode()
    assert _new(boss, name="Инкассация", effect="TRANSFER", source_kind="CASH", destination_kind="BANK").status_code == 302


def test_a_system_operation_is_only_renamed(boss):
    receive = CashOperation.objects.get(code="receive-customer")
    response = boss.post(
        reverse("operation_edit", args=[receive.pk]),
        {"name": "Оплата от покупателя", "effect": "PAY_PARTY", "code": "other", "active": ""},
    )
    assert response.status_code == 302
    receive.refresh_from_db()
    assert receive.name == "Оплата от покупателя"
    assert (receive.code, receive.effect, receive.active) == ("receive-customer", "RECEIVE_FROM_PARTY", True)
    boss.post(reverse("operation_delete", args=[receive.pk]))
    assert CashOperation.objects.filter(pk=receive.pk).exists()


def test_a_used_operation_is_not_deleted(boss):
    _new(boss)
    operation = CashOperation.objects.get(name="Взнос учредителя")
    bank = MoneyAccount.objects.create(name="Мбанк KGS", kind=MoneyAccount.Kind.BANK)
    founder = Party.objects.create(name="Эргешев Д.", is_customer=True)
    from apps.finance.services import record_money

    record_money(operation=operation, account=bank, amount="10", effective_date=date(2026, 12, 2), party=founder)
    response = boss.post(reverse("operation_delete", args=[operation.pk]), follow=True)
    assert CashOperation.objects.filter(pk=operation.pk).exists()
    assert "нельзя" in response.content.decode()


def test_operation_pages_open(boss):
    for name in ("operation_list", "operation_create"):
        assert boss.get(reverse(name)).status_code == 200
    receive = CashOperation.objects.get(code="receive-customer")
    page = boss.get(reverse("operation_edit", args=[receive.pk]))
    assert page.status_code == 200 and "можно только переименовать" in page.content.decode()


def test_the_standard_operations_and_articles_are_short(boss):
    from apps.finance.models import ExpenseCategory
    from apps.finance.reference_data import CASH_OPERATIONS, EXPENSE_CATEGORIES

    assert set(CashOperation.objects.values_list("code", flat=True)) == {row[0] for row in CASH_OPERATIONS}
    assert set(ExpenseCategory.objects.values_list("code", flat=True)) == {row[0] for row in EXPENSE_CATEGORIES}
    assert all(CashOperation(code=row[0]).is_system for row in CASH_OPERATIONS)
    bank_to_bank = CashOperation.objects.get(code="transfer-bank")
    assert (bank_to_bank.effect, bank_to_bank.source_kind, bank_to_bank.destination_kind) == ("TRANSFER", "BANK", "BANK")
