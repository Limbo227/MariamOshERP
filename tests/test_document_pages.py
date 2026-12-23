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


def _wheat_shipment(office):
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
    return record_shipment(order=order, quantity=Decimal("70000"), departure_station=station, wagon_count=1, arrival_date=DAY)


def _shipment_data(shipment, **overrides):
    return {
        "order": shipment.order_id,
        "departure_station": shipment.departure_station_id,
        "quantity": "70000",
        "wagon_count": "1",
        "arrival_date": "2026-11-20",
        "action": "post",
        **overrides,
    }


@pytest.mark.parametrize("role", ["boss", "operator", "cashier"])
def test_receipt_supplier_with_only_specifications(office, role):
    from django.contrib.auth.models import Group

    o = office
    o.grain_supplier.name = "Продресурс"
    o.grain_supplier.save()
    shipment = _wheat_shipment(o)
    other_order = _sack_order(o)
    user = User.objects.create_user(f"receiver-{role}")
    user.groups.add(Group.objects.get_or_create(name=role)[0])
    o.client.force_login(user)
    url = reverse("receipt_create")
    listing = o.client.get(url).content.decode()
    assert o.supplier.name in listing
    assert o.grain_supplier.name not in listing
    # A stale selection cannot expose an order belonging to the previous supplier.
    page = o.client.get(url, {"supplier": o.grain_supplier.pk, "order": other_order.pk})
    assert page.context["order"] is None and not page.context["orders"]
    assert page.context["shipment_drafts"] is None
    if role == "cashier":
        assert o.client.get(url, {"order": shipment.order_id}).context["order"] is None
    else:
        assert o.grain_supplier in o.client.get(reverse("shipment_list")).context["suppliers"]
    assert not GoodsReceipt.objects.exists()


def test_receipt_mixed_supplier_keeps_ordinary_order_and_shipment_link(office):
    o = office
    o.grain_supplier = o.supplier
    shipment = _wheat_shipment(o)
    order = _sack_order(o)
    url = reverse("receipt_create")
    response = o.client.get(url, {"supplier": o.supplier.pk, "order": order.pk})
    assert response.context["orders"] == [order]
    assert response.context["order"] == order
    assert response.context["shipment_drafts"] == 1
    assert "Открыть черновики поставок (1)" in response.content.decode()
    for name in ("shipment_list", "wheat_summary", "purchase_list", "materials_monitor", "receipt_create"):
        assert list(o.client.get(reverse(name)).context["suppliers"]) == [o.supplier]
    post_shipment(shipment)
    page = o.client.get(url, {"supplier": o.supplier.pk})
    assert page.context["shipment_drafts"] == 0
    assert "Все поставки этого поставщика" in page.content.decode()
    assert "Открыть черновики" not in page.content.decode()


def test_purchase_filters_separate_orders_and_specifications_but_keep_shared_lists(office):
    o = office
    shipment = _wheat_shipment(o)
    order = _sack_order(o)
    _sack_order(o)
    new = Party.objects.create(name="Новый поставщик", is_supplier=True)
    for name in ("wheat_summary", "shipment_list"):
        page = o.client.get(reverse(name))
        assert list(page.context["suppliers"]) == [o.grain_supplier]
    for name in ("materials_monitor", "purchase_list", "receipt_create"):
        page = o.client.get(reverse(name))
        assert list(page.context["suppliers"]) == [o.supplier]
        assert shipment.order.document.number not in page.content.decode()
        assert order.document.number in page.content.decode()
    for name in ("incoming_invoice", "contract_create", "purchase_create"):
        form = o.client.get(reverse(name)).context["form"]
        assert set(form.fields["supplier"].queryset) == {o.supplier, o.grain_supplier, new}
    listing = o.client.get(reverse("receipt_list"))
    assert set(listing.context["suppliers"]) == {o.supplier, o.grain_supplier, new}
    report = o.client.get(reverse("report_procurement"))
    assert {order.pk, shipment.order_id} <= {row.pk for row in report.context["page"]}


def test_completed_orders_stay_in_journals_but_not_the_receiving_picker(office):
    from apps.procurement.models import PurchaseOrder

    o = office
    order = _sack_order(o)
    PurchaseOrder.objects.filter(pk=order.pk).update(operational_status=PurchaseOrder.OperationalStatus.COMPLETED)
    for name in ("materials_monitor", "purchase_list"):
        assert list(o.client.get(reverse(name)).context["suppliers"]) == [o.supplier]
    page = o.client.get(reverse("receipt_create"))
    assert not page.context["suppliers"] and not page.context["orders"]


def test_shipment_chooses_between_universal_warehouses_only_when_posting(office):
    other = Warehouse.objects.create(code="second", name="Второй склад")
    inactive = Warehouse.objects.create(code="closed", name="Закрытый склад", active=False)
    shipment = _wheat_shipment(office)
    url = reverse("shipment_detail", args=[shipment.pk])
    page = office.client.get(url)
    assert 'name="warehouse"' in page.content.decode()
    field = page.context["form"].fields["warehouse"]
    assert set(field.queryset) == {office.raw, other}
    assert not field.initial
    assert office.client.post(url, _shipment_data(shipment, action="save")).status_code == 302

    for value in ("", inactive.pk, office.finished.pk):
        response = office.client.post(url, _shipment_data(shipment, warehouse=value))
        assert response.status_code == 200
        assert "warehouse" in response.context["form"].errors
        shipment.refresh_from_db()
        assert shipment.status == Shipment.Status.DRAFT and not shipment.receipt_id
        assert stock_qty(office.wheat)[0] == 0
        assert party_amount(office.grain_supplier, "payable", "we_owe", "RUB") == 0

    response = office.client.post(url, _shipment_data(shipment, warehouse=other.pk))
    assert response.status_code == 302
    shipment.refresh_from_db()
    assert shipment.receipt.warehouse == other
    assert stock_qty(office.wheat, office.raw.locations.get())[0] == 0
    assert stock_qty(office.wheat, other.locations.get())[0] == Decimal("70000")
    assert party_amount(office.grain_supplier, "payable", "we_owe", "RUB") == Decimal("1330000")


def test_warehouse_directory_shows_the_purpose_separately_from_the_type(office):
    finished = Warehouse.objects.create(code="gp", name="Склад №2", kind=Warehouse.Kind.FINISHED)
    listing = office.client.get(reverse("warehouse_list")).content.decode()
    assert "Назначение" in listing and "Любые типы" in listing
    for warehouse in (office.raw, finished):
        purpose = warehouse.get_kind_display()
        assert f">{purpose}</td>" in listing
        detail = office.client.get(reverse("warehouse_detail", args=[warehouse.pk])).content.decode()
        assert f"Назначение — {purpose}" in detail


def test_wheat_goes_to_raw_when_both_stores_accept_any_type(office):
    # The 1C import sets kind but leaves category empty. Names and order are irrelevant.
    finished = Warehouse.objects.create(code="gp", name="А", kind=Warehouse.Kind.FINISHED)
    shipment = _wheat_shipment(office)
    url = reverse("shipment_detail", args=[shipment.pk])
    field = office.client.get(url).context["form"].fields["warehouse"]
    assert list(field.queryset) == [office.raw]
    assert field.initial == office.raw.pk
    invalid = office.client.post(url, _shipment_data(shipment, warehouse=finished.pk))
    assert "warehouse" in invalid.context["form"].errors
    assert office.client.post(url, _shipment_data(shipment)).status_code == 302
    shipment.refresh_from_db()
    assert shipment.receipt.warehouse == office.raw
    assert stock_qty(office.wheat, finished.locations.get())[0] == 0
    assert stock_qty(office.wheat, office.raw.locations.get())[0] == Decimal("70000")


def test_shipment_prefers_one_matching_warehouse_and_posts_without_manual_choice(office):
    grain = Warehouse.objects.create(code="grain", name="Элеватор", category=office.wheat.category)
    shipment = _wheat_shipment(office)
    url = reverse("shipment_detail", args=[shipment.pk])
    field = office.client.get(url).context["form"].fields["warehouse"]
    assert list(field.queryset) == [grain]
    assert field.initial == grain.pk
    assert office.client.post(url, _shipment_data(shipment)).status_code == 302
    shipment.refresh_from_db()
    assert shipment.receipt.warehouse == grain


def test_shipment_stays_a_draft_when_no_active_warehouse_takes_wheat(office):
    Warehouse.objects.create(code="gp", name="Готовая продукция", kind=Warehouse.Kind.FINISHED)
    Warehouse.objects.filter(pk=office.raw.pk).update(active=False)
    shipment = _wheat_shipment(office)
    url = reverse("shipment_detail", args=[shipment.pk])
    response = office.client.post(url, _shipment_data(shipment, quantity="68000"))
    assert "Нет активного склада" in response.content.decode()
    shipment.refresh_from_db()
    assert shipment.quantity == Decimal("70000")
    assert shipment.status == Shipment.Status.DRAFT and not shipment.receipt_id
    assert stock_qty(office.wheat)[0] == 0


def test_shipment_reposting_does_not_move_stock_from_a_disabled_warehouse(office):
    shipment = post_shipment(_wheat_shipment(office))
    receipt_id = shipment.receipt_id
    Warehouse.objects.create(code="grain", name="Элеватор", category=office.wheat.category)
    Warehouse.objects.filter(pk=office.raw.pk).update(active=False)
    url = reverse("shipment_detail", args=[shipment.pk])
    response = office.client.post(url, _shipment_data(shipment, quantity="68000"))
    assert response.status_code == 200 and response.context["form"].errors
    shipment.refresh_from_db()
    assert shipment.receipt_id == receipt_id
    assert stock_qty(office.wheat, office.raw.locations.get())[0] == Decimal("70000")
    assert party_amount(office.grain_supplier, "payable", "we_owe", "RUB") == Decimal("1330000")


def test_shipment_status_accepts_a_selected_warehouse(office):
    other = Warehouse.objects.create(code="second", name="Второй склад")
    shipment = _wheat_shipment(office)
    url = reverse("shipment_status", args=[shipment.pk])
    response = office.client.post(url, {"action": "post", "warehouse": other.pk})
    assert response.status_code == 302
    shipment.refresh_from_db()
    assert shipment.receipt.warehouse == other


def test_posted_shipment_changes_weight_in_its_form_and_deletes(office):
    shipment = _wheat_shipment(office)
    post_shipment(shipment)
    # A new dedicated warehouse must not redirect an existing receipt on repost.
    Warehouse.objects.create(code="grain", name="Элеватор", category=office.wheat.category)
    c = office.client
    listing = c.get(reverse("shipment_list")).content.decode()
    assert f'data-href="{reverse("shipment_detail", args=[shipment.pk])}"' in listing
    page = c.get(reverse("shipment_detail", args=[shipment.pk])).content.decode()
    assert 'id="shipment-form"' in page
    assert office.raw.name in page
    response = c.post(reverse("shipment_detail", args=[shipment.pk]), _shipment_data(shipment, quantity="67550"))
    assert response.status_code == 302
    shipment.refresh_from_db()
    assert shipment.status == Shipment.Status.POSTED
    assert shipment.receipt.warehouse == office.raw
    assert stock_qty(office.wheat, office.raw.locations.get())[0] == Decimal("67550")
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


def _incoming(o, **overrides):
    return {
        "supplier": o.supplier.pk, "invoice_number": "АС-15", "currency": "KGS", "effective_date": DAY.isoformat(),
        "warehouse": "", "action": "post", "lines-TOTAL_FORMS": "1", "lines-INITIAL_FORMS": "0",
        "lines-0-product": o.sack.pk, "lines-0-quantity": "10", "lines-0-price": "12,50",
        **overrides,
    }


def test_order_receives_whole_empty_sacks_on_raw_side(office):
    Warehouse.objects.create(code="fg2", name="Готовая продукция", kind=Warehouse.Kind.FINISHED)
    order = _sack_order(office)
    url = reverse("receipt_create")
    data = dict(order=order.pk, purchase_line=order.lines.get().pk, warehouse="", action="post",
                effective_date=DAY.isoformat(), quantity="12.5")
    assert office.client.post(url, data).status_code == 200
    assert not GoodsReceipt.objects.exists()
    data["quantity"] = "12"
    assert office.client.post(url, data).status_code == 302
    receipt = GoodsReceipt.objects.get()
    assert receipt.warehouse == office.raw
    assert receipt.lines.get().purchase_line == order.lines.get()
    assert stock_qty(office.sack, office.raw.locations.get())[0] == 12


def test_group_invoice_preview_multiple_products_and_duplicate(office):
    o = office
    o.supplier.is_group = True
    o.supplier.save()
    extra = Product.objects.create(sku="SACK25", name="Мешок 25 кг", category=o.sack.category, unit="PCS")
    url = reverse("incoming_invoice")
    page = o.client.get(url).content.decode()
    assert "предприятие группы" in page and "Мешок 25 кг" in page
    assert o.wheat.name not in page
    data = _incoming(o, **{"lines-TOTAL_FORMS": "2", "lines-1-product": extra.pk, "lines-1-quantity": "3",
                           "lines-1-price": "1.2350"})
    preview = o.client.post(url, {**data, "action": "preview"})
    assert preview.context["total"] == Decimal("128.71")
    assert not GoodsReceipt.objects.exists()
    response = o.client.post(url, data, follow=True)
    receipt = GoodsReceipt.objects.get()
    assert receipt.invoice_number in response.content.decode()
    assert receipt.invoice_number in o.client.get(reverse("receipt_list"), {"q": "АС-15"}).content.decode()
    assert receipt.lines.count() == 2
    assert not receipt.lines.filter(purchase_line__isnull=False).exists()
    assert stock_qty(o.sack)[0] == 10 and stock_qty(extra)[0] == 3
    assert party_amount(o.supplier, "payable", "we_owe", "KGS") == Decimal("128.71")
    duplicate = o.client.post(url, {**data, "invoice_number": "  ас-15 "})
    assert "уже есть" in duplicate.content.decode()
    assert GoodsReceipt.objects.count() == 1
    assert stock_qty(o.sack)[0] == 10


@pytest.mark.parametrize("error", ["grain", "mixed", "wrong_store", "fractional", "overflow", "ambiguous", "empty"])
def test_invoice_rejects_all_lines_if_one_is_invalid(office, error):
    o = office
    data = _incoming(o)
    if error == "grain":
        data["lines-0-product"] = o.wheat.pk
    elif error == "mixed":
        data.update({"lines-TOTAL_FORMS": "2", "lines-1-product": o.flour.pk, "lines-1-quantity": "1",
                     "lines-1-price": "10"})
    elif error == "wrong_store":
        data["warehouse"] = o.finished.pk
    elif error == "fractional":
        data["lines-0-quantity"] = "1.5"
    elif error == "overflow":
        data.update({"lines-0-quantity": "999999999999999", "lines-0-price": "99999999999999"})
    elif error == "ambiguous":
        Warehouse.objects.create(code="raw2", name="Второй", kind=Warehouse.Kind.RAW)
    else:
        data["lines-0-DELETE"] = "on"
    response = o.client.post(reverse("incoming_invoice"), data)
    assert response.status_code == 200
    assert not GoodsReceipt.objects.exists()
    assert stock_qty(o.sack)[0] == 0
    assert party_amount(o.supplier, "payable", "we_owe", "KGS") == 0


def test_invoice_correction_keeps_original_warehouse_number_and_payment(office):
    o = office
    assert o.client.post(reverse("incoming_invoice"), _incoming(o)).status_code == 302
    receipt = GoodsReceipt.objects.get()
    number = receipt.document.number
    other = Warehouse.objects.create(code="sacks", name="Тара", category=o.sack.category)
    payment = record_money(operation=CashOperation.objects.get(code="pay-supplier"), account=o.cash, amount="100",
                           effective_date=DAY, party=o.supplier)
    assert party_amount(o.supplier, "payable", "we_owe", "KGS") == 25
    response = o.client.post(reverse("receipt_delete", args=[receipt.pk]), follow=True)
    assert payment.document.number in response.content.decode()
    assert GoodsReceipt.objects.filter(pk=receipt.pk).exists()
    url = reverse("incoming_edit", args=[receipt.pk])
    assert number in o.client.get(url).content.decode()
    data = _incoming(o, **{"lines-INITIAL_FORMS": "1", "lines-0-quantity": "12", "warehouse": o.raw.pk})
    assert o.client.post(url, data).status_code == 302
    receipt.refresh_from_db()
    assert receipt.document.number == number
    assert stock_qty(o.sack, o.raw.locations.get())[0] == 12
    assert stock_qty(o.sack, other.locations.get())[0] == 0
    assert party_amount(o.supplier, "payable", "we_owe", "KGS") == 50
    assert party_amount(o.supplier, "payable", "they_owe", "KGS") == 0
    assert receipt.document.allocations.get().they_owe.document_id == payment.document_id


def test_invoice_specific_payment_and_supplier_advance(office):
    o = office
    record_money(operation=CashOperation.objects.get(code="pay-supplier"), account=o.cash, amount="25",
                 effective_date=DAY, party=o.supplier)
    assert o.client.post(reverse("incoming_invoice"), _incoming(o)).status_code == 302
    receipt = GoodsReceipt.objects.get()
    assert party_amount(o.supplier, "payable", "we_owe", "KGS") == 100
    assert party_amount(o.supplier, "payable", "they_owe", "KGS") == 0
    item = receipt.document.open_items.get()
    url = reverse("payment_create")
    data = {"supplier": o.supplier.pk, "account": o.cash.pk}
    field = f"alloc-item-{item.pk}"
    page = o.client.get(url, data).content.decode()
    assert field in page and receipt.invoice_number in page
    response = o.client.post(url, {**data, field: "100", "amount": "100", "action": "post",
                                   "effective_date": DAY.isoformat()}, follow=True)
    assert response.redirect_chain
    assert party_amount(o.supplier, "payable", "we_owe", "KGS") == 0
    assert stock_qty(o.sack)[0] == 10


def test_invoice_resale_product_and_delete(office):
    from apps.ui.selling import _catalog

    o = office
    store = Warehouse.objects.create(code="resale", name="На продажу", kind=Warehouse.Kind.FINISHED)
    category = ProductCategory.objects.create(code="OIL", name="Масло", kind="RAW")
    data = dict(sku="OIL", name="Масло", category=category.pk, unit="PCS", receipt_warehouse=store.pk,
                for_resale="on", active="on")
    assert o.client.post(reverse("product_create"), data).status_code == 302
    oil = Product.objects.get(sku="OIL")
    assert oil in _catalog().products and o.sack not in _catalog().products
    data = _incoming(o, **{"lines-0-product": oil.pk})
    assert o.client.post(reverse("incoming_invoice"), data).status_code == 302
    receipt = GoodsReceipt.objects.get()
    assert receipt.warehouse == store
    assert stock_qty(oil, store.locations.get())[0] == 10
    assert o.client.post(reverse("receipt_delete", args=[receipt.pk])).status_code == 302
    assert not GoodsReceipt.objects.exists()
    assert stock_qty(oil)[0] == 0
    assert party_amount(o.supplier, "payable", "we_owe", "KGS") == 0


def test_cancel_invoice_keeps_history_and_allows_replacement(office):
    o = office
    url = reverse("incoming_invoice")
    assert o.client.post(url, _incoming(o)).status_code == 302
    receipt = GoodsReceipt.objects.get()
    o.client.post(reverse("receipt_reverse", args=[receipt.pk]), {"note": "Ошибка", "effective_date": DAY.isoformat()})
    assert receipt.document.reversal.note == "Ошибка"
    assert stock_qty(o.sack)[0] == 0
    assert party_amount(o.supplier, "payable", "we_owe", "KGS") == 0
    assert o.client.get(reverse("incoming_edit", args=[receipt.pk])).status_code == 404
    assert o.client.post(url, _incoming(o)).status_code == 302
    assert stock_qty(o.sack)[0] == 10


def test_cashier_cannot_see_invoice_prices_or_change_it(office):
    from django.contrib.auth.models import Group

    o = office
    url = reverse("incoming_invoice")
    assert o.client.post(url, _incoming(o)).status_code == 302
    receipt = GoodsReceipt.objects.get()
    user = User.objects.create_user("cash")
    user.groups.add(Group.objects.get_or_create(name="cashier")[0])
    o.client.force_login(user)
    detail = o.client.get(reverse("receipt_detail", args=[receipt.pk]))
    assert o.sack.name in detail.content.decode()
    assert "<th class=\"text-right\">Цена" not in detail.content.decode()
    assert detail.context["payable"] is None
    assert o.client.post(url, _incoming(o)).status_code == 403
    for name in ("incoming_edit", "receipt_delete", "receipt_reverse"):
        assert o.client.post(reverse(name, args=[receipt.pk]), {"note": "Ошибка"}).status_code == 403
    assert stock_qty(o.sack)[0] == 10


def test_consumed_invoice_cannot_be_removed_by_editing(office):
    o = office
    data = _incoming(o, **{"lines-0-product": o.flour.pk})
    assert o.client.post(reverse("incoming_invoice"), data).status_code == 302
    receipt = GoodsReceipt.objects.get()
    sell_and_ship(customer=o.customer, effective_date=date(2026, 11, 21),
                  lines=[{"product": o.flour, "count": "110", "price": "2000"}])
    data.update({"lines-INITIAL_FORMS": "1", "lines-0-quantity": "1", "warehouse": o.finished.pk})
    result = o.client.post(reverse("incoming_edit", args=[receipt.pk]), data)
    assert result.status_code == 200 and result.context["form"].non_field_errors()
    assert receipt.lines.get().quantity == 10
    assert stock_qty(o.flour)[0] == 0
    assert party_amount(o.supplier, "payable", "we_owe", "KGS") == 125


def test_disabled_product_destination_blocks_fallback_to_raw(office):
    o = office
    o.sack.receipt_warehouse = Warehouse.objects.create(code="old", name="Закрытый склад", active=False)
    o.sack.save()
    response = o.client.post(reverse("incoming_invoice"), _incoming(o))
    assert "warehouse" in response.context["form"].errors
    assert not GoodsReceipt.objects.exists()


def test_invoice_mixed_units_currency_and_explicit_warehouse(office):
    o = office
    second = Warehouse.objects.create(code="r2", name="Второй склад", kind=Warehouse.Kind.RAW)
    material = Product.objects.create(sku="L", name="Масло наливное", unit="L",
                                      category=ProductCategory.objects.create(code="LIQUID", name="Жидкости", kind="RAW"))
    record_money(operation=CashOperation.objects.get(code="pay-supplier"), account=o.cash, amount="25",
                 effective_date=DAY, party=o.supplier)
    data = _incoming(o, currency="RUB", warehouse=second.pk,
                     **{"lines-TOTAL_FORMS": "2", "lines-1-product": material.pk,
                        "lines-1-quantity": "2,5", "lines-1-price": "20"})
    assert o.client.post(reverse("incoming_invoice"), data).status_code == 302
    assert stock_qty(material, second.locations.get())[0] == Decimal("2.5")
    assert stock_qty(o.sack, second.locations.get())[0] == 10
    assert party_amount(o.supplier, "payable", "we_owe", "RUB") == 175
    assert party_amount(o.supplier, "payable", "they_owe", "KGS") == 25
    receipt = o.client.get(reverse("receipt_list")).context["page"].object_list[0]
    assert " · " in receipt.accepted_text


def test_invoice_removing_a_row_recalculates_stock_and_debt(office):
    o = office
    second = Product.objects.create(sku="OTHER", name="Мешок 10 кг", category=o.sack.category, unit="PCS")
    data = _incoming(o, **{"lines-TOTAL_FORMS": "2", "lines-1-product": second.pk,
                           "lines-1-quantity": "3", "lines-1-price": "5"})
    assert o.client.post(reverse("incoming_invoice"), data).status_code == 302
    receipt = GoodsReceipt.objects.get()
    data.update({"lines-INITIAL_FORMS": "2", "lines-0-DELETE": "on", "warehouse": o.raw.pk})
    assert o.client.post(reverse("incoming_edit", args=[receipt.pk]), data).status_code == 302
    assert receipt.lines.get().product_id == second.pk
    assert stock_qty(o.sack)[0] == 0 and stock_qty(second)[0] == 3
    assert party_amount(o.supplier, "payable", "we_owe", "KGS") == 15
