"""A shortfall already in an account's history does not stop new work; a new one is refused.

A year loaded from 1С keeps 1С's days when the cash desk or the bank went below zero. Before,
any money document on such an account was refused («Недостаточно денег»), money coming in too,
and so was changing or deleting an old one. Now a document is refused only for a shortfall it
causes itself, and the message names the day and the balance.

Changing a document is judged by what it changes in the end: posted again unchanged, a sale or
a money document leaves every account as it was, a sale paid in two ways keeps both payments,
and an average price from 1С keeps its four decimals.
"""

from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError

from apps.core.models import Document, Organization, Party, User
from apps.core.posting import delete_document
from apps.core.services import record_opening
from apps.finance.models import CashOperation, ExpenseCategory, MoneyAccount, MoneyDocument
from apps.finance.queries import money_balance, party_amount
from apps.finance.services import record_money, update_money
from apps.inventory.models import Product, ProductCategory, StorageLocation, Warehouse
from apps.sales.services import sale_payments, sell_and_ship
from apps.ui.access import ensure_role_groups

pytestmark = pytest.mark.django_db

D1, D2, D3, D4 = date(2026, 6, 1), date(2026, 6, 2), date(2026, 6, 3), date(2026, 6, 4)


def _money(code, account, amount, day, **more):
    return record_money(
        operation=CashOperation.objects.get(code=code), account=account, amount=amount, effective_date=day, **more
    )


def _expense(account, amount, day):
    return _money("expense", account, amount, day, expense_category=ExpenseCategory.objects.get(code="FUEL"))


def _income(account, amount, day):
    return _money("income", account, amount, day, expense_category=ExpenseCategory.objects.filter(group__section="INCOME").first())


@pytest.fixture
def cash(db):
    """1 000 on the 1st, 1 500 spent on the 2nd (as 1С had it: −500), 2 000 in on the 3rd: 1 500."""
    Organization.objects.create(legal_name="Дан-Юг")
    account = MoneyAccount.objects.create(name="Касса", kind=MoneyAccount.Kind.CASH)
    record_opening(effective_date=D1, money=[{"account": account, "amount": "1000"}])
    # The loader of 1С allows the minus while it loads and closes it again.
    MoneyAccount.objects.filter(pk=account.pk).update(overdraft_limit=Decimal("500"))
    account.refresh_from_db()
    _expense(account, "1500", D2)
    MoneyAccount.objects.filter(pk=account.pk).update(overdraft_limit=0)
    account.refresh_from_db()
    _income(account, "2000", D3)
    return account


def test_money_comes_in_and_goes_out_after_an_old_shortfall(cash):
    _income(cash, "300", D4)
    _expense(cash, "1800", D4)
    assert money_balance(cash) == Decimal("0")


def test_a_customer_payment_comes_in_after_an_old_shortfall(cash):
    customer = Party.objects.create(name="Магазин", is_customer=True)
    _money("receive-customer", cash, "700", D4, party=customer)
    assert money_balance(cash) == Decimal("2200")


def test_spending_more_than_there_is_is_refused_with_the_day_and_balance(cash):
    with pytest.raises(ValidationError) as exc:
        _expense(cash, "2000", D4)
    assert "на 04/06/2026 остаток стал бы −500" in str(exc.value)


def test_a_back_dated_expense_may_not_make_a_new_shortfall_later(cash):
    with pytest.raises(ValidationError) as exc:
        _expense(cash, "1600", D3)
    assert "на 03/06/2026 остаток стал бы −100" in str(exc.value)
    # A small one leaves every later day at or above zero: it goes through.
    _expense(cash, "100", D2)
    assert money_balance(cash) == Decimal("1400")


def test_a_document_after_an_old_shortfall_is_deleted_and_changed(cash):
    late = _expense(cash, "500", D4)
    update_money(late, account=cash, amount=Decimal("400"), effective_date=D4, expense_category=late.expense_category)
    delete_document(MoneyDocument.objects.get(pk=late.pk).document)
    assert money_balance(cash) == Decimal("1500")


def test_deleting_money_that_was_spent_later_is_still_refused(cash):
    _expense(cash, "1200", D4)
    income = MoneyDocument.objects.get(document__effective_date=D3)
    with pytest.raises(ValidationError) as exc:
        delete_document(income.document)
    assert "остаток стал бы −1 700" in str(exc.value)


def test_a_money_document_posted_again_unchanged_on_a_tight_account(db):
    """Remove-then-post would leave the day between short; the change is judged as a whole."""
    Organization.objects.create(legal_name="Дан-Юг")
    account = MoneyAccount.objects.create(name="Касса", kind=MoneyAccount.Kind.CASH)
    record_opening(effective_date=D1, money=[{"account": account, "amount": "1000"}])
    first = _expense(account, "600", D2)
    _expense(account, "400", D3)
    update_money(first, account=account, amount=Decimal("600"), effective_date=D2, expense_category=first.expense_category)
    assert money_balance(account) == Decimal("0")
    with pytest.raises(ValidationError) as exc:
        update_money(first, account=account, amount=Decimal("700"), effective_date=D2, expense_category=first.expense_category)
    assert "на 03/06/2026 остаток стал бы −100" in str(exc.value)
    assert money_balance(account) == Decimal("0")


@pytest.fixture
def shop(db, client):
    Organization.objects.create(legal_name="Дан-Юг")
    finished = Warehouse.objects.create(code="fg", name="Склад готовой продукции", kind=Warehouse.Kind.FINISHED)
    place = StorageLocation.objects.create(warehouse=finished, name="Мука")
    flour = Product.objects.create(
        sku="MERK-50",
        name="1/C Меркурий 50 кг",
        category=ProductCategory.objects.get(code="FLOUR"),
        unit=Product.Unit.BAG,
        unit_weight_kg=Decimal("50"),
    )
    cash = MoneyAccount.objects.create(name="Касса", kind=MoneyAccount.Kind.CASH)
    bank = MoneyAccount.objects.create(name="Мбанк", kind=MoneyAccount.Kind.BANK)
    record_opening(effective_date=D1, stock=[{"product": flour, "location": place, "quantity": "200"}])
    customer = Party.objects.create(name="Клиент (розница)", is_customer=True)
    ensure_role_groups()
    user = User.objects.create_user("boss", password="Boss-pass-1")
    user.groups.add(Group.objects.get(name="boss"))
    client.force_login(user)
    return {"flour": flour, "cash": cash, "bank": bank, "customer": customer, "client": client}


def test_a_sale_paid_in_two_ways_is_posted_again_as_it_was(shop):
    """As loaded from 1С: 75 sacks at an average price, paid in cash and by QR, each with 1С's comment."""
    sale = sell_and_ship(
        customer=shop["customer"],
        effective_date=D2,
        lines=[{"product": shop["flour"], "count": "75", "price": "1354.2667"}],
        paid=Decimal("80000"),
        account=shop["cash"],
        payment_method="CASH",
    )
    MoneyDocument.objects.filter(sale=sale).update(counterparty="Касса 1С")
    Document.objects.filter(money__sale=sale).update(note="1С: От покупателя / Оплата от покупателей(НАЛ)")
    _money(
        "receive-customer", shop["bank"], "21570", D2, party=shop["customer"], sale=sale, payment_method="QR",
        note="1С: От покупателя [QR из прихода в кассу]",
    )
    assert sale.lines.get().amount == Decimal("101570.00")
    client = shop["client"]
    page = client.get(f"/sales/{sale.pk}/", HTTP_SEC_FETCH_DEST="iframe").content.decode()
    assert "1 354,2667" in page
    assert "Оплачено при продаже" in page and "несколькими способами" in page

    response = client.post(
        f"/sales/{sale.pk}/",
        {
            "action": "post",
            "customer": shop["customer"].pk,
            "effective_date": "02/06/2026",
            "product": [shop["flour"].name, ""],
            "count": ["75", ""],
            "price": ["1 354,2667", ""],
            # The single payment of the form does not apply to this sale.
            "paid": "101570",
            "method": "QR",
            "account": shop["bank"].pk,
        },
        HTTP_SEC_FETCH_DEST="iframe",
    )
    assert response.status_code == 302
    sale.refresh_from_db()
    assert sale.lines.get().amount == Decimal("101570.00")
    payments = sorted(
        (money.account.name, money.amount, money.payment_method, money.document.note, money.counterparty)
        for money in sale_payments(sale)
    )
    assert payments == [
        ("Касса", Decimal("80000.00"), "CASH", "1С: От покупателя / Оплата от покупателей(НАЛ)", "Касса 1С"),
        ("Мбанк", Decimal("21570.00"), "QR", "1С: От покупателя [QR из прихода в кассу]", ""),
    ]
    assert money_balance(shop["cash"]) == Decimal("80000")
    assert money_balance(shop["bank"]) == Decimal("21570")
    assert party_amount(shop["customer"], "receivable", "they_owe", "KGS") == Decimal("0")


def test_a_sale_with_one_payment_keeps_its_comment_when_posted_again(shop):
    sale = sell_and_ship(
        customer=shop["customer"],
        effective_date=D2,
        lines=[{"product": shop["flour"], "count": "10", "price": "1350"}],
        paid=Decimal("13500"),
        account=shop["cash"],
        payment_method="CASH",
    )
    Document.objects.filter(money__sale=sale).update(note="1С: От покупателя / Оплата от покупателей(НАЛ)")
    response = shop["client"].post(
        f"/sales/{sale.pk}/",
        {
            "action": "post",
            "customer": shop["customer"].pk,
            "effective_date": "02/06/2026",
            "product": [shop["flour"].name],
            "count": ["10"],
            "price": ["1 350"],
            "paid": "13 500",
            "method": "CASH",
            "account": shop["cash"].pk,
        },
        HTTP_SEC_FETCH_DEST="iframe",
    )
    assert response.status_code == 302
    assert sale_payments(sale).get().document.note == "1С: От покупателя / Оплата от покупателей(НАЛ)"
