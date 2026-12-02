from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from apps.finance.models import CashOperation, ExpenseCategory, MoneyAccount
from apps.finance.services import deactivate_expense_category, save_expense_category
from apps.inventory.models import ItemKind, ProductCategory
from apps.inventory.products import deactivate_category, list_units, save_category
from apps.procurement.models import DeliveryTerm, RailwayStation
from apps.procurement.services import save_delivery_term, save_station
from apps.ui.fields import StyledForm
from apps.ui.http import erp_page, error_text, pager


class CategoryForm(StyledForm):
    """Тип номенклатуры: the one list used by products, warehouses and filters."""

    name = forms.CharField(label="Название", help_text="Например: Зерно, Мука, Отруби, Мешки, Запчасти.")
    kind = forms.ChoiceField(
        label="Как учитывается",
        choices=ItemKind.choices,
        initial=ItemKind.RAW,
        required=False,
        help_text=(
            "Зерно — покупается по договору и спецификации, вагонами, в кг. "
            "Сырьё и материалы — обычным заказом, в кг, литрах или штуках. "
            "Тара и упаковка — обычным заказом, в штуках. "
            "Готовая продукция — выпуск и продажа, в мешках или кг."
        ),
    )
    code = forms.CharField(label="Код", required=False, help_text="Можно не заполнять — подставится сам.")
    description = forms.CharField(label="Описание", required=False, widget=forms.Textarea)
    active = forms.BooleanField(label="Действует", required=False, initial=True)

    def __init__(self, *args, category=None, **kwargs):
        super().__init__(*args, **kwargs)
        if category is not None and category.products.exists():
            self.fields["kind"].disabled = True
            self.fields["kind"].help_text = (
                "У типа уже есть товары, поэтому способ учёта не меняется. Нужен другой — создайте новый тип."
            )


class StationForm(StyledForm):
    name = forms.CharField(label="Название")
    station_code = forms.CharField(label="Код станции", required=False)
    country = forms.CharField(label="Страна", required=False)
    active = forms.BooleanField(label="Действует", required=False, initial=True)


class TermForm(StyledForm):
    name = forms.CharField(label="Название")
    code = forms.CharField(label="Код", required=False)
    description = forms.CharField(label="Описание", required=False, widget=forms.Textarea)
    active = forms.BooleanField(label="Действует", required=False, initial=True)


class ExpenseCategoryForm(StyledForm):
    name = forms.CharField(label="Название")
    code = forms.CharField(label="Код", required=False)
    description = forms.CharField(label="Описание", required=False, widget=forms.Textarea)
    active = forms.BooleanField(label="Действует", required=False, initial=True)


def _checked(value):
    return bool(value)


@erp_page
def directory_home(request):
    return render(
        request,
        "ui/directories.html",
        {
            "counts": {
                "categories": ProductCategory.objects.count(),
                "stations": RailwayStation.objects.count(),
                "terms": DeliveryTerm.objects.count(),
                "expenses": ExpenseCategory.objects.count(),
                "units": list_units().count(),
                "operations": CashOperation.objects.filter(active=True).count(),
            }
        },
    )


_TYPE_NOTE = (
    "Один список типов для всей системы: его видят карточка товара, склады, остатки и отборы. "
    "«Как учитывается» решает, в чём считать товар и как его покупать."
)


@erp_page
def category_list(request):
    qs = ProductCategory.objects.annotate(product_count=Count("products")).order_by("name")
    page, query = pager(request, qs)
    return render(request, "ui/category_list.html", {"page": page, "query": query})


@erp_page
def category_create(request):
    form = CategoryForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            category = save_category(
                name=data["name"],
                code=data.get("code") or "",
                description=data.get("description") or "",
                active=_checked(data.get("active")),
                kind=data.get("kind") or ItemKind.RAW,
                actor=request.user,
            )
        except ValidationError as exc:
            form.add_error(None, error_text(exc))
        else:
            messages.success(request, f"Тип «{category.name}» сохранён.")
            back = request.GET.get("next", "")
            if url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}) and back.startswith("/"):
                joiner = "&" if "?" in back else "?"
                return redirect(f"{back}{joiner}type={category.pk}")
            return redirect("category_list")
    return render(
        request,
        "ui/directory_form.html",
        {"form": form, "heading": "Новый тип номенклатуры", "cancel": "category_list", "note": _TYPE_NOTE},
    )


@erp_page
def category_edit(request, pk):
    category = get_object_or_404(ProductCategory, pk=pk)
    initial = {
        "name": category.name,
        "kind": category.kind,
        "code": category.code,
        "description": category.description,
        "active": category.active,
    }
    form = CategoryForm(request.POST or None, initial=initial, category=category)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            save_category(
                name=data["name"],
                code=data.get("code") or category.code,
                description=data.get("description") or "",
                active=_checked(data.get("active")),
                kind=data.get("kind") or category.kind,
                category=category,
                actor=request.user,
            )
        except ValidationError as exc:
            form.add_error(None, error_text(exc))
        else:
            messages.success(request, f"Тип «{data['name']}» сохранён.")
            return redirect("category_list")
    return render(
        request,
        "ui/directory_form.html",
        {
            "form": form,
            "heading": f"Тип номенклатуры: {category.name}",
            "cancel": "category_list",
            "note": _TYPE_NOTE,
            "delete_url": reverse("category_delete", args=[category.pk]),
            "delete_confirm": "Удалить тип? Если у него есть товары или склады, удалить не получится.",
        },
    )


@erp_page
@require_POST
def category_toggle(request, pk):
    category = get_object_or_404(ProductCategory, pk=pk)
    try:
        if category.active:
            deactivate_category(category, actor=request.user)
            messages.success(request, f"Тип «{category.name}» отключён.")
        else:
            save_category(
                name=category.name,
                code=category.code,
                description=category.description,
                active=True,
                category=category,
                actor=request.user,
            )
            messages.success(request, f"Тип «{category.name}» включён.")
    except ValidationError as exc:
        messages.error(request, error_text(exc))
    return redirect("category_list")


@erp_page
def station_list(request):
    page, query = pager(request, RailwayStation.objects.order_by("name"))
    return render(request, "ui/station_list.html", {"page": page, "query": query})


@erp_page
def station_edit(request, pk=None):
    station = get_object_or_404(RailwayStation, pk=pk) if pk else None
    initial = None
    if station and request.method != "POST":
        initial = {
            "name": station.name,
            "station_code": station.station_code,
            "country": station.country,
            "active": station.active,
        }
    form = StationForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            save_station(
                name=data["name"],
                station_code=data.get("station_code") or "",
                country=data.get("country") or "",
                active=_checked(data.get("active")),
                station=station,
                actor=request.user,
            )
        except ValidationError as exc:
            form.add_error(None, error_text(exc))
        else:
            messages.success(request, "Станция сохранена.")
            return redirect("station_list")
    return render(
        request,
        "ui/directory_form.html",
        {
            "form": form,
            "heading": station.name if station else "Новая станция",
            "cancel": "station_list",
        },
    )


@erp_page
def term_list(request):
    page, query = pager(request, DeliveryTerm.objects.order_by("name"))
    return render(request, "ui/term_list.html", {"page": page, "query": query})


@erp_page
def term_edit(request, pk=None):
    term = get_object_or_404(DeliveryTerm, pk=pk) if pk else None
    initial = None
    if term and request.method != "POST":
        initial = {"name": term.name, "code": term.code, "description": term.description, "active": term.active}
    form = TermForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            save_delivery_term(
                name=data["name"],
                code=data.get("code") or "",
                description=data.get("description") or "",
                active=_checked(data.get("active")),
                term=term,
                actor=request.user,
            )
        except ValidationError as exc:
            form.add_error(None, error_text(exc))
        else:
            messages.success(request, "Условие поставки сохранено.")
            return redirect("term_list")
    return render(
        request,
        "ui/directory_form.html",
        {"form": form, "heading": term.name if term else "Новое условие поставки", "cancel": "term_list"},
    )


@erp_page
def expense_category_list(request):
    page, query = pager(request, ExpenseCategory.objects.order_by("name"))
    return render(request, "ui/expense_category_list.html", {"page": page, "query": query})


@erp_page
def expense_category_edit(request, pk=None):
    category = get_object_or_404(ExpenseCategory, pk=pk) if pk else None
    initial = None
    if category and request.method != "POST":
        initial = {
            "name": category.name,
            "code": category.code,
            "description": category.description,
            "active": category.active,
        }
    form = ExpenseCategoryForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            save_expense_category(
                name=data["name"],
                code=data.get("code") or "",
                description=data.get("description") or "",
                active=_checked(data.get("active")),
                category=category,
                actor=request.user,
            )
        except ValidationError as exc:
            form.add_error(None, error_text(exc))
        else:
            messages.success(request, "Статья расхода сохранена.")
            return redirect("expense_category_list")
    return render(
        request,
        "ui/directory_form.html",
        {
            "form": form,
            "heading": category.name if category else "Новая статья расхода",
            "cancel": "expense_category_list",
            "note": "Статья выбирается в расходе поставки. Она не создаёт новый вид денежной операции и не меняет проводку.",
        },
    )


@erp_page
@require_POST
def expense_category_toggle(request, pk):
    category = get_object_or_404(ExpenseCategory, pk=pk)
    try:
        if category.active:
            deactivate_expense_category(category, actor=request.user)
            messages.success(request, "Статья отключена.")
        else:
            save_expense_category(
                name=category.name,
                code=category.code,
                description=category.description,
                active=True,
                category=category,
                actor=request.user,
            )
            messages.success(request, "Статья включена.")
    except ValidationError as exc:
        messages.error(request, error_text(exc))
    return redirect("expense_category_list")


def _drop(request, obj, name, back):
    from apps.ui.http import remove_or_disable

    return remove_or_disable(request, obj, name=name, back=back)


@erp_page
@require_POST
def category_delete(request, pk):
    category = get_object_or_404(ProductCategory, pk=pk)
    return _drop(request, category, category.name, "category_list")


@erp_page
@require_POST
def station_delete(request, pk):
    station = get_object_or_404(RailwayStation, pk=pk)
    return _drop(request, station, station.name, "station_list")


@erp_page
@require_POST
def term_delete(request, pk):
    term = get_object_or_404(DeliveryTerm, pk=pk)
    return _drop(request, term, term.name, "term_list")


@erp_page
@require_POST
def expense_category_delete(request, pk):
    category = get_object_or_404(ExpenseCategory, pk=pk)
    return _drop(request, category, category.name, "expense_category_list")


@erp_page
def unit_list(request):
    return render(request, "ui/unit_list.html", {"units": list_units()})


# Kinds a new operation can have: each has a form where the operation is chosen.
OPERATION_EFFECTS = [
    (CashOperation.Effect.RECEIVE_FROM_PARTY, "Поступление от покупателя"),
    (CashOperation.Effect.PAY_PARTY, "Оплата поставщику"),
    (CashOperation.Effect.PAY_EXPENSE, "Расход"),
    (CashOperation.Effect.TRANSFER, "Перевод между своими счетами (касса, банк)"),
    (CashOperation.Effect.CONVERT, "Обмен валюты"),
]
KINDS = [("", "—"), (MoneyAccount.Kind.CASH, "Касса"), (MoneyAccount.Kind.BANK, "Банк")]


class OperationForm(StyledForm):
    name = forms.CharField(label="Название", max_length=120)
    effect = forms.ChoiceField(
        label="Что делает с деньгами",
        choices=OPERATION_EFFECTS,
        help_text="От этого зависит проводка и в какой форме операция выбирается.",
    )
    category = forms.ChoiceField(
        label="Группа расхода",
        choices=[("", "—"), *CashOperation.Category.choices],
        required=False,
        help_text="Только для расхода.",
    )
    source_kind = forms.ChoiceField(label="Откуда", choices=KINDS, required=False, help_text="Только для перевода и обмена.")
    destination_kind = forms.ChoiceField(label="Куда", choices=KINDS, required=False)
    code = forms.SlugField(label="Код", required=False, help_text="Латиницей. Можно не заполнять — подставится сам.")
    active = forms.BooleanField(label="Доступна", required=False, initial=True)

    def __init__(self, *args, operation=None, **kwargs):
        super().__init__(*args, **kwargs)
        if operation is not None and operation.effect not in dict(OPERATION_EFFECTS):
            self.fields["effect"].choices = [(operation.effect, operation.get_effect_display())]
        if operation is not None and operation.is_system:
            for name in ("effect", "source_kind", "destination_kind", "code", "active"):
                self.fields[name].disabled = True
            self.fields["name"].help_text = (
                f"Эту операцию использует программа ({CashOperation.SYSTEM[operation.code]}): её можно только переименовать."
            )
        elif operation is not None and (operation.money_documents.exists() or operation.moves.exists()):
            self.fields["effect"].disabled = True
            self.fields["effect"].help_text = "По операции уже есть документы, поэтому смысл не меняется."

    def clean(self):
        cleaned = super().clean()
        effect = cleaned.get("effect")
        if effect != CashOperation.Effect.PAY_EXPENSE:
            cleaned["category"] = ""
        elif not cleaned.get("category"):
            self.add_error("category", "У расхода укажите группу.")
        if effect not in (CashOperation.Effect.TRANSFER, CashOperation.Effect.CONVERT):
            cleaned["source_kind"] = cleaned["destination_kind"] = ""
        elif effect == CashOperation.Effect.TRANSFER and not (cleaned.get("source_kind") and cleaned.get("destination_kind")):
            self.add_error("source_kind", "У перевода укажите, откуда и куда: касса или банк.")
        return cleaned


def _new_code():
    number = CashOperation.objects.count() + 1
    while CashOperation.objects.filter(code=f"op-{number}").exists():
        number += 1
    return f"op-{number}"


_OPERATION_NOTE = (
    "Вид операции выбирается в форме своего документа: поступление — в «От покупателя», оплата — в «Оплата поставщику», "
    "расход — в «Расход», перевод — в «Перевод» и «Взнос в банк», обмен — в «Конвертация». "
    "Системные операции программа проводит сама: их можно только переименовать."
)


@erp_page
def operation_list(request):
    operations = CashOperation.objects.annotate(used=Count("money_documents")).order_by("effect", "name")
    rows = []
    for operation in operations:
        menu = [{"label": "Изменить", "url": reverse("operation_edit", args=[operation.pk])}]
        if not operation.is_system:
            menu.append(
                {
                    "label": "Отключить" if operation.active else "Включить",
                    "url": reverse("operation_toggle", args=[operation.pk]),
                    "post": True,
                }
            )
            menu.append(
                {
                    "label": "Удалить",
                    "url": reverse("operation_delete", args=[operation.pk]),
                    "post": True,
                    "danger": True,
                    "confirm": "Удалить вид операции? Если по нему уже есть документы, удалить не получится.",
                }
            )
        rows.append({"operation": operation, "menu": menu})
    return render(request, "ui/operation_list.html", {"rows": rows, "note": _OPERATION_NOTE})


def _operation_values(form, operation):
    data = form.cleaned_data
    values = {
        "name": data["name"],
        "effect": data.get("effect") or (operation.effect if operation else ""),
        "category": data.get("category") or "",
        "source_kind": data.get("source_kind") or "",
        "destination_kind": data.get("destination_kind") or "",
        "active": _checked(data.get("active")),
    }
    if operation is not None and operation.is_system:
        values.update(
            effect=operation.effect,
            source_kind=operation.source_kind,
            destination_kind=operation.destination_kind,
            active=operation.active,
        )
    return values, (data.get("code") or "").strip()


@erp_page
def operation_edit(request, pk=None):
    operation = get_object_or_404(CashOperation, pk=pk) if pk else None
    initial = None
    if operation is not None:
        initial = {
            "name": operation.name,
            "effect": operation.effect,
            "category": operation.category,
            "source_kind": operation.source_kind,
            "destination_kind": operation.destination_kind,
            "code": operation.code,
            "active": operation.active,
        }
    form = OperationForm(request.POST or None, initial=initial, operation=operation)
    if request.method == "POST" and form.is_valid():
        values, code = _operation_values(form, operation)
        target = operation or CashOperation()
        for name, value in values.items():
            setattr(target, name, value)
        if operation is None or not operation.is_system:
            target.code = code or (operation.code if operation else _new_code())
        try:
            target.save()
        except ValidationError as exc:
            form.add_error(None, error_text(exc))
        else:
            messages.success(request, f"Вид операции «{target.name}» сохранён.")
            return redirect("operation_list")
    context = {
        "form": form,
        "heading": operation.name if operation else "Новый вид операции",
        "cancel": "operation_list",
        "note": _OPERATION_NOTE,
    }
    if operation is not None and not operation.is_system:
        context.update(
            delete_url=reverse("operation_delete", args=[operation.pk]),
            delete_confirm="Удалить вид операции? Если по нему уже есть документы, удалить не получится.",
        )
    return render(request, "ui/directory_form.html", context)


@erp_page
@require_POST
def operation_toggle(request, pk):
    operation = get_object_or_404(CashOperation, pk=pk)
    operation.active = not operation.active
    try:
        operation.save()
    except ValidationError as exc:
        messages.error(request, error_text(exc))
    else:
        messages.success(request, f"«{operation.name}» {'включена' if operation.active else 'отключена'}.")
    return redirect("operation_list")


@erp_page
@require_POST
def operation_delete(request, pk):
    operation = get_object_or_404(CashOperation, pk=pk)
    return _drop(request, operation, operation.name, "operation_list")
