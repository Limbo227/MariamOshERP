"""Roles: the cashier and the operator see their own work, by a direct link too.

A page answers 403 without its right; the menu and the tabs leave it out. The cashier pays only
from cash desks, the operator only from bank accounts; money coming in may go to any account.
The cashier receives goods without seeing purchase prices.
"""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import Group
from django.test import Client
from django.urls import reverse

from apps.core.models import Organization, Party, User
from apps.core.services import record_opening
from apps.finance.models import CashOperation, ExpenseCategory, MoneyAccount, MoneyDocument
from apps.finance.queries import money_balance
from apps.finance.services import record_money
from apps.inventory.models import Product, ProductCategory, Warehouse
from apps.inventory.services import record_receipt
from apps.procurement.services import record_purchase
from apps.ui.access import user_rights
from apps.ui.roles import RIGHTS, ROLES

pytestmark = pytest.mark.django_db

DAY = date(2026, 12, 5)


def person(client, login, *roles):
    user = User.objects.create_user(login, password="Role-pass-1")
    for code in roles:
        user.groups.add(Group.objects.get(name=code))
    client.force_login(user)
    return user


@pytest.fixture
def mill(db):
    Organization.objects.create(legal_name="Дан-Юг")
    cash = MoneyAccount.objects.create(name="Касса", kind=MoneyAccount.Kind.CASH)
    bank = MoneyAccount.objects.create(name="Мбанк", kind=MoneyAccount.Kind.BANK)
    record_opening(effective_date=date(2026, 11, 30), money=[{"account": cash, "amount": "100000"}, {"account": bank, "amount": "900000"}])
    return SimpleNamespace(
        cash=cash,
        bank=bank,
        customer=Party.objects.create(name="Келечек", is_customer=True),
        supplier=Party.objects.create(name="Поставщик мешков", is_supplier=True),
        fuel=ExpenseCategory.objects.get(code="FUEL"),
    )


def expense(mill, account, amount="1000"):
    return record_money(
        operation=CashOperation.objects.get(code="expense"),
        account=account,
        amount=amount,
        effective_date=DAY,
        expense_category=mill.fuel,
    )


# ---- the roles themselves ----


def test_every_page_names_a_right_that_exists():
    from apps.ui.roles import EVERYONE
    from apps.ui.urls import urlpatterns

    for pattern in urlpatterns:
        right = getattr(pattern.callback, "erp_right", None)
        assert right is not None, pattern.name
        wanted = right if isinstance(right, frozenset) else {right}
        assert wanted == EVERYONE or wanted <= set(RIGHTS), pattern.name


def test_a_group_for_every_role_exists_after_migrate():
    assert set(ROLES) <= set(Group.objects.values_list("name", flat=True))


def test_roles_add_up_and_the_superuser_has_every_right(client):
    both = person(client, "both", "cashier", "operator")
    assert user_rights(both) == ROLES["cashier"].rights | ROLES["operator"].rights
    root = User.objects.create_superuser("root", password="Root-pass-1")
    assert user_rights(root) == frozenset(RIGHTS)


# ---- pages ----


def test_the_cashier_opens_the_cash_desk_and_not_the_bank_or_purchases(client, mill):
    person(client, "kassir", "cashier")
    for name in ("cash_in", "cash_out", "cash_book", "deposit_create", "receipt_list", "stock_list", "sale_list", "party_list"):
        assert client.get(reverse(name)).status_code == 200, name
    for name in ("bank_statements", "convert_create", "purchase_list", "contract_list", "report_suppliers", "directory_home", "bank_list"):
        response = client.get(reverse(name))
        assert response.status_code == 403, name
    page = client.get(reverse("bank_statements")).content.decode()
    assert "Кассир" in page and "Банк" in page


def test_the_operator_opens_purchases_and_the_bank_and_not_the_cash_desk_only_pages(client, mill):
    person(client, "oper", "operator")
    for name in ("bank_statements", "purchase_list", "materials_monitor", "report_suppliers", "receipt_list", "finance_home"):
        assert client.get(reverse(name)).status_code == 200, name
    for name in ("deposit_create", "cash_list", "sale_list", "directory_home"):
        assert client.get(reverse(name)).status_code == 403, name


def test_a_refused_page_answers_403_to_a_post_too(client, mill):
    person(client, "kassir", "cashier")
    response = client.post(reverse("convert_create"), {"amount": "100"})
    assert response.status_code == 403


def test_the_menu_and_the_tabs_show_only_the_persons_pages(client, mill):
    person(client, "kassir", "cashier")
    html = client.get(reverse("cash_in")).content.decode()
    assert reverse("cash_book") in html
    assert reverse("bank_statements") not in html
    assert reverse("purchase_list") not in html
    assert reverse("materials_monitor") not in html
    assert reverse("report_suppliers") not in html


def test_only_the_boss_sees_the_company_switcher(client, mill, erp_company):
    boss = Client()
    boss.force_login(User.objects.create_user("boss", password="Boss-pass-1"))
    User.objects.get(username="boss").groups.add(Group.objects.get(name="boss"))
    assert "ws-company-menu" in boss.get("/", HTTP_SEC_FETCH_DEST="document").content.decode()
    person(client, "kassir", "cashier")
    html = client.get("/", HTTP_SEC_FETCH_DEST="document").content.decode()
    assert "ws-company-menu" not in html


# ---- money ----


def test_the_cashier_pays_only_from_a_cash_desk(client, mill):
    person(client, "kassir", "cashier")
    form = client.get(reverse("expense_create")).context["form"]
    assert list(form.fields["account"].queryset) == [mill.cash]
    refused = client.post(
        reverse("expense_create"),
        {"article": mill.fuel.pk, "account": mill.bank.pk, "amount": "5000", "effective_date": "05/12/2026"},
    )
    assert refused.status_code == 200 and refused.context["form"].errors
    assert money_balance(mill.bank) == Decimal("900000")
    done = client.post(
        reverse("expense_create"),
        {"article": mill.fuel.pk, "account": mill.cash.pk, "amount": "5000", "effective_date": "05/12/2026"},
    )
    assert done.status_code == 302
    assert money_balance(mill.cash) == Decimal("95000")


def test_the_operator_pays_only_from_the_bank(client, mill):
    person(client, "oper", "operator")
    form = client.get(reverse("payment_create")).context["form"]
    assert list(form.fields["account"].queryset) == [mill.bank]


def test_a_qr_payment_taken_at_the_cash_desk_goes_to_the_bank(client, mill):
    person(client, "kassir", "cashier")
    response = client.post(
        reverse("customer_receipt_create"),
        {"party": mill.customer.pk, "account": mill.bank.pk, "payment_method": "QR", "amount": "8000", "effective_date": "05/12/2026"},
    )
    assert response.status_code == 302
    money = MoneyDocument.objects.get(party=mill.customer)
    assert money.account == mill.bank
    assert client.get(reverse("money_detail", args=[money.pk])).status_code == 200


def test_a_document_of_another_kind_of_account_cannot_be_opened_changed_or_deleted(client, mill):
    from_bank = expense(mill, mill.bank)
    from_cash = expense(mill, mill.cash)
    person(client, "kassir", "cashier")
    assert client.get(reverse("money_detail", args=[from_bank.pk])).status_code == 403
    assert client.post(reverse("money_delete", args=[from_bank.pk])).status_code == 403
    assert client.post(reverse("money_reverse", args=[from_bank.pk]), {"note": "ошибка"}).status_code == 403
    assert MoneyDocument.objects.filter(pk=from_bank.pk).exists()
    assert client.get(reverse("money_detail", args=[from_cash.pk])).status_code == 200
    assert client.post(reverse("money_delete", args=[from_cash.pk])).status_code == 302
    assert not MoneyDocument.objects.filter(pk=from_cash.pk).exists()


def test_the_cash_journals_and_reports_show_only_the_persons_accounts(client, mill):
    expense(mill, mill.bank, "7777")
    expense(mill, mill.cash, "3333")
    person(client, "kassir", "cashier")
    journal = client.get(reverse("finance_home")).content.decode()
    assert "3 333" in journal and "7 777" not in journal
    assert "Мбанк" not in client.get(reverse("report_money")).content.decode()
    choices = dict(client.get(reverse("report_cashflow")).context["choices"])
    assert choices == {str(mill.cash.pk): "Касса — KGS", "all": "Все кассы — KGS"}
    assert client.get(reverse("account_detail", args=[mill.bank.pk])).status_code == 403


def test_the_cashier_deposits_cash_in_the_bank_but_does_not_move_bank_money(client, mill):
    other_bank = MoneyAccount.objects.create(name="Оптима", kind=MoneyAccount.Kind.BANK)
    person(client, "kassir", "cashier")
    deposit = client.post(
        reverse("deposit_create"),
        {"account": mill.cash.pk, "counter_account": mill.bank.pk, "amount": "20000", "effective_date": "05/12/2026", "counterparty": "Кассир"},
    )
    assert deposit.status_code == 302
    refused = client.post(
        reverse("transfer_create"),
        {"account": mill.bank.pk, "counter_account": other_bank.pk, "amount": "1000", "effective_date": "05/12/2026"},
    )
    assert refused.status_code == 200 and "хотя бы одна сторона" in refused.content.decode()
    assert money_balance(other_bank) == Decimal("0")


# ---- receipts without prices ----


@pytest.fixture
def received(mill):
    raw = Warehouse.objects.create(code="raw", name="Склад сырья", kind=Warehouse.Kind.RAW)
    sack = Product.objects.create(sku="SACK", name="Мешок 50 кг", category=ProductCategory.objects.get(code="SACK"), unit="PCS")
    order = record_purchase(
        supplier=mill.supplier,
        effective_date=DAY,
        lines=[{"product": sack, "quantity": Decimal("1000"), "price": Decimal("23")}],
    )
    return record_receipt(
        supplier=mill.supplier,
        warehouse=raw,
        effective_date=DAY,
        lines=[{"product": sack, "quantity": Decimal("400"), "purchase_line": order.lines.get()}],
    )


def test_the_cashier_receives_goods_without_purchase_prices(client, received):
    person(client, "kassir", "cashier")
    page = client.get(reverse("receipt_detail", args=[received.pk])).content.decode()
    assert "Мешок 50 кг" in page and "400" in page
    assert "9 200" not in page and "Открытые суммы" not in page
    assert reverse("purchase_detail", args=[received.lines.get().purchase_line.order_id]) not in page


def test_the_operator_sees_the_receipt_with_its_prices(client, received):
    person(client, "oper", "operator")
    page = client.get(reverse("receipt_detail", args=[received.pk])).content.decode()
    assert "9 200" in page and "Открытые суммы" in page


# ---- home ----


def test_the_cashier_home_shows_the_cash_desks_and_not_the_boss_overview(client, mill):
    person(client, "kassir", "cashier")
    response = client.get(reverse("dashboard"))
    html = response.content.decode()
    assert response.status_code == 200
    assert "Кассир" in html and "Касса" in html and "100 000" in html
    assert "Мбанк" not in html
    assert "Мы должны поставщикам" not in html
    assert reverse("cash_in") in html and reverse("purchase_list") not in html


def test_a_settlement_row_links_only_to_a_document_the_person_may_open(client, mill):
    feed = Party.objects.create(name="Комбикорм", is_group=True)
    handed = record_money(operation=CashOperation.objects.get(code="group-out"), account=mill.cash, amount="5000", effective_date=DAY, party=feed)
    person(client, "oper", "operator")
    page = client.get(reverse("settlements"), {"party": feed.pk, "lane": "GROUP"}).content.decode()
    assert handed.document.number in page
    assert reverse("money_detail", args=[handed.pk]) not in page


def test_an_advance_row_links_only_to_a_document_the_person_may_open(client, mill):
    worker = Party.objects.create(name="Экспедитор", is_employee=True)
    issued = CashOperation.objects.get(code="accountable-advance")
    from_bank = record_money(operation=issued, account=mill.bank, amount="4000", effective_date=DAY, party=worker)
    from_cash = record_money(operation=issued, account=mill.cash, amount="3000", effective_date=DAY, party=worker)
    person(client, "kassir", "cashier")
    page = client.get(reverse("accountable_list")).content.decode()
    assert from_bank.document.number in page and from_cash.document.number in page
    assert reverse("money_detail", args=[from_bank.pk]) not in page
    assert reverse("money_detail", args=[from_cash.pk]) in page
