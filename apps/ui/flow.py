from decimal import Decimal

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.core.models import Document, Party
from apps.core.quantities import line_amount
from apps.core.services import reverse_document
from apps.finance.models import OpenItem
from apps.finance.queries import item_remaining
from apps.inventory.checks import ensure_whole
from apps.inventory.models import GoodsReceipt, Product, ReceiptLine, StorageLocation, Warehouse
from apps.inventory.services import (
    receipt_warehouse_ids,
    receipt_warehouses,
    record_receipt,
    update_receipt,
)
from apps.procurement.models import PurchaseOrder, RailwayStation, Shipment
from apps.procurement.services import (
    change_shipment,
    declare_wagons,
    post_shipment,
    record_shipment,
    remove_shipment,
    specification_line,
    unpost_shipment,
    update_shipment,
)
from apps.quality.services import wagon_states
from apps.ui.access import has_right
from apps.ui.fields import LooseDecimalField, StyledForm, date_field, parse_day, qty_field
from apps.ui.figures import fill_percent, order_figures
from apps.ui.formatting import format_money, format_qty, unit_label
from apps.ui.http import (
    cancel_request,
    erp_page,
    error_text,
    forbidden,
    pager,
    show_cancelled,
    without_cancelled,
)
from apps.ui.roles import PURCHASE_PRICES
from apps.ui.sections import page_allowed


class ShipmentForm(StyledForm):
    order = forms.ModelChoiceField(label="Спецификация", queryset=PurchaseOrder.objects.none())
    departure_station = forms.ModelChoiceField(label="Станция отправления", queryset=RailwayStation.objects.none())
    destination_station = forms.ModelChoiceField(
        label="Станция назначения", queryset=RailwayStation.objects.none(), required=False
    )
    quantity = qty_field("Вес нетто, кг")
    wagon_count = forms.IntegerField(label="Число вагонов", min_value=1, initial=1)
    departure_date = date_field("Дата отправления", required=False)
    wagon_number = forms.CharField(label="Номер вагона", required=False)
    arrival_date = date_field("Дата приёмки", required=False)
    warehouse = forms.ModelChoiceField(
        label="Склад приёмки",
        queryset=Warehouse.objects.none(),
        required=False,
        error_messages={"invalid_choice": "Выберите действующий склад для товара этой спецификации."},
    )
    declaration = forms.CharField(label="Номер декларации (ГТД)", required=False, max_length=60)
    notes = forms.CharField(label="Заметка", required=False, widget=forms.Textarea)

    def __init__(self, *args, fixed_order=None, current=None, **kwargs):
        super().__init__(*args, **kwargs)
        orders = PurchaseOrder.objects.select_related("document", "supplier", "contract").order_by(
            "-document__effective_date", "-pk"
        )
        # Shipments carry wheat by contract specification; open specifications only, plus the current one.
        open_specs = Q(contract__isnull=False, operational_status=PurchaseOrder.OperationalStatus.IN_PROGRESS)
        orders = orders.filter(open_specs | Q(pk=current.order_id)) if current is not None else orders.filter(open_specs)
        if current is None or current.status != Shipment.Status.DRAFT:
            del self.fields["warehouse"]
        elif not self.is_bound:
            self._set_warehouses(current.order)
        if fixed_order is not None:
            orders = PurchaseOrder.objects.select_related("document", "supplier", "contract")
            orders = orders.filter(pk=fixed_order.pk)
            self.fields["order"].initial = fixed_order.pk
        self.fields["order"].queryset = orders
        self.fields["order"].label_from_instance = _order_label
        stations = RailwayStation.objects.filter(active=True).order_by("name")
        self.fields["departure_station"].queryset = stations
        self.fields["destination_station"].queryset = stations
        own = settings.ERP_DEFAULT_STATION
        self.fields["destination_station"].help_text = (
            f"Подставляется последняя использованная, иначе станция предприятия — {own}."
            if own
            else "Подставляется последняя использованная."
        )
        if not self.initial.get("destination_station"):
            self.fields["destination_station"].initial = _usual_destination()
        self.fields["wagon_number"].help_text = (
            "Если вагон один. Для нескольких вагонов номера и вес каждого вводятся в карточке поставки."
        )

    _multiple_warehouses = False

    def _set_warehouses(self, order):
        field = self.fields["warehouse"]
        lines = list(order.lines.all())
        if len(lines) != 1:
            field.help_text = "Провести можно только спецификацию с одним товаром."
            return
        field.queryset = receipt_warehouses(lines[0].product)
        choices = list(field.queryset[:2])
        if len(choices) == 1:
            field.initial = choices[0].pk
            field.empty_label = None
        elif choices:
            field.help_text = "Выберите склад перед проведением. В черновике выбор не сохраняется."
            self._multiple_warehouses = True
        else:
            field.help_text = "Нет активного склада для этого товара. Проверьте склад в карточке товара и справочник складов."

    def clean_order(self):
        order = self.cleaned_data["order"]
        if "warehouse" in self.fields:
            # The specification can change in the same submission as the posting.
            self._set_warehouses(order)
        return order

    def clean_warehouse(self):
        warehouse = self.cleaned_data["warehouse"]
        if self._multiple_warehouses and not warehouse and self.data.get("action") == "post":
            raise forms.ValidationError("Выберите склад приёмки.")
        return warehouse

    def clean(self):
        cleaned = super().clean()
        order = cleaned.get("order")
        if order is not None and order.operational_status == PurchaseOrder.OperationalStatus.COMPLETED:
            self.add_error("order", "Спецификация выполнена. Верните её в работу, чтобы добавить поставку.")
        return cleaned


class ShipmentStatusForm(StyledForm):
    arrival_date = date_field("Дата приёмки", required=False)
    notes = forms.CharField(label="Заметка", required=False, widget=forms.Textarea)

    def __init__(self, *args, shipment, **kwargs):
        super().__init__(*args, **kwargs)
        if shipment.arrival_date:
            self.fields["arrival_date"].initial = shipment.arrival_date
        self.fields["notes"].initial = shipment.notes


class ReceiptForm(StyledForm):
    purchase_line = forms.ModelChoiceField(label="Строка закупки", queryset=PurchaseOrder.objects.none())
    warehouse = forms.ModelChoiceField(label="Склад", queryset=Warehouse.objects.none())
    location = forms.ModelChoiceField(
        label="Место хранения", queryset=StorageLocation.objects.none(), required=False
    )
    quantity = qty_field("Фактически принято")
    bags = forms.IntegerField(label="Мешки", required=False, min_value=1)
    effective_date = date_field("Дата приёмки")
    note = forms.CharField(label="Комментарий", required=False, widget=forms.Textarea)

    def __init__(self, *args, order, **kwargs):
        self.order = order
        super().__init__(*args, **kwargs)
        lines = list(order.lines.select_related("product"))
        self.fields["purchase_line"].queryset = order.lines.select_related("product")
        self.fields["purchase_line"].label = "Товар"
        self.fields["purchase_line"].label_from_instance = (
            lambda line: f"{line.product.name}, заказано {format_qty(line.quantity)} {unit_label(line.product.unit)}"
        )
        warehouses = list(Warehouse.objects.filter(active=True).order_by("name", "pk"))
        self.store_options = {
            str(line.pk): {"stores": receipt_warehouse_ids(line.product, warehouses), "unit": unit_label(line.product.unit)}
            for line in lines
        }
        if len(lines) == 1:
            self.fields["purchase_line"].initial = lines[0].pk
        selected = self["purchase_line"].value()
        options = self.store_options.get(str(selected))
        store = self.fields["warehouse"]
        store.required = False
        store.queryset = Warehouse.objects.filter(active=True).order_by("name", "pk")
        if options:
            self.fields["quantity"].label = f"Фактически принято, {options['unit']}"
            if len(lines) == 1:
                store.queryset = store.queryset.filter(pk__in=options["stores"])
            if len(options["stores"]) == 1:
                store.initial = options["stores"][0]
            elif not options["stores"] and len(lines) == 1:
                store.help_text = "Нет подходящего активного склада. Проверьте назначение склада и карточку товара."
        self.fields["location"].queryset = StorageLocation.objects.filter(active=True, warehouse__active=True).select_related(
            "warehouse"
        )
        self.fields["location"].widget = forms.HiddenInput()
        self.fields["bags"].widget = forms.HiddenInput()
        self.fields["effective_date"].initial = timezone.localdate()
        self.over_note = ""

    def clean(self):
        cleaned = super().clean()
        line = cleaned.get("purchase_line")
        warehouse = cleaned.get("warehouse")
        location = cleaned.get("location")
        quantity = cleaned.get("quantity")
        if self.order.operational_status == PurchaseOrder.OperationalStatus.COMPLETED:
            self.add_error(None, "Заказ выполнен. Верните его в работу, чтобы принять ещё товар.")
        if line and line.order_id != self.order.pk:
            self.add_error("purchase_line", "Строка не относится к выбранной закупке.")
        if line and "warehouse" not in self.errors:
            allowed = self.store_options[str(line.pk)]["stores"]
            if self.initial.get("warehouse"):
                # Keep the original store available on old documents regardless of new defaults.
                if not warehouse:
                    self.add_error("warehouse", "Укажите склад приёмки.")
            elif not warehouse and len(allowed) == 1:
                warehouse = cleaned["warehouse"] = self.fields["warehouse"].queryset.get(pk=allowed[0])
            elif not allowed:
                self.add_error("warehouse", "Нет подходящего активного склада для этого товара.")
            elif not warehouse or warehouse.pk not in allowed:
                self.add_error("warehouse", "Выберите подходящий склад для товара.")
        if location and warehouse and location.warehouse_id != warehouse.id:
            self.add_error("location", "Место хранения не относится к выбранному складу.")
        cleaned["bags"] = None
        if line and quantity is not None:
            product = line.product
            try:
                ensure_whole(product, quantity)
            except ValidationError as exc:
                self.add_error("quantity", exc)
            if product.unit == Product.Unit.KG and product.package_kg:
                bags = quantity / product.package_kg
                if bags != bags.to_integral_value():
                    self.add_error("quantity", f"Вес должен делиться на мешки по {format_qty(product.package_kg)} кг.")
                else:
                    cleaned["bags"] = int(bags)
        self.over_note = ""
        if line and quantity is not None and not self.errors:
            self.over_note = over_receipt_note(line, quantity)
        return cleaned


def _usual_destination():
    """Last destination used, otherwise the company's own station (config/companies.json)."""
    last = (
        Shipment.objects.filter(destination_station__active=True)
        .order_by("-pk")
        .values_list("destination_station_id", flat=True)
        .first()
    )
    if last:
        return last
    own = settings.ERP_DEFAULT_STATION
    if not own:
        return None
    return RailwayStation.objects.filter(active=True, name__iexact=own).values_list("pk", flat=True).first()


def _order_label(order):
    spec = ""
    if order.contract_id:
        spec = f", {order.contract.number} / {order.specification_number}"
    return f"{order.document.number} — {order.supplier.name}{spec}"


def _shipment_qs():
    return Shipment.objects.select_related(
        "order__document", "order__supplier", "order__contract", "departure_station", "destination_station"
    ).prefetch_related("wagons", "order__lines__product").order_by("-departure_date", "-pk")


@erp_page
def shipment_list(request):
    from apps.ui.http import remember_list

    remember_list(request, "shipments")
    qs = _shipment_qs()
    q = request.GET.get("q", "").strip()
    supplier = request.GET.get("supplier", "")
    contract = request.GET.get("contract", "")
    status = request.GET.get("status", "")
    date_from = parse_day(request.GET.get("date_from", ""))
    date_to = parse_day(request.GET.get("date_to", ""))
    if q:
        qs = qs.filter(
            Q(wagons__wagon_number__icontains=q)
            | Q(order__supplier__name__icontains=q)
            | Q(order__specification_number__icontains=q)
            | Q(order__contract__number__icontains=q)
            | Q(order__document__number__icontains=q)
        )
    if supplier:
        qs = qs.filter(order__supplier_id=supplier)
    if contract:
        qs = qs.filter(order__contract_id=contract)
    if status:
        qs = qs.filter(status=status)
    if date_from:
        qs = qs.filter(departure_date__gte=date_from)
    if date_to:
        qs = qs.filter(departure_date__lte=date_to)
    qs = qs.distinct()
    page, query = pager(request, qs)
    rows = list(page.object_list)
    figures = order_figures([shipment.order_id for shipment in rows])
    for shipment in rows:
        lines = list(shipment.order.lines.all())
        shipment.ui_line = lines[0] if lines else None
        fig = figures[shipment.order_id]
        shipment.ui_percent = fill_percent(fig["planned_qty"], fig["accepted_qty"])
    page.object_list = rows
    from apps.procurement.models import PurchaseContract

    return render(
        request,
        "ui/shipment_list.html",
        {
            "page": page,
            "query": query,
            "q": q,
            "supplier": supplier,
            "contract": contract,
            "status": status,
            "date_from": date_from,
            "date_to": date_to,
            "suppliers": Party.objects.filter(is_supplier=True).order_by("name"),
            "contracts": PurchaseContract.objects.select_related("supplier").order_by("number"),
            "statuses": Shipment.Status.choices,
        },
    )


@erp_page
def shipment_create(request):
    order_id = request.GET.get("order")
    order = PurchaseOrder.objects.filter(pk=order_id).select_related("document", "supplier").first() if order_id else None
    if order is not None and order.operational_status == PurchaseOrder.OperationalStatus.COMPLETED and request.method != "POST":
        messages.error(request, "Спецификация выполнена. Верните её в работу, чтобы добавить поставку.")
        return redirect("purchase_detail", order.pk)
    if request.method == "POST":
        form = ShipmentForm(request.POST)
        posted_id = request.POST.get("order")
        blocked = None
        if str(posted_id or "").isdigit():
            blocked = PurchaseOrder.objects.filter(
                pk=posted_id, operational_status=PurchaseOrder.OperationalStatus.COMPLETED
            ).first()
        if blocked is not None:
            messages.error(request, "Спецификация выполнена. Верните её в работу, чтобы добавить поставку.")
        elif form.is_valid():
            data = form.cleaned_data
            try:
                shipment = record_shipment(
                    order=data["order"],
                    quantity=data["quantity"],
                    departure_date=data.get("departure_date"),
                    wagon_number=data.get("wagon_number") or "",
                    arrival_date=data.get("arrival_date"),
                    notes=data.get("notes") or "",
                    declaration=data.get("declaration") or "",
                    departure_station=data["departure_station"],
                    destination_station=data.get("destination_station"),
                    wagon_count=data["wagon_count"],
                    actor=request.user,
                )
            except ValidationError as exc:
                form.add_error(None, error_text(exc))
            else:
                messages.success(request, "Черновик поставки сохранён. Склад и долг изменятся после проведения.")
                return redirect("shipment_detail", shipment.pk)
    else:
        initial = {"order": order.pk} if order else None
        form = ShipmentForm(initial=initial, fixed_order=order)
    return render(request, "ui/shipment_form.html", {"form": form, "order": order})


@erp_page
def shipment_edit(request, pk):
    """Old address of the edit form. The shipment page itself is the form now."""
    return redirect("shipment_detail", pk)


@erp_page
@require_POST
def shipment_delete(request, pk):
    shipment = get_object_or_404(Shipment, pk=pk)
    try:
        remove_shipment(shipment, actor=request.user)
    except ValidationError as exc:
        messages.error(request, error_text(exc))
        return redirect("shipment_detail", shipment.pk)
    messages.success(request, f"Поставка №{pk} удалена. Если она была проведена, склад и долг сняты.")
    return redirect("shipment_list")


def _shipment_form(shipment, data=None):
    initial = {
        "order": shipment.order_id,
        "departure_station": shipment.departure_station_id,
        "destination_station": shipment.destination_station_id,
        "quantity": shipment.quantity,
        "wagon_count": shipment.wagon_count,
        "departure_date": shipment.departure_date,
        "wagon_number": shipment.wagon_number,
        "arrival_date": shipment.arrival_date,
        "declaration": shipment.declaration,
        "notes": shipment.notes,
    }
    form = ShipmentForm(data, initial=initial, current=shipment)
    form.fields["wagon_number"].disabled = True
    form.fields["wagon_number"].help_text = "Номера и вес вагонов — в таблице «Вагоны» ниже."
    form.fields["arrival_date"].help_text = "Нужна, чтобы провести поставку."
    return form


@erp_page
def shipment_detail(request, pk):
    """The shipment opened from the journal: its form on top, wagons and expenses below (1C style)."""
    shipment = get_object_or_404(_shipment_qs(), pk=pk)
    form = _shipment_form(shipment, request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        action = request.POST.get("action") or "save"
        values = dict(
            order=data["order"],
            quantity=data["quantity"],
            wagon_count=data["wagon_count"],
            departure_date=data.get("departure_date"),
            arrival_date=data.get("arrival_date"),
            notes=data.get("notes") or "",
            declaration=data.get("declaration") or "",
            departure_station=data["departure_station"],
            destination_station=data.get("destination_station"),
        )
        try:
            with transaction.atomic():
                saved = change_shipment(shipment, actor=request.user, **values)
                if action == "post" and saved.status == Shipment.Status.DRAFT:
                    post_shipment(saved, warehouse=data.get("warehouse"), actor=request.user)
        except ValidationError as exc:
            form.add_error(None, error_text(exc))
        else:
            saved.refresh_from_db()
            if saved.status == Shipment.Status.POSTED:
                messages.success(request, f"Поставка №{pk} проведена: вес на складе, долг поставщику записан.")
            else:
                messages.success(request, f"Черновик поставки №{pk} сохранён. Склад и долг не менялись.")
            if action == "post":
                return redirect("shipment_list")
            return redirect("shipment_detail", pk)
    return _shipment_page(request, shipment, form=form)


def _shipment_page(request, shipment, *, wagon_rows=None, wagon_error="", form=None):
    order = shipment.order
    accepted = (
        ReceiptLine.objects.filter(purchase_line__order=order, receipt__document__reversal__isnull=True).aggregate(
            total=Sum("quantity")
        )["total"]
        or Decimal("0")
    )
    expenses = shipment.expenses.select_related("document", "account", "operation")
    lines = list(order.lines.all())
    line = lines[0] if lines else None
    if wagon_rows is None:
        wagon_rows = [
            {"wagon_number": w.wagon_number, "waybill": w.waybill, "weight_kg": format_qty(w.weight_kg)}
            for w in shipment.wagons.all()
        ]
    states = wagon_states(shipment)
    for row in wagon_rows:
        row["lab"] = states.get((row.get("wagon_number") or "").strip())
    blank = max(shipment.wagon_count - len(wagon_rows), 1 if wagon_rows else 2)
    posted = shipment.status == Shipment.Status.POSTED
    menu = [{"label": "Спецификация", "url": reverse("purchase_detail", args=[order.pk])}]
    if posted:
        menu.append(
            {
                "label": "Отменить проведение",
                "url": reverse("shipment_status", args=[shipment.pk]),
                "post": True,
                "action": "unpost",
                "confirm": "Отменить проведение? Склад и долг этой поставки снимутся, поставка станет черновиком.",
            }
        )
    menu.append(
        {
            "label": "Удалить",
            "url": reverse("shipment_delete", args=[shipment.pk]),
            "post": True,
            "danger": True,
            "confirm": "Удалить поставку? Если она проведена, вес уйдёт со склада и долг поставщику снимется.",
        }
    )
    return render(
        request,
        "ui/shipment_detail.html",
        {
            "shipment": shipment,
            "accepted": accepted,
            "expenses": expenses,
            "line": line,
            "wagons": wagon_rows,
            "wagon_error": wagon_error,
            "blank_rows": range(blank),
            "form": form or _shipment_form(shipment),
            "state": "posted" if posted else "draft",
            "doc_menu": menu,
        },
        status=400 if wagon_error else 200,
    )


@erp_page
@require_POST
def shipment_wagons(request, pk):
    shipment = get_object_or_404(_shipment_qs(), pk=pk)
    numbers = request.POST.getlist("wagon_number")
    weights = request.POST.getlist("weight_kg")
    waybills = request.POST.getlist("waybill") or [""] * len(numbers)
    typed = [
        {"wagon_number": number, "waybill": waybill, "weight_kg": weight}
        for number, waybill, weight in zip(numbers, waybills, weights)
        if (number or "").strip() or str(weight or "").strip()
    ]
    wagons = []
    weight_field = LooseDecimalField(max_digits=18, decimal_places=3, min_value=Decimal("0.001"))
    try:
        for number, waybill, weight in zip(numbers, waybills, weights):
            if not (number or "").strip() and not str(weight or "").strip():
                continue
            wagons.append({"wagon_number": number, "waybill": waybill, "weight_kg": weight_field.clean(weight)})
        if not wagons:
            raise ValidationError("Укажите номер вагона и вес.")
        declare_wagons(
            shipment,
            wagons,
            complete=request.POST.get("complete") == "1",
            actor=request.user,
        )
    except (ValidationError, forms.ValidationError) as exc:
        return _shipment_page(request, shipment, wagon_rows=typed, wagon_error=error_text(exc))
    else:
        if shipment.status == Shipment.Status.POSTED:
            messages.success(request, "Вагоны сохранены. Проведённый вес и долг не изменились.")
        else:
            messages.success(request, "Вагоны сохранены.")
    return redirect("shipment_detail", shipment.pk)


@erp_page
@require_POST
def shipment_status(request, pk):
    shipment = get_object_or_404(Shipment, pk=pk)
    action = request.POST.get("action") or ""
    try:
        if action == "unpost":
            unpost_shipment(shipment, actor=request.user)
            messages.success(request, "Выполнение отменено. Поставка снова черновик.")
        elif action == "post":
            warehouse = None
            if request.POST.get("warehouse"):
                product = specification_line(shipment.order).product
                warehouse = forms.ModelChoiceField(queryset=receipt_warehouses(product)).clean(request.POST["warehouse"])
            with transaction.atomic():
                if request.POST.get("arrival_date"):
                    update_shipment(
                        shipment,
                        arrival_date=request.POST.get("arrival_date"),
                        notes=request.POST.get("notes"),
                        actor=request.user,
                    )
                post_shipment(shipment, warehouse=warehouse, actor=request.user)
            messages.success(request, "Поставка проведена: товар на складе, долг поставщику создан.")
        else:
            messages.error(request, "Укажите проведение или отмену выполнения.")
    except ValidationError as exc:
        messages.error(request, error_text(exc))
    return redirect("shipment_detail", shipment.pk)


def _posted_orders():
    return PurchaseOrder.objects.select_related("document", "supplier", "contract").order_by(
        "-document__effective_date", "-pk"
    )


def over_receipt_note(line, quantity):
    """Warning only. Receiving more than ordered stays allowed until the operator marks the order done."""
    accepted = (
        ReceiptLine.objects.filter(
            purchase_line=line,
            receipt__document__state=Document.State.POSTED,
            receipt__document__reversal__isnull=True,
        ).aggregate(total=Sum("quantity"))["total"]
        or Decimal("0")
    )
    total = accepted + quantity
    if not line.quantity or total <= line.quantity:
        return ""
    unit = line.product.get_unit_display()
    return (
        f"Уже принято {format_qty(accepted)} из {format_qty(line.quantity)} {unit}. "
        f"После этой приёмки будет {format_qty(total)} {unit} — больше заказа. "
        "Провести можно, пока заказ в работе."
    )


def line_context(line):
    order = line.order
    accepted = (
        ReceiptLine.objects.filter(
            purchase_line=line,
            receipt__document__state=Document.State.POSTED,
            receipt__document__reversal__isnull=True,
        ).aggregate(total=Sum("quantity"))["total"]
        or Decimal("0")
    )
    dispatched = (
        Shipment.objects.filter(order=order, status=Shipment.Status.POSTED).aggregate(total=Sum("quantity"))["total"]
        or Decimal("0")
    )
    return {
        "ordered": line.quantity,
        "dispatched": dispatched,
        "accepted": accepted,
        "unit": line.product.get_unit_display(),
        "price": line.price,
        "currency": order.currency,
        "product": line.product,
    }


def _preview_text(line, quantity):
    amount = line_amount(quantity, line.price)
    return (
        f"Принято {format_qty(quantity)} {line.product.get_unit_display()}. "
        f"Цена {format_money(line.price)} {line.order.currency}. "
        f"Расчётный долг поставщику: {format_money(amount)} {line.order.currency}. "
        "Окончательную сумму записывает проведение."
    )


@erp_page
def receipt_list(request):
    qs = GoodsReceipt.objects.select_related("document", "supplier", "warehouse").order_by(
        "-document__effective_date", "-pk"
    )
    q = request.GET.get("q", "").strip()
    supplier = request.GET.get("supplier", "")
    date_from = parse_day(request.GET.get("date_from", ""))
    date_to = parse_day(request.GET.get("date_to", ""))
    if q:
        qs = qs.filter(
            Q(document__number__icontains=q) | Q(supplier__name__icontains=q)
            | Q(invoice_number__icontains=q) | Q(lines__product__name__icontains=q)
        ).distinct()
    if supplier:
        qs = qs.filter(supplier_id=supplier)
    if date_from:
        qs = qs.filter(document__effective_date__gte=date_from)
    if date_to:
        qs = qs.filter(document__effective_date__lte=date_to)
    cancelled = show_cancelled(request)
    if not cancelled:
        qs = without_cancelled(qs)
    page, query = pager(request, qs)
    rows = list(page.object_list)
    cancelled_ids = set(
        GoodsReceipt.objects.filter(pk__in=[row.pk for row in rows], document__reversal__isnull=False).values_list(
            "pk", flat=True
        )
    )
    shipment_of = dict(
        Shipment.objects.filter(receipt_id__in=[row.pk for row in rows]).values_list("receipt_id", "pk")
    )
    for row in rows:
        row.is_cancelled = row.pk in cancelled_ids
        row.shipment_id = shipment_of.get(row.pk)
    totals = {}
    for line in (ReceiptLine.objects.filter(receipt_id__in=[item.pk for item in rows])
                 .values("receipt_id", "product__unit").annotate(total=Sum("quantity")).order_by("product__unit")):
        value = f"{format_qty(line['total'])} {unit_label(line['product__unit'])}"
        totals.setdefault(line["receipt_id"], []).append(value)
    for row in rows:
        row.accepted_text = " · ".join(totals.get(row.pk, []))
    page.object_list = rows
    return render(
        request,
        "ui/receipt_list.html",
        {
            "page": page,
            "query": query,
            "q": q,
            "supplier": supplier,
            "date_from": date_from,
            "date_to": date_to,
            "cancelled": cancelled,
            "suppliers": Party.objects.filter(is_supplier=True).order_by("name"),
        },
    )


@erp_page
def receipt_create(request):
    supplier_id = request.GET.get("supplier") or request.POST.get("supplier")
    order_id = request.GET.get("order") or request.POST.get("order")
    suppliers = Party.objects.filter(is_supplier=True, active=True).order_by("name")
    can_receive_shipments = page_allowed("shipment_list", request.user)
    if not can_receive_shipments:
        suppliers = suppliers.filter(purchases__contract__isnull=True).distinct()
    if supplier_id and not str(supplier_id).isdigit():
        supplier_id = None

    # A supplier may have both ordinary orders and specifications. Keep the two receipt paths separate.
    shipment_drafts = None
    if supplier_id and can_receive_shipments and suppliers.filter(pk=supplier_id, purchases__contract__isnull=False).exists():
        shipment_drafts = Shipment.objects.filter(order__supplier_id=supplier_id, status=Shipment.State.DRAFT).count()
    orders = _posted_orders().filter(
        contract__isnull=True,
        document__reversal__isnull=True,
        operational_status=PurchaseOrder.OperationalStatus.IN_PROGRESS,
    ).prefetch_related("lines__product")
    if supplier_id:
        orders = orders.filter(supplier_id=supplier_id)
    orders = list(orders[:200])
    for row in orders:
        row.ui_products = ", ".join(line.product.name for line in row.lines.all())
    selected_orders = _posted_orders()
    if supplier_id:
        selected_orders = selected_orders.filter(supplier_id=supplier_id)
    if not can_receive_shipments:
        selected_orders = selected_orders.filter(contract__isnull=True)
    order = selected_orders.filter(pk=order_id).first() if str(order_id or "").isdigit() else None
    if order is not None and order.operational_status == PurchaseOrder.OperationalStatus.COMPLETED:
        if order.contract_id:
            messages.error(request, "Спецификация выполнена. Верните её в работу, чтобы принять ещё товар.")
        else:
            messages.error(request, "Заказ выполнен. Верните его в работу, чтобы принять ещё товар.")
        order = None
    form = None
    preview = None
    context = None
    if order is not None:
        initial = {}
        if request.GET.get("line", "").isdigit():
            initial["purchase_line"] = request.GET["line"]
        form = ReceiptForm(request.POST or None, order=order, initial=initial)
        if request.method == "POST":
            action = request.POST.get("action")
            if form.is_valid() and action == "post" and (not form.over_note or request.POST.get("confirm_over") == "1"):
                data = form.cleaned_data
                line = data["purchase_line"]
                try:
                    receipt = record_receipt(
                        supplier=order.supplier,
                        warehouse=data["warehouse"],
                        effective_date=data["effective_date"],
                        lines=[
                            {
                                "product": line.product,
                                "location": data.get("location"),
                                "quantity": data["quantity"],
                                "bags": data.get("bags"),
                                "purchase_line": line,
                            }
                        ],
                        note=data.get("note") or "",
                        actor=request.user,
                    )
                except ValidationError as exc:
                    form.add_error(None, error_text(exc))
                else:
                    messages.success(
                        request,
                        f"Приёмка {receipt.document.number} проведена. Остаток увеличен, долг поставщику записан.",
                    )
                    return redirect("receipt_detail", receipt.pk)
            if form.is_valid():
                if has_right(request.user, PURCHASE_PRICES):
                    preview = _preview_text(form.cleaned_data["purchase_line"], form.cleaned_data["quantity"])
                context = line_context(form.cleaned_data["purchase_line"])
        elif request.GET.get("line"):
            line = order.lines.filter(pk=request.GET.get("line")).select_related("product", "order").first()
            if line:
                context = line_context(line)
        if context is None:
            line = order.lines.select_related("product", "order").first()
            if line:
                context = line_context(line)
    return render(
        request,
        "ui/receipt_form.html",
        {
            "suppliers": suppliers,
            "orders": orders,
            "supplier_id": str(supplier_id or ""),
            "shipment_drafts": shipment_drafts,
            "order": order,
            "form": form,
            "preview": preview,
            "context": context,
        },
    )


@erp_page
def receipt_detail(request, pk):
    """The receipt opened from the journal: the same form it was made in, ready to change or delete."""
    receipt = get_object_or_404(
        GoodsReceipt.objects.select_related("document", "supplier", "warehouse"),
        pk=pk,
    )
    lines = []
    payable = Decimal("0")
    currency = ""
    for line in receipt.lines.select_related("product", "location", "purchase_line__order__document"):
        price = line.invoice_price if receipt.invoice_currency else line.purchase_line.price
        amount = line_amount(line.quantity, price)
        payable += amount
        currency = receipt.invoice_currency or line.purchase_line.order.currency
        lines.append({"line": line, "amount": amount})
    debts = []
    for item in OpenItem.objects.filter(document=receipt.document):
        debts.append({"item": item, "left": item_remaining(item)})
    if not has_right(request.user, PURCHASE_PRICES):
        # Quantities only: the purchase price and the debt it makes are not shown.
        lines = [{"line": row["line"], "amount": None} for row in lines]
        payable, debts = None, []
    try:
        reversal = receipt.document.reversal
    except ObjectDoesNotExist:
        reversal = None
    source_shipment = Shipment.objects.filter(receipt=receipt).select_related("departure_station").first()
    locked = ""
    if source_shipment is not None:
        locked = (
            f"Эта приёмка создана поставкой №{source_shipment.pk}. "
            "Меняется и удаляется она в поставке — откройте поставку."
        )
    elif reversal is not None:
        locked = "Приёмка отменена и остаётся в журнале. Изменить или удалить её нельзя."
    elif receipt.invoice_currency:
        locked = "Приёмка по накладной без заказа."
    elif len(lines) != 1:
        locked = "Приёмка из нескольких строк. Её можно только удалить и провести заново."
    form = None
    if not locked:
        line = lines[0]["line"]
        order = line.purchase_line.order
        initial = {
            "purchase_line": line.purchase_line_id,
            "warehouse": receipt.warehouse_id,
            "quantity": line.quantity,
            "effective_date": receipt.document.effective_date,
            "note": receipt.document.note,
        }
        form = ReceiptForm(request.POST or None, initial=initial, order=order)
        form.fields["purchase_line"].disabled = True
        form.fields["purchase_line"].help_text = "Товар и заказ не меняются. Нужен другой — удалите приёмку и проведите новую."
        allowed = form.store_options[str(line.purchase_line_id)]["stores"]
        form.fields["warehouse"].queryset = Warehouse.objects.filter(
            pk__in=[*allowed, receipt.warehouse_id]
        ).order_by("name")
        if request.method == "POST" and form.is_valid():
            data = form.cleaned_data
            try:
                update_receipt(
                    receipt,
                    warehouse=data["warehouse"],
                    effective_date=data["effective_date"],
                    quantity=data["quantity"],
                    bags=data.get("bags"),
                    note=data.get("note") or "",
                    actor=request.user,
                )
            except ValidationError as exc:
                form.add_error(None, error_text(exc))
            else:
                messages.success(
                    request,
                    f"Приёмка {receipt.document.number} изменена и проведена заново: склад и долг поставщику пересчитаны.",
                )
                return redirect("receipt_list")
    doc_menu = []
    editable_invoice = bool(receipt.invoice_currency and not reversal and has_right(request.user, PURCHASE_PRICES))
    if editable_invoice:
        doc_menu = [
            {"label": "Изменить накладную", "url": reverse("incoming_edit", args=[receipt.pk])},
            {"label": "Отменить с записью в журнале…", "url": f"{reverse('receipt_detail', args=[receipt.pk])}?cancel=1#cancel"},
            {"label": "Удалить", "url": reverse("receipt_delete", args=[receipt.pk]), "post": True,
             "danger": True, "confirm": "Удалить накладную и снять товар и долг?"},
        ]
    if not locked:
        doc_menu = [
            {"label": "Заказ", "url": reverse("purchase_detail", args=[lines[0]["line"].purchase_line.order_id])},
            {"label": "Отменить с записью в журнале…", "url": f"{reverse('receipt_detail', args=[receipt.pk])}?cancel=1#cancel"},
            {
                "label": "Удалить",
                "url": reverse("receipt_delete", args=[receipt.pk]),
                "post": True,
                "danger": True,
                "confirm": "Удалить приёмку? Товар уйдёт со склада, долг поставщику по ней снимется.",
            },
        ]
    return render(
        request,
        "ui/receipt_detail.html",
        {
            "receipt": receipt,
            "lines": lines,
            "payable": payable,
            "currency": currency,
            "debts": debts,
            "reversal": reversal,
            "source_shipment": source_shipment,
            "today": timezone.localdate(),
            "form": form,
            "locked": locked,
            "state": "cancelled" if reversal is not None else "posted",
            "doc_menu": doc_menu,
            "editable_invoice": editable_invoice,
            "show_cancel": request.GET.get("cancel") == "1" and (not locked or editable_invoice),
        },
    )


@erp_page
@require_POST
def receipt_delete(request, pk):
    from apps.core.posting import delete_document, refuse_shipment_receipt

    receipt = get_object_or_404(GoodsReceipt.objects.select_related("document"), pk=pk)
    if receipt.invoice_currency and not has_right(request.user, PURCHASE_PRICES):
        return forbidden(request, PURCHASE_PRICES)
    number = receipt.document.number
    try:
        refuse_shipment_receipt(receipt.document)
        delete_document(receipt.document, actor=request.user)
    except ValidationError as exc:
        messages.error(request, error_text(exc))
        return redirect("receipt_detail", pk)
    messages.success(request, f"Приёмка {number} удалена: товар снят со склада, долг поставщику по ней снят.")
    return redirect("receipt_list")


@erp_page
@require_POST
def receipt_reverse(request, pk):
    receipt = get_object_or_404(GoodsReceipt.objects.select_related("document"), pk=pk)
    if receipt.invoice_currency and not has_right(request.user, PURCHASE_PRICES):
        return forbidden(request, PURCHASE_PRICES)
    if Shipment.objects.filter(receipt=receipt).exists():
        messages.error(request, "Эта приёмка создана поставкой. Отмените выполнение поставки.")
        return redirect("receipt_detail", receipt.pk)
    effective, note = cancel_request(request)
    if effective is None:
        return redirect("receipt_detail", receipt.pk)
    try:
        reverse_document(receipt.document, effective_date=effective, note=note, actor=request.user)
    except ValidationError as exc:
        messages.error(request, error_text(exc))
    else:
        messages.success(request, "Приёмка отменена. Товар снят со склада, долг по ней закрыт.")
    return redirect("receipt_detail", receipt.pk)
