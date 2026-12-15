"""Every document opens from its journal in the form it was made with; it can be changed or deleted.

Also: one list of types for products and warehouses, the «⋮» menu in lists, and the
deletion rules that keep other documents whole.
"""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.urls import reverse

from apps.core.models import Document, Organization, Party, User
from apps.core.services import record_opening
from apps.finance.models import CashOperation, MoneyAccount, MoneyDocument
from apps.finance.queries import money_balance, party_amount
from apps.finance.services import record_money
from apps.inventory.models import GoodsReceipt, Product, ProductCategory, Warehouse
from apps.inventory.queries import stock_qty
from apps.inventory.services import record_receipt
from apps.procurement.models import RailwayStation, Shipment
from apps.procurement.services import (
    post_shipment,
    record_contract,
    record_purchase,
    record_shipment,
)
from apps.sales.services import sell_and_ship
from apps.ui.access import ensure_boss_group

pytestmark = pytest.mark.django_db

DAY = date(2026, 11, 20)


@pytest.fixture
def office(client):
    Organization.objects.create(legal_name="Мариам-Ош")
    user = User.objects.create_user("operator", password="Operator-pass-1")
    user.groups.add(ensure_boss_group())
    client.force_login(user)
    raw = Warehouse.objects.create(code="raw", name="Склад сырья", kind=Warehouse.Kind.RAW)
    finished = Warehouse.objects.create(
        code="fg", name="Склад готовой продукции", category=ProductCategory.objects.get(code="FLOUR")
    )
    sack = Product.objects.create(sku="SACK", name="Мешок 50 кг", category=ProductCategory.objects.get(code="SACK"), unit="PCS")
    wheat = Product.objects.create(sku="WHEAT", name="Пшеница 3 класс", category=ProductCategory.objects.get(code="WHEAT"), unit="KG")
    flour = Product.objects.create(
        sku="FLOUR",
        name="Мука Барс 50 кг",
        category=ProductCategory.objects.get(code="FLOUR"),
        unit=Product.Unit.BAG,
        unit_weight_kg=Decimal("50"),
    )
    supplier = Party.objects.create(name="Поставщик мешков", is_supplier=True)
    grain_supplier = Party.objects.create(name="Антера", is_supplier=True)
    customer = Party.objects.create(name="Покупатель", is_customer=True)
    cash = MoneyAccount.objects.create(name="Касса", kind=MoneyAccount.Kind.CASH)
    bank = MoneyAccount.objects.create(name="Банк", kind=MoneyAccount.Kind.BANK)
    record_opening(
        effective_date=date(2026, 11, 1),
        stock=[{"product": flour, "location": finished.locations.get(), "quantity": "100"}],
        money=[{"account": cash, "amount": "100000"}, {"account": bank, "amount": "500000"}],
    )
    return SimpleNamespace(
        client=client, raw=raw, finished=finished, sack=sack, wheat=wheat, flour=flour, supplier=supplier,
        grain_supplier=grain_supplier, customer=customer, cash=cash, bank=bank,
    )


def _sack_order(o, quantity="1000", price="20"):
    return record_purchase(
        supplier=o.supplier,
        effective_date=DAY,
        lines=[{"product": o.sack, "quantity": Decimal(quantity), "price": Decimal(price)}],
    )


def _receipt(o, order, quantity="400"):
    return record_receipt(
        supplier=o.supplier,
        warehouse=o.raw,
        effective_date=DAY,
        lines=[{"product": o.sack, "quantity": Decimal(quantity), "purchase_line": order.lines.get()}],
    )


# ---------- 3. Types ----------


def test_one_type_list_for_products_and_warehouses_and_grain_can_be_created(office):
    c = office.client
    page = c.get(reverse("product_create")).content.decode()
    assert "Тип" in page
    assert 'name="kind"' not in page
    warehouse_page = c.get(reverse("warehouse_create")).content.decode()
    assert 'name="kind"' not in warehouse_page
    assert "Тип номенклатуры" in warehouse_page
    # The same names in both lists.
    for row in ProductCategory.objects.filter(active=True):
        assert row.name in page
        assert row.name in warehouse_page
    response = c.post(reverse("category_create"), {"name": "Ячмень", "kind": "GRAIN", "active": "on"})
    assert response.status_code == 302
    barley = ProductCategory.objects.get(name="Ячмень")
    assert barley.kind == "GRAIN"
    response = c.post(
        reverse("product_create"),
        {"name": "Ячмень кормовой", "sku": "BARLEY", "category": barley.pk, "unit": "KG", "active": "on"},
    )
    assert response.status_code == 302
    barley_product = Product.objects.get(sku="BARLEY")
    assert barley_product.kind == Product.Kind.GRAIN
    contract = record_contract(supplier=office.grain_supplier, number="80", contract_date=DAY, currency="RUB")
    spec_form = c.get(reverse("specification_create", args=[contract.pk])).content.decode()
    assert "Ячмень кормовой" in spec_form
    assert "+ новый товар" in spec_form


def test_type_counting_rule_is_fixed_once_it_has_products(office):
    wheat_type = ProductCategory.objects.get(code="WHEAT")
    response = office.client.post(
        reverse("category_edit", args=[wheat_type.pk]), {"name": "Пшеница", "kind": "RAW", "active": "on"}
    )
    assert response.status_code == 302
    wheat_type.refresh_from_db()
    assert wheat_type.kind == "GRAIN"
    office.wheat.refresh_from_db()
    assert office.wheat.kind == "GRAIN"


def test_warehouse_side_follows_its_type(office):
    flour_type = ProductCategory.objects.get(code="FLOUR")
    office.client.post(reverse("warehouse_create"), {"code": "fg2", "name": "Склад муки 2", "category": flour_type.pk, "active": "on"})
    assert Warehouse.objects.get(code="fg2").kind == Warehouse.Kind.FINISHED


# ---------- 4. Documents open in their form; change and delete ----------


def test_receipt_opens_in_its_form_changes_keeping_its_number_and_deletes(office):
    order = _sack_order(office)
    receipt = _receipt(office, order)
    number = receipt.document.number
    c = office.client
    listing = c.get(reverse("receipt_list")).content.decode()
    assert f'data-href="{reverse("receipt_detail", args=[receipt.pk])}"' in listing
    page = c.get(reverse("receipt_detail", args=[receipt.pk])).content.decode()
    assert "Провести и закрыть" in page and 'name="quantity"' in page
    response = c.post(
        reverse("receipt_detail", args=[receipt.pk]),
        {"warehouse": office.raw.pk, "quantity": "350", "effective_date": "2026-11-21", "action": "post"},
    )
    assert response.status_code == 302
    receipt.refresh_from_db()
    assert receipt.document.number == number
    assert receipt.document.effective_date == date(2026, 11, 21)
    assert stock_qty(office.sack)[0] == Decimal("350")
    assert party_amount(office.supplier, "payable", "we_owe", "KGS") == Decimal("7000.00")
    response = c.post(reverse("receipt_delete", args=[receipt.pk]))
    assert response.status_code == 302
    assert not GoodsReceipt.objects.filter(pk=receipt.pk).exists()
    assert stock_qty(office.sack)[0] == Decimal("0")
    assert party_amount(office.supplier, "payable", "we_owe", "KGS") == Decimal("0")


def test_paid_receipt_is_not_deleted_but_change_keeps_the_payment(office):
    order = _sack_order(office)
    receipt = _receipt(office, order)
    payment = record_money(
        operation=CashOperation.objects.get(code="pay-supplier"),
        account=office.bank,
        amount="8000",
        effective_date=DAY,
        party=office.supplier,
    )
    response = office.client.post(reverse("receipt_delete", args=[receipt.pk]), follow=True)
    assert payment.document.number in response.content.decode()
    assert GoodsReceipt.objects.filter(pk=receipt.pk).exists()
    office.client.post(
        reverse("receipt_detail", args=[receipt.pk]),
        {"warehouse": office.raw.pk, "quantity": "500", "effective_date": "2026-11-20", "action": "post"},
    )
    # 500 × 20 = 10 000: the 8 000 paid still closes it, 2 000 stays owed.
    assert party_amount(office.supplier, "payable", "we_owe", "KGS") == Decimal("2000.00")
    assert party_amount(office.supplier, "payable", "they_owe", "KGS") == Decimal("0")


def test_customer_payment_opens_changes_and_deletes(office):
    money = record_money(
        operation=CashOperation.objects.get(code="receive-customer"),
        account=office.cash,
        amount="5000",
        effective_date=DAY,
        party=office.customer,
    )
    number = money.document.number
    c = office.client
    page = c.get(reverse("money_detail", args=[money.pk])).content.decode()
    assert 'name="amount"' in page and "Провести и закрыть" in page
    response = c.post(
        reverse("money_detail", args=[money.pk]),
        {"party": office.customer.pk, "account": office.cash.pk, "amount": "7 000", "effective_date": "2026-11-20", "action": "post"},
    )
    assert response.status_code == 302
    money.refresh_from_db()
    assert money.document.number == number
    assert money_balance(office.cash) == Decimal("107000.00")
    response = c.post(reverse("money_delete", args=[money.pk]))
    assert response.status_code == 302
    assert not MoneyDocument.objects.filter(pk=money.pk).exists()
    assert money_balance(office.cash) == Decimal("100000.00")


def test_supplier_payment_change_closes_debt_again(office):
    order = _sack_order(office)
    _receipt(office, order)
    money = record_money(
        operation=CashOperation.objects.get(code="pay-supplier"),
        account=office.bank,
        amount="3000",
        effective_date=DAY,
        party=office.supplier,
    )
    response = office.client.post(
        reverse("money_detail", args=[money.pk]),
        {"supplier": office.supplier.pk, "account": office.bank.pk, "amount": "8000", "effective_date": "2026-11-20", "action": "post"},
    )
    assert response.status_code == 302
    assert party_amount(office.supplier, "payable", "we_owe", "KGS") == Decimal("0")
    assert money_balance(office.bank) == Decimal("492000.00")


def test_sale_payment_is_changed_only_in_its_sale(office):
    sale = sell_and_ship(
        customer=office.customer,
        effective_date=DAY,
        lines=[{"product": office.flour, "count": "10", "price": "2000"}],
        paid="5000",
        account=office.cash,
    )
    money = sale.payments.get()
    page = office.client.get(reverse("money_detail", args=[money.pk])).content.decode()
    assert sale.document.number in page
    assert 'id="money-form"' not in page
    office.client.post(reverse("money_delete", args=[money.pk]))
    assert MoneyDocument.objects.filter(pk=money.pk).exists()


def test_posted_shipment_changes_weight_in_its_form_and_deletes(office):
    contract = record_contract(supplier=office.grain_supplier, number="292", contract_date=DAY, currency="RUB")
    order = record_purchase(
        supplier=office.grain_supplier,
        effective_date=DAY,
        lines=[{"product": office.wheat, "quantity": Decimal("140000"), "price": Decimal("19")}],
        currency="RUB",
        contract=contract,
        specification_number="1",
    )
    station = RailwayStation.objects.create(name="Кулунда")
    shipment = record_shipment(order=order, quantity=Decimal("70000"), departure_station=station, wagon_count=1, arrival_date=DAY)
    post_shipment(shipment)
    c = office.client
    listing = c.get(reverse("shipment_list")).content.decode()
    assert f'data-href="{reverse("shipment_detail", args=[shipment.pk])}"' in listing
    page = c.get(reverse("shipment_detail", args=[shipment.pk])).content.decode()
    assert 'id="shipment-form"' in page
    response = c.post(
        reverse("shipment_detail", args=[shipment.pk]),
        {
            "order": order.pk,
            "departure_station": station.pk,
            "quantity": "67550",
            "wagon_count": "1",
            "arrival_date": "2026-11-20",
            "action": "post",
        },
    )
    assert response.status_code == 302
    shipment.refresh_from_db()
    assert shipment.status == Shipment.Status.POSTED
    assert stock_qty(office.wheat)[0] == Decimal("67550")
    assert party_amount(office.grain_supplier, "payable", "we_owe", "RUB") == Decimal("1283450.00")
    response = c.post(reverse("shipment_delete", args=[shipment.pk]))
    assert response.status_code == 302
    assert not Shipment.objects.filter(pk=shipment.pk).exists()
    assert stock_qty(office.wheat)[0] == Decimal("0")
    assert party_amount(office.grain_supplier, "payable", "we_owe", "RUB") == Decimal("0")


def test_specification_and_contract_open_in_their_forms(office):
    contract = record_contract(supplier=office.grain_supplier, number="80", contract_date=DAY, currency="RUB")
    order = record_purchase(
        supplier=office.grain_supplier,
        effective_date=DAY,
        lines=[{"product": office.wheat, "quantity": Decimal("1000"), "price": Decimal("20")}],
        currency="RUB",
        contract=contract,
        specification_number="3",
    )
    c = office.client
    page = c.get(reverse("purchase_detail", args=[order.pk])).content.decode()
    assert 'id="purchase-form"' in page and 'name="price"' in page
    response = c.post(
        reverse("purchase_detail", args=[order.pk]),
        {"specification_number": "3", "product": office.wheat.pk, "quantity": "1 200", "price": "20,5", "currency": "RUB", "action": "post"},
    )
    assert response.status_code == 302
    line = order.lines.get()
    assert line.quantity == Decimal("1200") and line.price == Decimal("20.5")
    page = c.get(reverse("contract_detail", args=[contract.pk])).content.decode()
    assert 'id="contract-form"' in page and 'name="number"' in page


# ---------- 5. One «⋮» menu in lists ----------


def test_lists_use_one_menu_instead_of_separate_buttons(office):
    for name in ("product_list", "party_list", "warehouse_list", "contract_list", "category_list", "station_list", "term_list"):
        html = office.client.get(reverse(name)).content.decode()
        assert "btn-danger" not in html, name
        assert ">Изменить</a>" not in html.split("row-menu-list")[0], name
    html = office.client.get(reverse("product_list")).content.decode()
    assert "⋮" in html


# ---------- 6. Deletion keeps the chain of documents whole ----------


def test_used_product_customer_and_cash_are_not_deleted(office):
    sell_and_ship(
        customer=office.customer,
        effective_date=DAY,
        lines=[{"product": office.flour, "count": "1", "price": "2000"}],
        paid="2000",
        account=office.cash,
    )
    c = office.client
    c.post(reverse("product_delete", args=[office.flour.pk]))
    c.post(reverse("party_delete", args=[office.customer.pk]))
    c.post(reverse("account_delete", args=[office.cash.pk]))
    assert Product.objects.filter(pk=office.flour.pk).exists()
    assert Party.objects.filter(pk=office.customer.pk).exists()
    assert MoneyAccount.objects.filter(pk=office.cash.pk).exists()
    used_type = ProductCategory.objects.get(code="FLOUR")
    c.post(reverse("category_delete", args=[used_type.pk]))
    assert ProductCategory.objects.filter(pk=used_type.pk).exists()


@pytest.mark.section("flour")
def test_flour_already_sold_keeps_its_output_from_being_deleted(office):
    from apps.production.services import record_daily_output

    report = record_daily_output(effective_date=DAY, rows=[{"product": office.flour, "count": "5"}])
    sell_and_ship(
        customer=office.customer,
        effective_date=date(2026, 11, 21),
        lines=[{"product": office.flour, "count": "105", "price": "2000"}],
    )
    response = office.client.post(reverse("production_delete", args=[report.pk]), follow=True)
    assert "Нельзя удалить" in response.content.decode()
    assert Document.objects.filter(pk=report.document_id).exists()
