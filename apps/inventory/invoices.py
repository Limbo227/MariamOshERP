"""Purchases received against a supplier's delivery note, without a purchase order."""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.core.models import Currency, Document, Party
from apps.core.posting import unpost_document
from apps.core.quantities import line_amount
from apps.core.services import commercial_lines, draft_document, post_document, require_active
from apps.finance.models import OpenItem
from apps.finance.services import add_open_item, apply_supplier_advances
from apps.inventory.models import GoodsReceipt, Product, ReceiptLine, Warehouse
from apps.inventory.services import (
    add_stock,
    lock_positions,
    receipt_warehouse_ids,
    resolve_location,
)


def invoice_stores(products, warehouses, previous=None):
    """One receipt goes to one warehouse. A new default must not move an old receipt."""
    allowed = {w.pk for w in warehouses if w.active}
    old_products = set(previous.lines.values_list("product_id", flat=True)) if previous else set()
    for product in products:
        stores = set(receipt_warehouse_ids(product, warehouses))
        if product.pk in old_products:
            stores.add(previous.warehouse_id)
        allowed.intersection_update(stores)
    return [w for w in warehouses if w.pk in allowed]


@transaction.atomic
def post_invoice(receipt):
    """Called inside the locked receipt transaction, also for reposts."""
    document = Document.objects.select_for_update().get(pk=receipt.document_id)
    if document.state != Document.State.DRAFT or document.stock_moves.exists() or document.open_items.exists():
        raise ValidationError("Накладная уже проведена.")
    receipt.document = document
    receipt.clean()
    require_active(receipt.supplier)
    require_active(receipt.warehouse)
    lines = list(receipt.lines.select_related("product", "location__warehouse"))
    if not lines or not receipt.invoice_number or receipt.invoice_currency not in Currency.values:
        raise ValidationError("Проверьте номер накладной, валюту и товары.")
    lock_positions((line.location_id, line.product_id) for line in lines)
    total = Decimal("0")
    for line in lines:
        require_active(line.product)
        if line.product.kind == Product.Kind.GRAIN:
            raise ValidationError("Зерно принимается через поставку по спецификации.")
        require_active(line.location)
        line.clean()
        amount = line_amount(line.quantity, line.invoice_price)
        if amount <= 0:
            raise ValidationError(f"«{line.product}» — сумма строки должна быть не меньше 0,01.")
        total += amount
        add_stock(document, line.product, line.location, line.quantity, line.bags)
    add_open_item(
        document, receipt.supplier, OpenItem.Side.WE_OWE, OpenItem.Lane.PAYABLE, total,
        f"Приходная накладная №{receipt.invoice_number} ({document.number})", currency=receipt.invoice_currency,
    )
    apply_supplier_advances(document, receipt.supplier, receipt.invoice_currency)
    post_document(document, snapshot={
        "invoice": receipt.invoice_number, "supplier": receipt.supplier_id, "warehouse": receipt.warehouse.code,
        "amount": total, "currency": receipt.invoice_currency,
        "lines": [{"product": row.product.sku, "quantity": row.quantity, "price": row.invoice_price} for row in lines],
    })
    return receipt


@transaction.atomic
def record_invoice(*, supplier, invoice_number, currency, effective_date, lines, warehouse=None,
                   note="", actor=None, previous=None):
    """Create or correct one receipt. Serialize duplicate checks by supplier."""
    supplier = Party.objects.select_for_update().get(pk=supplier.pk)
    require_active(supplier)
    if not supplier.is_supplier:
        raise ValidationError("Выберите контрагента с отметкой «Поставщик».")
    invoice_number = invoice_number.strip()
    if not invoice_number or currency not in Currency.values:
        raise ValidationError("Укажите номер и валюту накладной.")
    if previous:
        previous = GoodsReceipt.objects.select_for_update().get(pk=previous.pk)
        if not previous.invoice_currency or previous.supplier_id != supplier.pk:
            raise ValidationError("Поставщик накладной не меняется.")
    duplicate = GoodsReceipt.objects.filter(
        supplier=supplier, invoice_currency__in=Currency.values,
        document__effective_date__year=effective_date.year, document__reversal__isnull=True,
    )
    if previous:
        duplicate = duplicate.exclude(pk=previous.pk)
    # Database collations such as C do not fold Cyrillic in iexact.
    key = invoice_number.casefold()
    if any(number.casefold() == key for number in duplicate.values_list("invoice_number", flat=True).iterator()):
        raise ValidationError("Накладная этого поставщика с таким номером уже есть в этом году.")
    prepared = commercial_lines(lines)
    products = [row[0] for row in prepared]
    if any(p.kind == Product.Kind.GRAIN for p in products):
        raise ValidationError("Зерно принимается через поставку по спецификации.")
    stores = invoice_stores(products, list(Warehouse.objects.filter(active=True)), previous)
    if not stores:
        raise ValidationError("Для этих товаров нет общего склада. Проверьте настройки или разделите накладную по складам.")
    if previous and warehouse is None:
        warehouse = previous.warehouse
    if warehouse is None and len(stores) == 1:
        warehouse = stores[0]
    if warehouse not in stores:
        raise ValidationError("Выберите подходящий склад приёмки.")
    location = resolve_location(warehouse)
    if previous:
        document = previous.document
        unpost_document(document, actor=actor, detail="Исправление приходной накладной.")
        document.refresh_from_db()
        document.effective_date = effective_date
        document.note = note
        document.save(update_fields=["effective_date", "note"])
        previous.lines.all().delete()
        GoodsReceipt.objects.filter(pk=previous.pk).update(
            invoice_number=invoice_number, invoice_currency=currency, warehouse=warehouse
        )
        receipt = GoodsReceipt.objects.select_related("document", "warehouse", "supplier").get(pk=previous.pk)
    else:
        document = draft_document(Document.Kind.RECEIPT, effective_date, note, actor)
        receipt = GoodsReceipt.objects.create(
            document=document, warehouse=warehouse, supplier=supplier,
            invoice_number=invoice_number, invoice_currency=currency,
        )
    for product, quantity, price, _, _amount in prepared:
        bags = None
        if product.unit == Product.Unit.KG and product.package_kg:
            if quantity % product.package_kg:
                raise ValidationError(f"«{product}» — вес должен быть кратен массе мешка.")
            bags = int(quantity / product.package_kg)
        ReceiptLine.objects.create(receipt=receipt, product=product, location=location,
                                   quantity=quantity, invoice_price=price, bags=bags)
    return post_invoice(receipt)
