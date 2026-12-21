"""«Итоги месяца» for the director: sales by goods and grade, customers' money, debts, access."""

from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth.models import Group

from apps.core.models import Organization, Party, User
from apps.core.services import record_opening
from apps.finance.models import CashOperation, MoneyAccount
from apps.finance.services import record_money
from apps.inventory.models import Product, ProductCategory, StorageLocation, Warehouse
from apps.sales.services import sell_and_ship
from apps.ui.access import ensure_role_groups
from apps.ui.month import (
    Period,
    before,
    compared_words,
    flour_grade,
    month_period,
    month_report_figures,
    period_words,
)

pytestmark = pytest.mark.django_db

IN_TAB = {"HTTP_SEC_FETCH_DEST": "iframe"}


@pytest.mark.parametrize(
    ("name", "grade"),
    [
        ("1/C Сонун 50 кг", "первый сорт"),  # Latin C
        ("1/С Мариям 5кг", "первый сорт"),  # Cyrillic С
        ("2/C Мариям 50 кг", "второй сорт"),
        ("Высший/C Мариям 10 кг", "высший сорт"),
        ("Мука Барс в/с 50 кг", "высший сорт"),
        ("Мука Мариям 1 с 10 кг", "первый сорт"),
        ("Отруби РФ кг", None),
        ("1/C Мешок Сонун 50кг", "первый сорт"),
        ("Мука 10 кг", None),
    ],
)
def test_the_grade_of_flour_is_read_from_its_name(name, grade):
    assert flour_grade(name) == grade


def test_a_month_is_compared_with_the_same_days_of_the_month_before():
    running = month_period(2026, 12, date(2026, 12, 21))
    assert running == Period(date(2026, 12, 1), date(2026, 12, 21))
    assert before(running) == Period(date(2026, 11, 1), date(2026, 11, 21))
    assert period_words(running) == "1–21 декабря 2026"
    assert compared_words(before(running)) == "к 1–21 ноября"
    whole = month_period(2026, 11, date(2026, 12, 21))
    assert before(whole) == Period(date(2026, 10, 1), date(2026, 10, 31))
    assert compared_words(before(whole)) == "к октябрю"
    # 1–30 March against February, which has fewer days.
    assert before(month_period(2026, 3, date(2026, 3, 30))) == Period(date(2026, 2, 1), date(2026, 2, 28))


@pytest.fixture
def mill(db):
    Organization.objects.create(legal_name="Дан-Юг")
    finished = Warehouse.objects.create(code="fg", name="Склад готовой продукции", kind=Warehouse.Kind.FINISHED)
    place = StorageLocation.objects.create(warehouse=finished, name="Мука")
    flour = ProductCategory.objects.get(code="FLOUR")

    def bags(sku, name, kg):
        return Product.objects.create(sku=sku, name=name, category=flour, unit=Product.Unit.BAG, unit_weight_kg=Decimal(kg))

    first = bags("SONUN-50", "1/C Сонун 50 кг", "50")
    second = bags("MARIYAM-2-50", "2/C Мариям 50 кг", "50")
    top = bags("MARIYAM-VS-10", "Высший/C Мариям 10 кг", "10")
    bran = Product.objects.create(
        sku="BRAN", name="Отруби кг", category=ProductCategory.objects.get(code="BYPRODUCT"), unit=Product.Unit.KG
    )
    cash = MoneyAccount.objects.create(name="Касса", kind=MoneyAccount.Kind.CASH)
    bank = MoneyAccount.objects.create(name="Мбанк", kind=MoneyAccount.Kind.BANK)
    shop = Party.objects.create(name="Магазин «Береке»", is_customer=True)
    baker = Party.objects.create(name="Пекарня", is_customer=True)
    record_opening(
        effective_date=date(2026, 9, 30),
        stock=[
            {"product": first, "location": place, "quantity": "1000"},
            {"product": second, "location": place, "quantity": "1000"},
            {"product": top, "location": place, "quantity": "1000"},
            {"product": bran, "location": place, "quantity": "100000"},
        ],
        parties=[{"party": baker, "side": "THEY_OWE", "lane": "RECEIVABLE", "amount": "5000"}],
    )

    def sell(day, customer, lines, paid=None, account=None, method=""):
        return sell_and_ship(
            customer=customer,
            effective_date=day,
            lines=[{"product": product, "count": count, "price": price} for product, count, price in lines],
            paid=paid,
            account=account,
            payment_method=method,
        )

    # October: the month before.
    sell(date(2026, 10, 5), shop, [(first, "10", "1300")], Decimal("13000"), cash, "CASH")
    # November.
    sell(date(2026, 11, 3), shop, [(first, "20", "1350"), (bran, "2000", "20")], Decimal("67000"), cash, "CASH")
    sell(date(2026, 11, 4), shop, [(second, "10", "1000"), (top, "5", "300")], Decimal("11500"), bank, "QR")
    sell(date(2026, 11, 10), baker, [(first, "40", "1350")])  # on credit
    record_money(
        operation=CashOperation.objects.get(code="receive-customer"),
        account=cash,
        amount="20000",
        effective_date=date(2026, 11, 20),
        party=baker,
        payment_method="CASH",
    )
    return {"first": first, "bran": bran, "shop": shop, "baker": baker}


def test_the_month_adds_up(mill):
    report = month_report_figures(2026, 11, date(2026, 12, 21))
    sales = report["sales"]
    assert sales["amount"] == Decimal("27000") + Decimal("40000") + Decimal("10000") + Decimal("1500") + Decimal("54000")
    assert sales["invoices"] == 3
    labels = [(group["label"], group["amount"]) for group in sales["groups"]]
    assert labels == [
        ("Мука, высший сорт", Decimal("1500")),
        ("Мука, первый сорт", Decimal("81000")),
        ("Мука, второй сорт", Decimal("10000")),
        ("Отруби", Decimal("40000")),
    ]
    first = next(group for group in sales["groups"] if group["label"] == "Мука, первый сорт")
    assert first["bags"] == 60 and first["weight"] == "3,0"
    assert first["before"] == Decimal("13000") and first["change"] == 523
    row = first["rows"][0]
    assert row["quantity"] == "60 меш." and row["price"] == "1 350 / меш."
    bran = next(group for group in sales["groups"] if group["label"] == "Отруби")
    assert bran["rows"][0]["quantity"] == "2 000 кг" and bran["change"] is None

    money = {row["method"]: row for row in report["money"]["rows"]}
    assert money["CASH"]["sale"] == Decimal("67000") and money["CASH"]["later"] == Decimal("20000")
    assert money["QR"]["sale"] == Decimal("11500") and money["TRANSFER"]["total"] == 0
    assert report["money"]["totals"] == {"sale": Decimal("78500"), "later": Decimal("20000"), "total": Decimal("98500")}

    debts = report["debts"]
    assert debts["start"]["net"] == Decimal("5000")
    assert debts["on_credit"] == Decimal("54000")
    assert debts["repaid"] == Decimal("20000")
    assert debts["other"] == 0
    assert debts["end"]["net"] == Decimal("39000") == debts["end"]["debt"]

    top = report["customers"]["rows"]
    assert [row["name"] for row in top] == ["Магазин «Береке»", "Пекарня"]
    assert top[1]["paid_later"] == Decimal("20000") and top[1]["debt"] == Decimal("39000")


def _person(client, login, role):
    ensure_role_groups()
    user = User.objects.create_user(login, password="Month-pass-1")
    user.groups.add(Group.objects.get(name=role))
    client.force_login(user)
    return user


def test_the_director_opens_the_month_and_finds_it_in_the_menu(client, mill):
    _person(client, "boss", "boss")
    page = client.get("/reports/month/?month=2026-11", **IN_TAB).content.decode()
    assert "Итоги месяца" in page and "Мука, первый сорт" in page and "Ноябрь 2026" in page
    assert "Деньги от покупателей" in page and "Крупнейшие покупатели" in page
    workplace = client.get("/", HTTP_SEC_FETCH_DEST="document").content.decode()
    assert "/reports/month/" in workplace


@pytest.mark.parametrize("role", ["cashier", "operator"])
def test_the_month_is_only_for_the_director(client, mill, role):
    _person(client, role, role)
    assert client.get("/reports/month/", **IN_TAB).status_code == 403
    assert "/reports/month/" not in client.get("/", HTTP_SEC_FETCH_DEST="document").content.decode()
