"""Отчёты: «Продажи», «Дебиторы» с актом сверки, «Движение запасов», печать и выгрузка в Excel."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import Group
from django.urls import reverse

from apps.core.models import Organization, Party, User
from apps.core.services import record_opening, reverse_document
from apps.finance.debtors import debtors, statement, together
from apps.finance.models import CashOperation, MoneyAccount, OpenItem
from apps.finance.services import record_money
from apps.inventory.models import Product, ProductCategory, StorageLocation, Warehouse
from apps.inventory.reports import stock_movement
from apps.inventory.services import record_issue
from apps.sales.reports import sales_report
from apps.sales.services import record_sale
from apps.ui.access import ensure_boss_group, ensure_role_groups

pytestmark = pytest.mark.django_db

D = Decimal
START = date(2026, 12, 1)
END = date(2026, 12, 15)
BEFORE = date(2026, 11, 20)


@pytest.fixture
def shop(db):
    Organization.objects.create(legal_name="Тестовое предприятие")
    store = Warehouse.objects.create(code="fg", name="Склад готовой продукции", kind=Warehouse.Kind.FINISHED)
    place = StorageLocation.objects.create(warehouse=store, name="Секция 1")
    flour_type = ProductCategory.objects.get(code="FLOUR")
    flour = Product.objects.create(sku="F1", name="Мука высшая", category=flour_type, unit=Product.Unit.BAG, unit_weight_kg=D("50"))
    bran = Product.objects.create(sku="B1", name="Отруби", category=flour_type, unit=Product.Unit.KG)
    cash = MoneyAccount.objects.create(name="Касса", kind=MoneyAccount.Kind.CASH)
    return SimpleNamespace(
        store=store,
        place=place,
        flour=flour,
        bran=bran,
        cash=cash,
        buyer=Party.objects.create(name="Покупатель А", is_customer=True),
        other=Party.objects.create(name="Покупатель Б", is_customer=True),
        sister=Party.objects.create(name="Наше предприятие", is_group=True, is_customer=True),
        supplier=Party.objects.create(name="Поставщик мешков", is_supplier=True),
    )


def sell(shop, customer, day, *lines):
    return record_sale(
        customer=customer,
        effective_date=day,
        lines=[{"product": product, "quantity": quantity, "price": price} for product, quantity, price in lines],
    )


def pay(shop, customer, amount, day, code="receive-customer"):
    return record_money(
        operation=CashOperation.objects.get(code=code), account=shop.cash, amount=amount, effective_date=day, party=customer
    )


# ---------- Продажи ----------


def test_sales_by_customer_put_each_product_on_its_own_line_with_weight_price_and_paid(shop):
    sell(shop, shop.buyer, date(2026, 12, 2), (shop.flour, "100", "1500"), (shop.bran, "2000", "12"))
    sell(shop, shop.buyer, date(2026, 12, 9), (shop.flour, "20", "1600"))
    sell(shop, shop.other, date(2026, 12, 3), (shop.bran, "500", "12"))
    sell(shop, shop.buyer, BEFORE, (shop.flour, "5", "1400"))  # before the period: not counted
    gone = sell(shop, shop.other, date(2026, 12, 4), (shop.flour, "1", "1500"))
    reverse_document(gone.document, effective_date=date(2026, 12, 4))
    pay(shop, shop.buyer, "7000", BEFORE)  # an old debt is closed first
    pay(shop, shop.buyer, "100000", date(2026, 12, 10))

    rows, total, months = sales_report(START, END)

    buyer, other = rows
    assert buyer.label == "Покупатель А"
    assert buyer.revenue == D("206000")  # 150 000 + 24 000 + 32 000
    flour, bran = buyer.children
    assert (flour.label, flour.quantity, flour.revenue) == ("Мука высшая", D("120"), D("182000"))
    assert flour.tonnes == D("6")
    assert flour.price.quantize(D("0.01")) == D("1516.67")
    assert (bran.quantity, bran.tonnes, bran.price) == (D("2000"), D("2"), D("12"))
    assert buyer.tonnes == D("8")
    assert buyer.price is None  # sacks and kilograms do not make one price
    assert buyer.paid == D("100000")
    assert buyer.debt == D("106000")
    assert other.revenue == D("6000")  # the cancelled sale is left out
    assert total.revenue == D("212000")
    assert total.paid == D("100000")
    assert months == [(2026, 12)]
    assert buyer.months == {(2026, 12): D("206000")}


def test_sales_by_product_show_its_customers_and_a_product_filter_drops_paid(shop):
    sell(shop, shop.buyer, date(2026, 12, 2), (shop.bran, "2000", "12"))
    sell(shop, shop.other, date(2026, 12, 3), (shop.bran, "500", "14"))

    rows, total, _months = sales_report(START, END, by="products")
    (bran,) = rows
    assert (bran.label, bran.unit, bran.quantity, bran.revenue) == ("Отруби", "KG", D("2500"), D("31000"))
    assert [(child.label, child.quantity, child.price) for child in bran.children] == [
        ("Покупатель А", D("2000"), D("12")),
        ("Покупатель Б", D("500"), D("14")),
    ]
    assert total.paid is None  # paid is of whole sales, not of products

    rows, total, _months = sales_report(START, END, product=shop.bran)
    assert total.paid is None


def test_sales_months_mode_puts_every_month_in_its_own_column(shop):
    sell(shop, shop.buyer, date(2026, 11, 5), (shop.bran, "100", "10"))
    sell(shop, shop.buyer, date(2026, 12, 5), (shop.bran, "200", "10"))
    rows, total, months = sales_report(date(2026, 11, 1), END)
    assert months == [(2026, 11), (2026, 12)]
    assert rows[0].months == {(2026, 11): D("1000"), (2026, 12): D("2000")}
    assert total.revenue == D("3000")


# ---------- Дебиторы ----------


def test_each_party_is_one_line_with_goods_and_money_in_their_tab(shop):
    record_opening(
        effective_date=BEFORE,
        parties=[
            {"party": shop.buyer, "side": OpenItem.Side.THEY_OWE, "lane": OpenItem.Lane.RECEIVABLE, "amount": "5000"},
            {"party": shop.supplier, "side": OpenItem.Side.WE_OWE, "lane": OpenItem.Lane.PAYABLE, "amount": "8000"},
        ],
        money=[{"account": shop.cash, "amount": "500000"}],
    )
    sell(shop, shop.buyer, date(2026, 12, 2), (shop.bran, "1000", "12"))
    pay(shop, shop.buyer, "10000", date(2026, 12, 5))
    pay(shop, shop.sister, "40000", date(2026, 12, 6), code="group-out")

    lines = {line.party.name: line for line in debtors(START, END)}

    buyer = lines["Покупатель А"]
    assert (buyer.tab, buyer.opening, buyer.goods, buyer.received, buyer.closing) == ("customers", D("5000"), D("12000"), D("-10000"), D("7000"))
    supplier = lines["Поставщик мешков"]
    assert (supplier.tab, supplier.opening, supplier.closing) == ("suppliers", D("-8000"), D("-8000"))
    sister = lines["Наше предприятие"]
    assert (sister.tab, sister.given, sister.closing) == ("group", D("40000"), D("40000"))
    assert "Покупатель Б" not in lines  # nothing owed, nothing moved

    assert [line.party.name for line in debtors(START, END, q="постав")] == ["Поставщик мешков"]


def test_a_cancelled_payment_stays_in_its_column_with_its_cancellation(shop):
    sell(shop, shop.buyer, date(2026, 12, 2), (shop.bran, "1000", "12"))
    payment = pay(shop, shop.buyer, "12000", date(2026, 12, 3))
    reverse_document(payment.document, effective_date=date(2026, 12, 4))

    (line,) = debtors(START, END)
    assert (line.goods, line.received, line.closing) == (D("12000"), D("0"), D("12000"))


def test_a_customers_loan_is_in_loans_not_in_his_debt_for_goods_and_all_puts_them_together(shop):
    record_opening(effective_date=BEFORE, money=[{"account": shop.cash, "amount": "100000"}])
    sell(shop, shop.buyer, date(2026, 12, 2), (shop.bran, "1000", "12"))
    pay(shop, shop.buyer, "50000", date(2026, 12, 3), code="loan-give")

    tabs = {line.tab: line for line in debtors(START, END)}
    assert set(tabs) == {"customers", "loans"}
    assert tabs["customers"].closing == D("12000")
    assert tabs["loans"].given == D("50000")
    (line,) = together(tabs.values())
    assert (line.goods, line.given, line.closing) == (D("12000"), D("50000"), D("62000"))

    opening, rows, closing = statement(shop.buyer, START, END, lanes={OpenItem.Lane.RECEIVABLE})
    assert [row["column"] for row in rows] == ["goods"]
    assert closing == D("12000")


def test_a_company_of_the_group_is_one_line_with_all_its_settlements(shop):
    sell(shop, shop.sister, date(2026, 12, 2), (shop.bran, "1000", "12"))
    pay(shop, shop.sister, "40000", date(2026, 12, 3), code="group-in")

    (line,) = debtors(START, END)
    assert (line.tab, line.goods, line.received, line.closing) == ("group", D("12000"), D("-40000"), D("-28000"))


def test_the_act_of_reconciliation_runs_the_balance_document_by_document(shop):
    sell(shop, shop.buyer, BEFORE, (shop.bran, "100", "10"))
    sell(shop, shop.buyer, date(2026, 12, 2), (shop.bran, "1000", "12"))
    pay(shop, shop.buyer, "5000", date(2026, 12, 3))

    opening, rows, closing = statement(shop.buyer, START, END)
    assert opening == D("1000")
    assert [(row["column"], row["signed"], row["balance"]) for row in rows] == [
        ("goods", D("12000"), D("13000")),
        ("received", D("-5000"), D("8000")),
    ]
    assert closing == D("8000")


# ---------- Движение запасов ----------


def test_stock_movement_counts_a_cancelled_issue_against_the_issue(shop):
    record_opening(effective_date=BEFORE, stock=[{"product": shop.bran, "location": shop.place, "quantity": "5000"}])
    sale = sell(shop, shop.buyer, date(2026, 12, 2), (shop.bran, "1000", "12"))
    record_issue(
        customer=shop.buyer,
        warehouse=shop.store,
        effective_date=date(2026, 12, 2),
        lines=[{"product": shop.bran, "location": shop.place, "quantity": "600", "sale_line": sale.lines.get()}],
    )
    gone = record_issue(
        customer=shop.buyer,
        warehouse=shop.store,
        effective_date=date(2026, 12, 3),
        lines=[{"product": shop.bran, "location": shop.place, "quantity": "400", "sale_line": sale.lines.get()}],
    )
    reverse_document(gone.document, effective_date=date(2026, 12, 4))

    (store,) = stock_movement(START, END)
    (line,) = store.lines
    assert (store.name, line.name) == ("Склад готовой продукции", "Отруби")
    assert (line.opening, line.incoming, line.outgoing, line.closing) == (D("5000"), D("0"), D("600"), D("4400"))

    (store,) = stock_movement(START, END, party=shop.buyer)
    assert store.lines[0].outgoing == D("600")
    assert stock_movement(START, END, party=shop.other) == []


# ---------- Страницы ----------


@pytest.fixture
def boss(client, shop):
    user = User.objects.create_user("boss1", password="Boss-pass-1")
    user.groups.add(ensure_boss_group())
    client.force_login(user)
    return client


@pytest.mark.parametrize("name", ["report_sales", "report_debtors", "report_stock", "report_cashflow"])
def test_every_report_opens_prints_and_downloads_for_excel(boss, shop, name):
    sell(shop, shop.buyer, date(2026, 12, 2), (shop.bran, "1000", "12"))
    period = {"date_from": "01/12/2026", "date_to": "15/12/2026"}
    page = boss.get(reverse(name), period)
    assert page.status_code == 200
    assert "Печать" in page.content.decode()
    months = boss.get(reverse(name), {**period, "months": "1"})
    assert months.status_code == 200
    file = boss.get(reverse(name), {**period, "export": "csv"})
    assert file.status_code == 200
    assert file["Content-Type"].startswith("text/csv")
    assert file.content.startswith("﻿".encode())


def test_the_debtor_page_is_an_act_of_reconciliation(boss, shop):
    sell(shop, shop.buyer, date(2026, 12, 2), (shop.bran, "1000", "12"))
    page = boss.get(reverse("report_debtor", args=[shop.buyer.pk]), {"date_from": "01/12/2026", "date_to": "15/12/2026"})
    assert page.status_code == 200
    text = page.content.decode()
    assert "Акт сверки" in text
    assert "12 000" in text


@pytest.mark.parametrize(
    ("role", "tabs"),
    [("cashier", {"all", "customers", "group", "loans"}), ("operator", {"all", "group", "loans", "suppliers"})],
)
def test_debtor_tabs_follow_the_persons_rights(client, shop, role, tabs):
    ensure_role_groups()
    user = User.objects.create_user(f"{role}1", password="Role-pass-1")
    user.groups.add(Group.objects.get(name=role))
    client.force_login(user)
    page = client.get(reverse("report_debtors"))
    assert page.status_code == 200
    assert {tab["key"] for tab in page.context["tabs"]} == tabs


# ---------- Продажи и отгрузки, Поступления: оплата при продаже и погашение долга ----------


def test_the_sale_list_filters_a_period_a_product_and_how_it_was_paid(boss, shop):
    from apps.sales.services import sell_and_ship

    record_opening(effective_date=BEFORE, stock=[{"product": shop.bran, "location": shop.place, "quantity": "9000"}])
    sell_and_ship(
        customer=shop.buyer, effective_date=date(2026, 12, 2), lines=[{"product": shop.bran, "count": "100", "price": "12"}],
        paid="1200", account=shop.cash,
    )
    sell(shop, shop.buyer, date(2026, 12, 5), (shop.bran, "300", "12"))
    sell(shop, shop.other, date(2026, 12, 20), (shop.flour, "2", "1500"))
    pay(shop, shop.buyer, "3600", date(2026, 12, 6))  # the debt is repaid later: the sale stays «в долг»

    def shown(**params):
        page = boss.get(reverse("sale_list"), params)
        assert page.status_code == 200
        return [row["sale"].document.effective_date.day for row in page.context["rows"]], page.context["totals"]

    days, totals = shown(date_from="01/12/2026", date_to="10/12/2026")
    assert days == [5, 2]
    assert (totals["total"], totals["paid"], totals["credit"]) == (D("4800"), D("1200"), D("3600"))
    assert shown(date_from="01/12/2026", date_to="31/12/2026", paid="sale")[0] == [2]
    assert shown(date_from="01/12/2026", date_to="31/12/2026", paid="credit")[0] == [20, 5]
    assert shown(product=shop.flour.pk)[0] == [20]
    assert shown(day="02/12/2026")[0] == [2]


def test_customer_money_is_named_paid_at_sale_or_debt_repaid_in_the_journal(boss, shop):
    from apps.sales.services import sell_and_ship

    record_opening(effective_date=BEFORE, stock=[{"product": shop.bran, "location": shop.place, "quantity": "9000"}])
    sell_and_ship(
        customer=shop.buyer, effective_date=date(2026, 12, 2), lines=[{"product": shop.bran, "count": "100", "price": "12"}],
        paid="1200", account=shop.cash,
    )
    sell(shop, shop.buyer, date(2026, 12, 3), (shop.bran, "300", "12"))
    pay(shop, shop.buyer, "3000", date(2026, 12, 4))
    period = {"account": shop.cash.pk, "date_from": "01/12/2026", "date_to": "15/12/2026"}

    page = boss.get(reverse("cash_in"), period)
    assert sorted((row["what"], row["amount"]) for row in page.context["rows"]) == [
        ("Оплата при продаже", D("1200")),
        ("Погашение долга и аванс", D("3000")),
    ]
    assert [(card["label"], card["amount"]) for card in page.context["paid_cards"]] == [
        ("Оплата при продаже", D("1200")),
        ("Погашение долга и аванс", D("3000")),
    ]
    page = boss.get(reverse("cash_in"), {**period, "kind": "customers", "paid": "debt"})
    assert [row["amount"] for row in page.context["rows"]] == [D("3000")]


# ---------- Связанные документы ----------


def _sale_paid_in_three_ways(shop):
    """An advance on 1.12, a sale of 3 600 on 2.12 with 1 200 taken at once, 1 000 repaid on 5.12."""
    from apps.sales.services import sell_and_ship

    record_opening(effective_date=BEFORE, stock=[{"product": shop.bran, "location": shop.place, "quantity": "9000"}])
    pay(shop, shop.buyer, "500", date(2026, 12, 1))
    sale = sell_and_ship(
        customer=shop.buyer, effective_date=date(2026, 12, 2), lines=[{"product": shop.bran, "count": "300", "price": "12"}],
        paid="1200", account=shop.cash, payment_method="CASH",
    )
    repaid = pay(shop, shop.buyer, "1000", date(2026, 12, 5))
    return sale, repaid


def test_a_sales_related_documents_show_the_shipment_how_it_was_paid_and_what_is_owed(boss, shop):
    sale, _repaid = _sale_paid_in_three_ways(shop)
    form = boss.get(reverse("sale_detail", args=[sale.pk]))
    assert reverse("sale_related", args=[sale.pk]) in form.content.decode()

    page = boss.get(reverse("sale_related", args=[sale.pk]))
    assert page.status_code == 200
    assert [(row.what, row.amount, row.how) for row in page.context["documents"]] == [
        ("Продажа", D("3600"), ""),
        ("Отгрузка", None, ""),
        ("Оплата при продаже", D("1200"), "Наличными · Касса"),
    ]
    assert "300 кг" in page.context["documents"][1].detail
    debt = page.context["settlement"]
    assert [(row.what, row.amount) for row in debt.rows] == [
        ("Аванс", D("500")),
        ("Оплата при продаже", D("1200")),
        ("Погашение долга", D("1000")),
    ]
    assert (debt.total, debt.closed, debt.left) == (D("3600"), D("2700"), D("900"))
    assert all(row.url for row in debt.rows)  # the boss opens every payment from here


def test_money_shows_the_sales_it_closed_and_what_is_left_as_an_advance(boss, shop):
    sale, _repaid = _sale_paid_in_three_ways(shop)
    later = pay(shop, shop.buyer, "2000", date(2026, 12, 6))
    page = boss.get(reverse("money_related", args=[later.pk]))
    assert page.status_code == 200
    debt = page.context["settlement"]
    assert [(row.what, row.document.number, row.amount) for row in debt.rows] == [("Продажа", sale.document.number, D("900"))]
    assert (debt.left_label, debt.left) == ("Осталось авансом", D("1100"))

    taken = sale.payments.get()
    page = boss.get(reverse("money_related", args=[taken.pk]))
    assert [row.what for row in page.context["documents"]][0] == "Продажа — основание"


def test_a_cancelled_repayment_no_longer_closes_the_sale(boss, shop):
    sale, repaid = _sale_paid_in_three_ways(shop)
    reverse_document(repaid.document, effective_date=date(2026, 12, 7))
    debt = boss.get(reverse("sale_related", args=[sale.pk])).context["settlement"]
    assert [row.what for row in debt.rows] == ["Аванс", "Оплата при продаже"]
    assert debt.left == D("1900")


def test_related_documents_follow_the_rights_of_the_document(client, shop):
    sale, repaid = _sale_paid_in_three_ways(shop)
    ensure_role_groups()
    operator = User.objects.create_user("operator1", password="Role-pass-1")
    operator.groups.add(Group.objects.get(name="operator"))
    client.force_login(operator)
    assert client.get(reverse("sale_related", args=[sale.pk])).status_code == 403
    # Money that came in is open to anyone with money rights, as its own page is; the sale is not a link.
    page = client.get(reverse("money_related", args=[repaid.pk]))
    assert page.status_code == 200
    assert [(row.what, row.url) for row in page.context["settlement"].rows] == [("Продажа", None)]
