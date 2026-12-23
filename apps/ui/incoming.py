"""Supplier delivery notes received without a purchase order."""
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.forms import formset_factory
from django.shortcuts import get_object_or_404, redirect, render

from apps.core.models import Currency, Party
from apps.core.quantities import line_amount
from apps.inventory.checks import ensure_whole
from apps.inventory.invoices import invoice_stores, record_invoice
from apps.inventory.models import GoodsReceipt, Product, Warehouse
from apps.inventory.services import receipt_warehouse_ids
from apps.ui.fields import StyledForm, date_field, price_field, qty_field
from apps.ui.formatting import unit_label
from apps.ui.http import erp_page, error_text


class InvoiceForm(StyledForm):
    supplier = forms.ModelChoiceField(label="Поставщик", queryset=Party.objects.none())
    invoice_number = forms.CharField(label="Номер накладной поставщика", max_length=64)
    effective_date = date_field("Дата приёмки")
    currency = forms.ChoiceField(label="Валюта", choices=Currency.choices, initial=Currency.KGS)
    warehouse = forms.ModelChoiceField(label="Склад приёмки", queryset=Warehouse.objects.none(), required=False)
    note = forms.CharField(label="Комментарий", required=False, max_length=1000)

    def __init__(self, *args, previous=None, **kwargs):
        super().__init__(*args, **kwargs)
        supplier = self.fields["supplier"]
        supplier.queryset = Party.objects.filter(active=True, is_supplier=True).order_by("name")
        supplier.label_from_instance = lambda p: f"{p.name} · предприятие группы" if p.is_group else p.name
        supplier.disabled = previous is not None
        self.fields["warehouse"].queryset = Warehouse.objects.filter(active=True).order_by("name")
        self.fields["warehouse"].empty_label = "По товарам накладной"


class InvoiceLineForm(StyledForm):
    product = forms.ModelChoiceField(label="Товар", queryset=Product.objects.none())
    quantity = qty_field("Количество")
    price = price_field("Цена за единицу")

    def __init__(self, *args, products, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["product"].queryset = products
        self.fields["product"].label_from_instance = lambda p: f"{p.name} · {p.sku}"

    def clean(self):
        data = super().clean()
        product, qty, price = data.get("product"), data.get("quantity"), data.get("price")
        if product and qty:
            try:
                ensure_whole(product, qty)
            except ValidationError as exc:
                self.add_error("quantity", exc)
            if product.unit == Product.Unit.KG and product.package_kg and qty % product.package_kg:
                self.add_error("quantity", f"Укажите вес, кратный массе мешка ({product.package_kg} кг).")
        if qty and price:
            if qty * price >= Decimal("10000000000000000"):
                self.add_error("price", "Сумма строки слишком велика. Проверьте цену и количество.")
            elif not line_amount(qty, price):
                self.add_error("price", "Сумма строки меньше 0,01.")
        return data


InvoiceLines = formset_factory(InvoiceLineForm, min_num=1, validate_min=True, extra=0, can_delete=True)


@erp_page
def incoming_invoice(request, pk=None):
    previous = None
    initial, rows = {}, []
    if pk is not None:
        previous = get_object_or_404(GoodsReceipt.objects.select_related("document"), pk=pk,
                                     invoice_currency__in=Currency.values, document__reversal__isnull=True)
        initial = dict(supplier=previous.supplier_id, invoice_number=previous.invoice_number,
                       effective_date=previous.document.effective_date, currency=previous.invoice_currency,
                       warehouse=previous.warehouse_id, note=previous.document.note)
        rows = [dict(product=r.product_id, quantity=r.quantity, price=r.invoice_price)
                for r in previous.lines.order_by("pk")]
    products = Product.objects.filter(active=True).exclude(kind=Product.Kind.GRAIN).order_by("name", "pk")
    stores = list(Warehouse.objects.filter(active=True).order_by("name", "pk"))
    options = {str(p.pk): {"unit": unit_label(p.unit), "stores": receipt_warehouse_ids(p, stores)} for p in products}
    for row in rows:
        entry = options.get(str(row["product"]))
        if entry and previous.warehouse_id not in entry["stores"]:
            entry["stores"].append(previous.warehouse_id)
    data = request.POST if request.method == "POST" else None
    form = InvoiceForm(data, initial=initial, previous=previous)
    lines = InvoiceLines(data, initial=rows, prefix="lines", form_kwargs={"products": products})
    total = None
    if data is not None and form.is_valid() and lines.is_valid():
        items = [row for row in lines.cleaned_data if row and not row.get("DELETE")]
        candidates = invoice_stores([row["product"] for row in items], stores, previous)
        store = form.cleaned_data["warehouse"]
        total = sum((line_amount(row["quantity"], row["price"]) for row in items), Decimal("0"))
        if total >= Decimal("10000000000000000"):
            form.add_error(None, "Сумма накладной слишком велика. Проверьте цены и количество.")
        elif not candidates:
            form.add_error("warehouse", "Нет общего склада. Проверьте склад в карточке каждого товара.")
        elif (store and store not in candidates) or (not store and len(candidates) > 1):
            form.add_error("warehouse", "Выберите склад для всех строк накладной.")
        elif data.get("action") == "post":
            try:
                receipt = record_invoice(**form.cleaned_data, lines=items, actor=request.user, previous=previous)
            except ValidationError as exc:
                form.add_error(None, error_text(exc))
            else:
                messages.success(request, f"Накладная №{receipt.invoice_number} проведена. Товар принят, авансы учтены.")
                return redirect("receipt_detail", receipt.pk)
    return render(request, "ui/incoming_invoice.html", {
        "form": form, "lines": lines, "products_info": options, "previous": previous, "total": total,
    })
