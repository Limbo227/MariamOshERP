"""Cashier sale (sale + issue + payment in one action) and the technologist's daily output."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.core.exceptions import ValidationError

from apps.core.models import Document, Organization, Party
from apps.core.services import record_opening
from apps.finance.models import MoneyAccount, MoneyDocument
from apps.finance.queries import money_balance, party_amount
from apps.inventory.models import GoodsIssue, Product, ProductCategory, StorageLocation, Warehouse
from apps.inventory.queries import stock_qty
from apps.production.services import record_daily_output
from apps.sales.services import delete_sale, sale_issues, sale_payments, sell_and_ship, update_sale

pytestmark = pytest.mark.django_db

DAY = date(2026, 11, 28)


@pytest.fixture
def shop(db):
    Organization.objects.create(legal_name="Мариам-Ош")
    raw = Warehouse.objects.create(code="raw", name="Склад сырья", kind=Warehouse.Kind.RAW)
    finished = Warehouse.objects.create(code="fg", name="Склад готовой продукции", kind=Warehouse.Kind.FINISHED)
    sack_bin = StorageLocation.objects.create(warehouse=raw, name="Мешки")
    flour_bin = StorageLocation.objects.create(warehouse=finished, name="Мука")
    sack = Product.objects.create(
        sku="SACK-BARS-50", name="Мешок Барс 50 кг", category=ProductCategory.objects.get(code="SACK"), unit="PCS"
    )
    flour = Product.objects.create(
        sku="BARS-VS-50",
        name="Мука Барс в/с 50 кг",
        category=ProductCategory.objects.get(code="FLOUR"),
        unit=Product.Unit.KG,
        package_kg=Decimal("50"),
        sack=sack,
    )
    bagged = Product.objects.create(
        sku="MARIYAM-10",
        name="Мука Мариям 1 с 10 кг",
        category=ProductCategory.objects.get(code="FLOUR"),
        unit=Product.Unit.BAG,
        unit_weight_kg=Decimal("10"),
    )
    bran = Product.objects.create(
        sku="BRAN", name="Отруби", category=ProductCategory.objects.get(code="BYPRODUCT"), unit=Product.Unit.KG
    )
    customer = Party.objects.create(name="ИП Сыдыкова А.", is_customer=True)
    cash = MoneyAccount.objects.create(name="Касса", kind=MoneyAccount.Kind.CASH)
    record_opening(
        effective_date=date(2026, 11, 1),
        stock=[
            {"product": flour, "location": flour_bin, "quantity": "5000", "bags": 100},
            {"product": bagged, "location": flour_bin, "quantity": "40"},
            {"product": bran, "location": flour_bin, "quantity": "3000"},
            {"product": sack, "location": sack_bin, "quantity": "100"},
        ],
    )
    return SimpleNamespace(
        raw=raw, finished=finished, sack_bin=sack_bin, flour_bin=flour_bin, sack=sack,
        flour=flour, bagged=bagged, bran=bran, customer=customer, cash=cash,
    )


def test_sale_ships_goods_takes_money_and_leaves_the_rest_as_debt(shop):
    sale = sell_and_ship(
        customer=shop.customer,
        effective_date=DAY,
        lines=[
            {"product": shop.flour, "count": "20", "price": "2150"},
            {"product": shop.bran, "count": "500", "price": "14.5"},
        ],
        paid="30000",
        account=shop.cash,
        driver="Абдраев К.",
        vehicle="03 KG 552 ABN",
    )
    assert sum(line.amount for line in sale.lines.all()) == Decimal("50250.00")
    assert stock_qty(shop.flour, shop.flour_bin) == (Decimal("4000"), 80)
    assert stock_qty(shop.bran, shop.flour_bin)[0] == Decimal("2500")
    assert party_amount(shop.customer, "receivable", "they_owe", "KGS") == Decimal("20250.00")
    assert money_balance(shop.cash) == Decimal("30000.00")
    assert sale_payments(sale).count() == 1
    assert sale_issues(sale).count() == 1
    assert sale.driver == "Абдраев К."


def test_sale_counts_bag_products_in_bags(shop):
    sale = sell_and_ship(
        customer=shop.customer,
        effective_date=DAY,
        lines=[{"product": shop.bagged, "count": "15", "price": "410"}],
    )
    line = sale.lines.get()
    assert line.quantity == Decimal("15")
    assert line.amount == Decimal("6150.00")
    assert stock_qty(shop.bagged)[0] == Decimal("25")
    assert party_amount(shop.customer, "receivable", "they_owe", "KGS") == Decimal("6150.00")


def test_new_sale_is_closed_first_by_the_customers_advance(shop):
    from apps.finance.models import CashOperation
    from apps.finance.services import record_money

    record_money(
        operation=CashOperation.objects.get(code="receive-customer"),
        account=shop.cash,
        amount="5000",
        effective_date=DAY,
        party=shop.customer,
    )
    assert party_amount(shop.customer, "receivable", "we_owe", "KGS") == Decimal("5000.00")
    sell_and_ship(customer=shop.customer, effective_date=DAY, lines=[{"product": shop.bagged, "count": "15", "price": "410"}])
    assert party_amount(shop.customer, "receivable", "we_owe", "KGS") == Decimal("0")
    assert party_amount(shop.customer, "receivable", "they_owe", "KGS") == Decimal("1150.00")


def test_short_stock_names_the_product_and_posts_nothing(shop):
    before = Document.objects.count()
    with pytest.raises(ValidationError) as caught:
        sell_and_ship(
            customer=shop.customer,
            effective_date=DAY,
            lines=[{"product": shop.flour, "count": "150", "price": "2150"}],
        )
    assert "Мука Барс в/с 50 кг" in " ".join(caught.value.messages)
    assert Document.objects.count() == before


def test_payment_needs_a_som_account(shop):
    usd = MoneyAccount.objects.create(name="Банк USD", kind=MoneyAccount.Kind.BANK, currency="USD")
    with pytest.raises(ValidationError):
        sell_and_ship(
            customer=shop.customer,
            effective_date=DAY,
            lines=[{"product": shop.flour, "count": "1", "price": "2150"}],
            paid="100",
            account=usd,
        )


def test_delete_sale_returns_goods_money_and_debt(shop):
    sale = sell_and_ship(
        customer=shop.customer,
        effective_date=DAY,
        lines=[{"product": shop.flour, "count": "10", "price": "2150"}],
        paid="5000",
        account=shop.cash,
    )
    number = sale.document.number
    delete_sale(sale)
    assert stock_qty(shop.flour, shop.flour_bin) == (Decimal("5000"), 100)
    assert money_balance(shop.cash) == Decimal("0.00")
    assert party_amount(shop.customer, "receivable", "they_owe", "KGS") == Decimal("0")
    assert not Document.objects.filter(number=number).exists()


def test_change_sale_keeps_number_and_rewrites_goods_money_and_debt(shop):
    sale = sell_and_ship(
        customer=shop.customer,
        effective_date=DAY,
        lines=[{"product": shop.flour, "count": "10", "price": "2150"}],
        paid="5000",
        account=shop.cash,
    )
    number = sale.document.number
    update_sale(
        sale,
        customer=shop.customer,
        effective_date=DAY,
        lines=[{"product": shop.flour, "count": "12", "price": "2100"}, {"product": shop.bran, "count": "100", "price": "14"}],
        paid="20000",
        account=shop.cash,
        driver="Касымов Н.",
    )
    sale.refresh_from_db()
    assert sale.document.number == number
    assert sale.document.state == Document.State.POSTED
    assert sale.driver == "Касымов Н."
    assert stock_qty(shop.flour, shop.flour_bin) == (Decimal("4400"), 88)
    assert stock_qty(shop.bran)[0] == Decimal("2900")
    assert money_balance(shop.cash) == Decimal("20000.00")
    assert party_amount(shop.customer, "receivable", "they_owe", "KGS") == Decimal("6600.00")
    assert sale_payments(sale).count() == 1
    assert sale_issues(sale).count() == 1


def test_sale_paid_later_by_another_payment_is_not_deleted_but_can_change(shop):
    from apps.finance.models import CashOperation
    from apps.finance.services import record_money

    sale = sell_and_ship(
        customer=shop.customer, effective_date=DAY, lines=[{"product": shop.flour, "count": "10", "price": "2150"}]
    )
    later = record_money(
        operation=CashOperation.objects.get(code="receive-customer"),
        account=shop.cash,
        amount="21500",
        effective_date=DAY,
        party=shop.customer,
    )
    with pytest.raises(ValidationError) as caught:
        delete_sale(sale)
    assert later.document.number in " ".join(caught.value.messages)
    update_sale(
        sale, customer=shop.customer, effective_date=DAY, lines=[{"product": shop.flour, "count": "8", "price": "2150"}]
    )
    # The later payment closes the smaller sale again; the rest stays as the customer's advance.
    assert party_amount(shop.customer, "receivable", "they_owe", "KGS") == Decimal("0")
    assert party_amount(shop.customer, "receivable", "we_owe", "KGS") == Decimal("4300.00")


def test_daily_output_adds_flour_and_uses_empty_sacks(shop):
    report = record_daily_output(
        effective_date=DAY,
        rows=[
            {"product": shop.flour, "count": "30"},
            {"product": shop.bran, "count": "870"},
        ],
    )
    assert report.document.state == Document.State.POSTED
    assert stock_qty(shop.flour, shop.flour_bin) == (Decimal("6500"), 130)
    assert stock_qty(shop.sack, shop.sack_bin)[0] == Decimal("70")
    assert stock_qty(shop.bran)[0] == Decimal("3870")


def test_daily_output_says_which_sack_is_missing(shop):
    with pytest.raises(ValidationError) as caught:
        record_daily_output(effective_date=DAY, rows=[{"product": shop.flour, "count": "101"}])
    assert "Мешок Барс 50 кг" in " ".join(caught.value.messages)
    assert not GoodsIssue.objects.exists()


@pytest.fixture
def cashier(client, shop):
    from apps.core.models import User
    from apps.ui.access import ensure_boss_group

    user = User.objects.create_user("cashier", password="Cashier-pass-1", first_name="Осмонов", last_name="Д.")
    user.groups.add(ensure_boss_group())
    client.force_login(user)
    return client


@pytest.mark.section("flour")
def test_production_screen_posts_typed_rows(cashier, shop):
    from django.urls import reverse

    page = cashier.get(reverse("production_create"))
    assert page.status_code == 200
    assert "Мука Барс в/с 50 кг" in page.content.decode()
    response = cashier.post(
        reverse("production_create"),
        {
            "effective_date": "2026-11-28",
            "product": ["мука барс в/с 50 кг", "BRAN", ""],
            "count": ["30", "870", ""],
        },
    )
    assert response.status_code == 302
    assert stock_qty(shop.flour, shop.flour_bin) == (Decimal("6500"), 130)
    assert stock_qty(shop.bran)[0] == Decimal("3870")
    from apps.production.models import ProductionReport

    report = ProductionReport.objects.get()
    listing = cashier.get(reverse("production_list")).content.decode()
    assert report.document.number in listing
    page = cashier.get(reverse("production_detail", args=[report.pk])).content.decode()
    assert 'value="Мука Барс в/с 50 кг"' in page
    assert "Мешок Барс 50 кг" in page
    assert "Провести и закрыть" in page
    # Change the posted day in the same table: 30 sacks become 25.
    changed = cashier.post(
        reverse("production_detail", args=[report.pk]),
        {"effective_date": "2026-11-28", "product": ["Мука Барс в/с 50 кг", "Отруби"], "count": ["25", "870"], "action": "post"},
    )
    assert changed.status_code == 302
    report.refresh_from_db()
    assert report.document.state == Document.State.POSTED
    assert stock_qty(shop.flour, shop.flour_bin) == (Decimal("6250"), 125)
    assert stock_qty(shop.sack, shop.sack_bin)[0] == Decimal("75")
    deleted = cashier.post(reverse("production_delete", args=[report.pk]))
    assert deleted.status_code == 302
    assert stock_qty(shop.flour, shop.flour_bin) == (Decimal("5000"), 100)
    assert stock_qty(shop.sack, shop.sack_bin)[0] == Decimal("100")


@pytest.mark.section("flour")
def test_production_screen_keeps_rows_when_a_product_is_unknown(cashier, shop):
    from django.urls import reverse

    response = cashier.post(
        reverse("production_create"),
        {"effective_date": "2026-11-28", "product": ["Барсик", "Отруби"], "count": ["10", "500"]},
    )
    html = response.content.decode()
    assert response.status_code == 200
    assert "не найден" in html
    assert 'value="Барсик"' in html
    assert stock_qty(shop.bran)[0] == Decimal("3000")


def test_sale_screen_shows_debt_posts_and_prints_waybill(cashier, shop):
    from django.urls import reverse

    box = cashier.get(reverse("sale_customer"), {"customer": shop.customer.pk})
    assert "Долг сейчас" in box.content.decode()
    response = cashier.post(
        reverse("sale_create"),
        {
            "effective_date": "2026-11-28",
            "customer": shop.customer.pk,
            "product": ["Мука Барс в/с 50 кг", "Отруби", ""],
            "count": ["20", "500", ""],
            "price": ["2 150", "14,5", ""],
            "paid": "30 000",
            "account": shop.cash.pk,
            "driver": "Абдраев К.",
            "vehicle": "03 KG 552 ABN",
        },
    )
    assert response.status_code == 302
    assert party_amount(shop.customer, "receivable", "they_owe", "KGS") == Decimal("20250.00")
    waybill = cashier.get(response["Location"]).content.decode()
    assert "РАСХОДНАЯ НАКЛАДНАЯ" in waybill
    assert "Пятьдесят тысяч двести пятьдесят сом 00 тыйын" in waybill
    assert "2 150,00" in waybill
    assert "03 KG 552 ABN" in waybill
    listing = cashier.get(reverse("sale_list")).content.decode()
    assert "ИП Сыдыкова А." in listing
    assert "Частично" in listing


def test_sale_screen_reports_short_stock_without_posting(cashier, shop):
    from django.urls import reverse

    before = Document.objects.count()
    response = cashier.post(
        reverse("sale_create"),
        {
            "effective_date": "2026-11-28",
            "customer": shop.customer.pk,
            "product": ["Мука Барс в/с 50 кг"],
            "count": ["500"],
            "price": ["2150"],
            "account": shop.cash.pk,
        },
    )
    assert response.status_code == 200
    assert "Не хватает" in response.content.decode()
    assert Document.objects.count() == before


def test_sale_opens_from_journal_in_its_form_changes_and_deletes(cashier, shop):
    from django.urls import reverse

    sale = sell_and_ship(
        customer=shop.customer,
        effective_date=DAY,
        lines=[{"product": shop.flour, "count": "10", "price": "2150"}],
        paid="21500",
        account=shop.cash,
    )
    listing = cashier.get(reverse("sale_list")).content.decode()
    assert f'data-href="{reverse("sale_detail", args=[sale.pk])}"' in listing
    assert "⋮" in listing
    page = cashier.get(reverse("sale_detail", args=[sale.pk])).content.decode()
    assert 'value="Мука Барс в/с 50 кг"' in page
    assert "Провести и закрыть" in page
    assert reverse("sale_print", args=[sale.pk]) in page
    changed = cashier.post(
        reverse("sale_detail", args=[sale.pk]),
        {
            "effective_date": "2026-11-28",
            "customer": shop.customer.pk,
            "product": ["Мука Барс в/с 50 кг"],
            "count": ["12"],
            "price": ["2 150"],
            "paid": "10 000",
            "account": shop.cash.pk,
            "action": "post",
        },
    )
    assert changed.status_code == 302
    sale.refresh_from_db()
    assert stock_qty(shop.flour, shop.flour_bin) == (Decimal("4400"), 88)
    assert money_balance(shop.cash) == Decimal("10000.00")
    assert party_amount(shop.customer, "receivable", "they_owe", "KGS") == Decimal("15800.00")
    printed = cashier.get(reverse("sale_print", args=[sale.pk])).content.decode()
    assert "РАСХОДНАЯ НАКЛАДНАЯ" in printed
    response = cashier.post(reverse("sale_delete", args=[sale.pk]))
    assert response.status_code == 302
    assert stock_qty(shop.flour, shop.flour_bin) == (Decimal("5000"), 100)
    assert money_balance(shop.cash) == Decimal("0.00")
    assert party_amount(shop.customer, "receivable", "they_owe", "KGS") == Decimal("0")


@pytest.mark.section("flour")
def test_new_sidebar_lists_production_and_sales(cashier):
    from django.urls import reverse

    html = cashier.get(reverse("dashboard")).content.decode()
    assert "Производство" in html
    assert "Продажи" in html
    assert reverse("sale_list") in html


def test_old_sale_without_shipment_ships_when_changed_and_needs_stock(shop):
    from apps.sales.services import record_sale

    sale = record_sale(
        customer=shop.customer,
        effective_date=DAY,
        lines=[{"product": shop.flour, "quantity": "500", "price": "43", "bags": 10}],
    )
    with pytest.raises(ValidationError) as caught:
        update_sale(sale, customer=shop.customer, effective_date=DAY, lines=[{"product": shop.flour, "count": "150", "price": "2150"}])
    assert "Не хватает" in " ".join(caught.value.messages)
    update_sale(sale, customer=shop.customer, effective_date=DAY, lines=[{"product": shop.flour, "count": "12", "price": "2150"}])
    assert sale_issues(sale).exists()
    assert stock_qty(shop.flour, shop.flour_bin) == (Decimal("4400"), 88)
    assert party_amount(shop.customer, "receivable", "they_owe", "KGS") == Decimal("25800.00")


def test_sale_payment_goes_to_cash_or_to_the_bank_by_qr_or_transfer(shop):
    from apps.finance.models import PaymentMethod

    bank = MoneyAccount.objects.create(name="Мбанк KGS", kind=MoneyAccount.Kind.BANK)
    cash_sale = sell_and_ship(
        customer=shop.customer,
        effective_date=DAY,
        lines=[{"product": shop.flour, "count": "1", "price": "2150"}],
        paid="2150",
        account=shop.cash,
        payment_method=PaymentMethod.QR,
    )
    qr_sale = sell_and_ship(
        customer=shop.customer,
        effective_date=DAY,
        lines=[{"product": shop.flour, "count": "1", "price": "2150"}],
        paid="2150",
        account=bank,
        payment_method=PaymentMethod.QR,
    )
    # Money in a cash desk is always cash, whatever was ticked.
    assert cash_sale.payments.get().payment_method == PaymentMethod.CASH
    assert qr_sale.payments.get().payment_method == PaymentMethod.QR
    assert money_balance(bank) == Decimal("2150.00")


def test_sale_screen_puts_qr_money_on_the_bank_account(cashier, shop):
    from django.urls import reverse

    from apps.finance.models import PaymentMethod

    bank = MoneyAccount.objects.create(name="Мбанк KGS", kind=MoneyAccount.Kind.BANK)
    response = cashier.post(
        reverse("sale_create"),
        {
            "effective_date": "2026-11-28",
            "customer": shop.customer.pk,
            "product": ["Мука Барс в/с 50 кг"],
            "count": ["2"],
            "price": ["2150"],
            "paid": "4300",
            "method": "QR",
            "account": shop.cash.pk,
        },
    )
    assert response.status_code == 302
    money = MoneyDocument.objects.get()
    assert money.account == bank
    assert money.payment_method == PaymentMethod.QR
    assert money_balance(shop.cash) == Decimal("0")


@pytest.mark.section("flour")
def test_director_sees_today_output_sales_money_and_debts(cashier, shop):
    from django.urls import reverse
    from django.utils import timezone

    today = timezone.localdate()
    record_daily_output(
        effective_date=today,
        rows=[{"product": shop.flour, "count": "10"}],
    )
    sell_and_ship(
        customer=shop.customer,
        effective_date=today,
        lines=[{"product": shop.flour, "count": "2", "price": "2150"}],
        paid="1000",
        account=shop.cash,
    )
    page = cashier.get(reverse("dashboard"))
    assert page.status_code == 200
    figures = page.context["director"]
    assert figures["output_today"]["bags"] == 10
    assert figures["output_today"]["tons"] == Decimal("0.5")
    assert figures["sales_today"] == {"amount": Decimal("4300.00"), "count": 1}
    assert figures["money_today"]["in"] == Decimal("1000.00")
    assert figures["customer_debt"]["amount"] == Decimal("3300.00")
