from decimal import Decimal

from django import forms
from django.contrib import messages
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.core.models import Currency, Party
from apps.core.quantities import q_rate
from apps.core.services import reverse_document
from apps.finance.models import (
    Allocation,
    CashOperation,
    ExpenseGroup,
    MoneyAccount,
    MoneyDocument,
    OpenItem,
    PaymentMethod,
)
from apps.finance.queries import item_remaining, money_balance, supplier_balances
from apps.finance.services import (
    money_edit_blocker,
    record_money,
    record_shipment_expense,
    update_money,
)
from apps.procurement.models import PurchaseOrder, Shipment
from apps.ui import related
from apps.ui.access import (
    default_account,
    fit_accounts,
    has_right,
    may_handle_money,
    may_move,
    money_kinds,
    own_accounts,
)
from apps.ui.cashforms import (
    GroupInForm,
    GroupOutForm,
    IncomeForm,
    LoanGiveForm,
    LoanReturnForm,
    article_field,
    articles,
    next_url,
)
from apps.ui.fields import INPUT, StyledForm, date_field, money_field
from apps.ui.formatting import format_money, format_rate
from apps.ui.http import (
    cancel_request,
    erp_page,
    error_text,
    forbidden,
    show_cancelled,
    without_cancelled,
)
from apps.ui.roles import BANK, CASH, PURCHASE
from apps.ui.sections import RAW, enabled


def _account_label(account):
    return f"{account.name} — {account.currency}"


def _shipment_label(shipment):
    spec = ""
    if shipment.order.contract_id:
        spec = f" ({shipment.order.contract.number} / {shipment.order.specification_number})"
    wagons = shipment.wagon_number
    return f"Поставка {shipment.pk}{spec}" + (f" — ваг. {wagons}" if wagons else "")


def _transfer_label(account):
    return f"{account.name} — {account.get_kind_display()} {account.currency}"


def add_operation_choice(form, effect, default_code="", empty_label=None, **kinds):
    """«Вид операции» appears when the directory holds more than one operation for this kind of document.

    Without ``empty_label`` the standard operation (``default_code``) is preselected.
    """
    choices = CashOperation.objects.filter(effect=effect, active=True, **kinds).order_by("name")
    if choices.count() < 2:
        return
    field = forms.ModelChoiceField(
        label="Вид операции",
        queryset=choices,
        required=False,
        empty_label=empty_label,
        help_text="Список — Справочники → Виды операций.",
    )
    field.widget.attrs["class"] = INPUT
    form.fields["operation"] = field
    if empty_label is None and not form.initial.get("operation"):
        default = choices.filter(code=default_code).first() or choices.order_by("pk").first()
        form.initial["operation"] = default.pk
    form.order_fields(["operation"])


def chosen_operation(data, default_code):
    """The operation picked in the form, or the standard one."""
    operation = data.get("operation")
    if operation is not None:
        return operation
    return CashOperation.objects.get(code=default_code, active=True)


class PaymentForm(StyledForm):
    supplier = forms.ModelChoiceField(label="Поставщик", queryset=Party.objects.none())
    account = forms.ModelChoiceField(label="Счёт списания", queryset=MoneyAccount.objects.none())
    amount = money_field("Сумма")
    effective_date = date_field("Дата оплаты")
    external_reference = forms.CharField(label="Внешний номер", required=False)
    note = forms.CharField(label="Комментарий", required=False, widget=forms.Textarea)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["supplier"].queryset = Party.objects.filter(is_supplier=True, active=True).order_by("name")
        self.fields["account"].queryset = MoneyAccount.objects.filter(active=True).order_by("kind", "name")
        self.fields["account"].label_from_instance = lambda account: f"{account.name} — {account.currency}"
        add_operation_choice(self, CashOperation.Effect.PAY_PARTY, "pay-supplier")


class TransferForm(StyledForm):
    account = forms.ModelChoiceField(label="Откуда", queryset=MoneyAccount.objects.none())
    counter_account = forms.ModelChoiceField(label="Куда", queryset=MoneyAccount.objects.none())
    amount = money_field("Сумма")
    effective_date = date_field("Дата")
    note = forms.CharField(label="Комментарий", required=False, widget=forms.Textarea)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        accounts = MoneyAccount.objects.filter(active=True).order_by("kind", "name")
        self.fields["account"].queryset = accounts
        self.fields["counter_account"].queryset = accounts
        self.fields["account"].label_from_instance = _transfer_label
        self.fields["counter_account"].label_from_instance = _transfer_label
        add_operation_choice(self, CashOperation.Effect.TRANSFER, empty_label="Подобрать по счетам")

    def clean(self):
        cleaned = super().clean()
        source = cleaned.get("account")
        dest = cleaned.get("counter_account")
        if source and dest and source.pk == dest.pk:
            self.add_error("counter_account", "Выберите два разных счёта.")
        if source and dest and source.currency != dest.currency:
            self.add_error("counter_account", "Перевод только между счетами одной валюты. Для разных валют нужен обмен.")
        operation = cleaned.get("operation")
        if operation is not None and source and dest:
            if (operation.source_kind, operation.destination_kind) != (source.kind, dest.kind):
                self.add_error("operation", "Эта операция для другой пары: касса или банк. Выберите «Подобрать по счетам».")
        return cleaned


class ConvertForm(StyledForm):
    account = forms.ModelChoiceField(label="Счёт списания", queryset=MoneyAccount.objects.none())
    counter_account = forms.ModelChoiceField(label="Счёт зачисления", queryset=MoneyAccount.objects.none())
    amount = money_field("Сумма списания")
    destination_amount = money_field("Сумма зачисления")
    effective_date = date_field("Дата")
    note = forms.CharField(label="Комментарий", required=False, widget=forms.Textarea)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        accounts = MoneyAccount.objects.filter(active=True).order_by("name")
        self.fields["account"].queryset = accounts
        self.fields["counter_account"].queryset = accounts
        self.fields["account"].label_from_instance = _account_label
        self.fields["counter_account"].label_from_instance = _account_label
        add_operation_choice(self, CashOperation.Effect.CONVERT, "convert")

    def clean(self):
        cleaned = super().clean()
        source = cleaned.get("account")
        dest = cleaned.get("counter_account")
        if source and dest and source.pk == dest.pk:
            self.add_error("counter_account", "Выберите два разных счёта.")
        if source and dest and source.currency == dest.currency:
            self.add_error("counter_account", "Обмен нужен только для разных валют.")
        return cleaned


class CustomerReceiptForm(StyledForm):
    party = forms.ModelChoiceField(label="Покупатель", queryset=Party.objects.none())
    account = forms.ModelChoiceField(label="Куда пришли деньги", queryset=MoneyAccount.objects.none())
    payment_method = forms.ChoiceField(
        label="Как оплатил",
        choices=PaymentMethod.choices,
        initial=PaymentMethod.CASH,
        required=False,
        help_text="Наличные — только в кассу. QR и перевод — на счёт в банке.",
    )
    amount = money_field("Сумма")
    effective_date = date_field("Дата")
    external_reference = forms.CharField(label="Внешний номер", required=False)
    note = forms.CharField(label="Комментарий", required=False, widget=forms.Textarea)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["party"].queryset = Party.objects.filter(is_customer=True, active=True).order_by("name")
        self.fields["account"].queryset = MoneyAccount.objects.filter(active=True).order_by("kind", "name")
        self.fields["account"].label_from_instance = _account_label
        add_operation_choice(self, CashOperation.Effect.RECEIVE_FROM_PARTY, "receive-customer")

    def clean(self):
        cleaned = super().clean()
        account, method = cleaned.get("account"), cleaned.get("payment_method")
        if account is not None and not method:
            method = PaymentMethod.CASH if account.kind == MoneyAccount.Kind.CASH else PaymentMethod.TRANSFER
            cleaned["payment_method"] = method
        if account is not None and method:
            if method == PaymentMethod.CASH and account.kind != MoneyAccount.Kind.CASH:
                self.add_error("account", "Наличные принимаются в кассу. Выберите кассу.")
            if method != PaymentMethod.CASH and account.kind != MoneyAccount.Kind.BANK:
                self.add_error("account", "QR и перевод приходят на счёт в банке. Выберите банковский счёт.")
        return cleaned


class ShipmentExpenseForm(StyledForm):
    category = article_field("Статья расхода")
    account = forms.ModelChoiceField(label="Счёт оплаты", queryset=MoneyAccount.objects.none())
    amount = money_field("Сумма")
    effective_date = date_field("Дата")
    order = forms.ModelChoiceField(label="Спецификация", queryset=PurchaseOrder.objects.none(), required=False)
    shipment = forms.ModelChoiceField(label="Поставка", queryset=Shipment.objects.none(), required=False)
    note = forms.CharField(label="Комментарий", required=False, widget=forms.Textarea)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = articles()
        self.fields["account"].queryset = MoneyAccount.objects.filter(active=True).order_by("name")
        self.fields["account"].label_from_instance = _account_label
        self.fields["order"].queryset = PurchaseOrder.objects.select_related("document", "supplier", "contract").order_by(
            "-document__effective_date"
        )
        self.fields["order"].label_from_instance = lambda order: (
            f"{order.contract.number} / {order.specification_number}"
            if order.contract_id
            else order.document.number
        )
        self.fields["order"].empty_label = "Не выбрана — взять из поставки"
        self.fields["shipment"].queryset = Shipment.objects.select_related("order__document", "order__contract").order_by(
            "-pk"
        )
        self.fields["shipment"].empty_label = "На всю спецификацию"
        self.fields["shipment"].queryset = self.fields["shipment"].queryset.prefetch_related("wagons")
        self.fields["shipment"].label_from_instance = _shipment_label

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("order") and not cleaned.get("shipment"):
            self.add_error("order", "Укажите поставку или спецификацию.")
        return cleaned


class ExpenseForm(StyledForm):
    """A cash or bank expense by article (статья). A delivery can be named, then it counts for that delivery."""

    article = article_field("Статья расхода")
    account = forms.ModelChoiceField(label="Откуда: касса или банк", queryset=MoneyAccount.objects.none())
    amount = money_field("Сумма")
    effective_date = date_field("Дата")
    counterparty = forms.CharField(label="Кому", required=False, max_length=200)
    shipment = forms.ModelChoiceField(label="Поставка сырья", queryset=Shipment.objects.none(), required=False)
    order = forms.ModelChoiceField(label="Спецификация или заказ", queryset=PurchaseOrder.objects.none(), required=False)
    note = forms.CharField(label="Основание", required=False, widget=forms.Textarea)

    def __init__(self, *args, section=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["article"].queryset = articles(section=section)
        self.fields["article"].help_text = "Статьи собраны по группам. Список — Справочники → Статьи."
        self.fields["account"].queryset = MoneyAccount.objects.filter(active=True).order_by("kind", "name")
        self.fields["account"].label_from_instance = _transfer_label
        self.fields["counterparty"].widget.attrs["placeholder"] = "Например: бригада грузчиков, АЗС, ЗАО «Келечек»"
        self.fields["shipment"].queryset = (
            Shipment.objects.select_related("order__document", "order__contract")
            .prefetch_related("wagons")
            .order_by("-pk")
        )
        self.fields["shipment"].label_from_instance = _shipment_label
        self.fields["shipment"].empty_label = "Не относится к поставке"
        self.fields["shipment"].help_text = "Разгрузка, ЖД тариф, таможня по поставке — укажите её, расход войдёт в стоимость поставки."
        if not enabled(RAW):
            del self.fields["shipment"]
        self.fields["order"].queryset = PurchaseOrder.objects.select_related("document", "supplier", "contract").order_by(
            "-document__effective_date"
        )
        self.fields["order"].label_from_instance = lambda order: (
            f"{order.contract.number} / спец. {order.specification_number}" if order.contract_id else order.document.number
        )
        self.fields["order"].empty_label = "Не относится к закупке"
        add_operation_choice(self, CashOperation.Effect.PAY_EXPENSE, "expense")


def _balances(user):
    rows = []
    for account in own_accounts(user, MoneyAccount.objects.order_by("kind", "name")):
        account.current_balance = money_balance(account)
        rows.append(account)
    return rows


def _debt_label(order):
    number = order.document.number
    if order.contract_id and order.specification_number:
        return f"№{order.specification_number} · {order.contract.number} · {number}"
    return number


def _payment_target(item):
    if item.order_id:
        field = f"alloc-order-{item.order_id}"
        label = _debt_label(item.order)
        target = {"order": item.order}
    else:
        field = f"alloc-item-{item.pk}"
        label = f"Накладная №{item.document.receipt.invoice_number} · {item.document.number}"
        target = {"item": item}
    return {"field": field, "label": label, "target": target, "left": Decimal("0"), "currency": item.currency}


def _open_debts(supplier, currency=None):
    """One row per purchase order or direct invoice."""
    items = OpenItem.objects.filter(
        Q(order__isnull=False) | Q(document__receipt__invoice_currency__in=Currency.values),
        party=supplier,
        side=OpenItem.Side.WE_OWE,
        lane=OpenItem.Lane.PAYABLE,
        document__reversal__isnull=True,
    ).select_related("order__document", "order__contract", "document__receipt")
    if currency:
        items = items.filter(currency=currency)
    grouped = {}
    for item in items:
        left = item_remaining(item)
        if left > 0:
            target = _payment_target(item)
            grouped.setdefault(target["field"], target)["left"] += left
    return sorted(grouped.values(), key=lambda row: row["label"])


def _allocations(post, debts):
    chosen = []
    targets = {row["field"]: row["target"] for row in debts}
    for key, raw in post.items():
        if not key.startswith(("alloc-order-", "alloc-item-")) or not str(raw).strip():
            continue
        if key not in targets:
            raise ValidationError("Этот долг уже закрыт или относится к другому поставщику или валюте.")
        amount = money_field("Сумма").clean(raw)
        if amount > 0:
            chosen.append({**targets[key], "amount": amount})
    return chosen


@erp_page
def finance_home(request):
    accounts = _balances(request.user)
    kinds = money_kinds(request.user)
    recent = (
        MoneyDocument.objects.select_related(
            "document", "operation", "account", "party", "counter_account", "expense_category"
        )
        .filter(Q(account__kind__in=kinds) | Q(counter_account__kind__in=kinds))
        .order_by("-document__effective_date", "-pk")
    )
    effect = request.GET.get("effect", "")
    account_id = request.GET.get("account", "")
    cancelled = show_cancelled(request)
    if effect:
        recent = recent.filter(operation__effect=effect)
    if account_id:
        recent = recent.filter(account_id=account_id)
    if not cancelled:
        recent = without_cancelled(recent)
    rows = list(recent[:40])
    cancelled_ids = set(
        MoneyDocument.objects.filter(pk__in=[row.pk for row in rows], document__reversal__isnull=False).values_list(
            "pk", flat=True
        )
    )
    for row in rows:
        row.is_cancelled = row.pk in cancelled_ids
    return render(
        request,
        "ui/finance_home.html",
        {
            "accounts": accounts,
            "balances": supplier_balances() if has_right(request.user, PURCHASE) else None,
            "recent": rows,
            "effect": effect,
            "account": account_id,
            "cancelled": cancelled,
            "effects": CashOperation.Effect.choices,
        },
    )


@erp_page
def customer_receipt_create(request):
    initial = {}
    for key in ("party", "account"):
        if (request.GET.get(key) or "").isdigit():
            initial[key] = int(request.GET[key])
    if "account" in initial:
        chosen = MoneyAccount.objects.filter(pk=initial["account"]).first()
        if chosen is not None and chosen.kind == MoneyAccount.Kind.BANK:
            initial["payment_method"] = PaymentMethod.TRANSFER
    form = CustomerReceiptForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            operation = chosen_operation(data, "receive-customer")
            money = record_money(
                operation=operation,
                account=data["account"],
                amount=data["amount"],
                effective_date=data["effective_date"],
                party=data["party"],
                payment_method=data["payment_method"],
                external_reference=data.get("external_reference") or "",
                note=data.get("note") or "",
                actor=request.user,
            )
        except CashOperation.DoesNotExist:
            form.add_error(None, "Операция «Поступление от покупателя» не настроена.")
        except ValidationError as exc:
            form.add_error(None, error_text(exc))
        else:
            messages.success(
                request,
                f"Поступление {money.document.number} проведено. Это деньги, без накладной и без склада.",
            )
            return redirect(next_url(request, reverse("money_detail", args=[money.pk])))
    return render(request, "ui/customer_receipt_form.html", {"form": form})


@erp_page
def shipment_expense_create(request):
    initial = {}
    shipment_id = request.GET.get("shipment", "")
    if shipment_id.isdigit():
        shipment = Shipment.objects.filter(pk=shipment_id).first()
        if shipment:
            initial = {"shipment": shipment.pk, "order": shipment.order_id}
    form = ShipmentExpenseForm(request.POST or None, initial=initial)
    fit_accounts(form, request.user, CashOperation.Effect.SHIPMENT_EXPENSE)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            money = record_shipment_expense(
                account=data["account"],
                amount=data["amount"],
                effective_date=data["effective_date"],
                category=data["category"],
                shipment=data.get("shipment"),
                order=data.get("order"),
                note=data.get("note") or "",
                actor=request.user,
            )
        except ValidationError as exc:
            form.add_error(None, error_text(exc))
        else:
            messages.success(request, f"Расход по поставке {money.document.number} проведён. Долг за пшеницу не изменился.")
            return redirect("money_detail", money.pk)
    return render(request, "ui/shipment_expense_form.html", {"form": form})


@erp_page
def payment_create(request):
    supplier_id = request.GET.get("supplier") or request.POST.get("supplier")
    account_id = request.GET.get("account") or request.POST.get("account")
    supplier = Party.objects.filter(pk=supplier_id, is_supplier=True).first() if supplier_id else None
    account = MoneyAccount.objects.filter(pk=account_id).first() if account_id else None
    debts = _open_debts(supplier, account.currency if account else None) if supplier else []
    form = PaymentForm(request.POST or None)
    if request.method == "GET":
        form = PaymentForm(initial={"supplier": supplier_id, "account": account_id})
    fit_accounts(form, request.user, CashOperation.Effect.PAY_PARTY)
    if request.method == "POST" and request.POST.get("action") == "post" and form.is_valid():
        data = form.cleaned_data
        debts = _open_debts(data["supplier"], data["account"].currency)
        try:
            allocations = _allocations(request.POST, debts)
            operation = chosen_operation(data, "pay-supplier")
            money = record_money(
                operation=operation,
                account=data["account"],
                amount=data["amount"],
                effective_date=data["effective_date"],
                party=data["supplier"],
                external_reference=data.get("external_reference") or "",
                note=data.get("note") or "",
                actor=request.user,
                allocations=allocations or None,
            )
        except CashOperation.DoesNotExist:
            form.add_error(None, "Операция «Оплата поставщику» не настроена.")
        except (ValidationError, forms.ValidationError) as exc:
            form.add_error(None, error_text(exc))
        else:
            messages.success(request, f"Оплата {money.document.number} проведена. Склад не изменился.")
            return redirect(next_url(request, reverse("money_detail", args=[money.pk])))
        supplier = form.cleaned_data.get("supplier") if form.is_valid() else supplier
        account = form.cleaned_data.get("account") if form.is_valid() else account
    if request.method == "POST":
        for row in debts:
            row["value"] = request.POST.get(row["field"], "")
    return render(
        request,
        "ui/payment_form.html",
        {
            "form": form,
            "supplier": supplier,
            "account": account,
            "debts": debts,
            "suppliers": Party.objects.filter(is_supplier=True, active=True).order_by("name"),
            "accounts": own_accounts(request.user, MoneyAccount.objects.filter(active=True).order_by("name")),
        },
    )


@erp_page
def transfer_create(request):
    initial = {}
    if (request.GET.get("account") or "").isdigit():
        source = MoneyAccount.objects.filter(pk=request.GET["account"]).first()
        if source is not None:
            initial["account"] = source.pk
            other = MoneyAccount.Kind.BANK if source.kind == MoneyAccount.Kind.CASH else MoneyAccount.Kind.CASH
            target = MoneyAccount.objects.filter(active=True, kind=other, currency=source.currency).order_by("pk").first()
            if target is not None:
                initial["counter_account"] = target.pk
    if (request.GET.get("to") or "").isdigit():
        initial["counter_account"] = int(request.GET["to"])
    form = TransferForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        operation = data.get("operation") or transfer_operation(data["account"], data["counter_account"])
        if not may_move(request.user, CashOperation.Effect.TRANSFER, data["account"], data["counter_account"]):
            form.add_error(None, "Перевод проводит тот, чья это касса или счёт: хотя бы одна сторона должна быть вашей.")
        elif operation is None:
            form.add_error(None, "Нет операции перевода для этой пары кассы и банка.")
        else:
            try:
                money = record_money(
                    operation=operation,
                    account=data["account"],
                    counter_account=data["counter_account"],
                    amount=data["amount"],
                    effective_date=data["effective_date"],
                    note=data.get("note") or "",
                    actor=request.user,
                )
            except ValidationError as exc:
                form.add_error(None, error_text(exc))
            else:
                messages.success(request, f"Перевод {money.document.number} проведён.")
                return redirect(next_url(request, reverse("money_detail", args=[money.pk])))
    return render(request, "ui/transfer_form.html", {"form": form})


def transfer_operation(source, dest):
    """The standard transfer for this pair of a cash desk and a bank."""
    return (
        CashOperation.objects.filter(
            effect=CashOperation.Effect.TRANSFER,
            active=True,
            source_kind=source.kind,
            destination_kind=dest.kind,
        )
        .order_by("pk")
        .first()
    )


def _convert_preview(data):
    try:
        amount = money_field("Сумма").clean(data.get("amount"))
        destination = money_field("Сумма").clean(data.get("destination_amount"))
    except (forms.ValidationError, TypeError):
        return None
    source = MoneyAccount.objects.filter(pk=data.get("account")).first()
    dest = MoneyAccount.objects.filter(pk=data.get("counter_account")).first()
    if not source or not dest or not amount or not destination:
        return None
    rate = q_rate(amount / destination)
    return {
        "source": source,
        "dest": dest,
        "amount": amount,
        "destination": destination,
        "rate": rate,
        "text": f"Курс: {format_rate(rate)} {source.currency}/{dest.currency}",
    }


@erp_page
def convert_create(request):
    form = ConvertForm(request.POST or None)
    preview = _convert_preview(request.POST) if request.method == "POST" else None
    if request.method == "POST" and request.POST.get("action") == "post" and form.is_valid():
        data = form.cleaned_data
        try:
            operation = chosen_operation(data, "convert")
            money = record_money(
                operation=operation,
                account=data["account"],
                counter_account=data["counter_account"],
                amount=data["amount"],
                destination_amount=data["destination_amount"],
                effective_date=data["effective_date"],
                note=data.get("note") or "",
                actor=request.user,
            )
        except CashOperation.DoesNotExist:
            form.add_error(None, "Операция обмена валюты не настроена.")
        except ValidationError as exc:
            form.add_error(None, error_text(exc))
        else:
            messages.success(request, f"Обмен {money.document.number} проведён. Это не доход, не расход и не оплата поставщику.")
            return redirect("money_detail", money.pk)
    return render(request, "ui/convert_form.html", {"form": form, "preview": preview})


def _expense_operation():
    operation = CashOperation.objects.filter(code="expense", active=True).first()
    if operation is None:
        raise ValidationError("Операция «Расход по статье» не настроена. Выполните миграции.")
    return operation


@erp_page
def expense_create(request):
    initial = {}
    shipment_id = request.GET.get("shipment", "")
    if shipment_id.isdigit():
        initial["shipment"] = int(shipment_id)
    account_id = request.GET.get("account", "")
    if account_id.isdigit():
        initial["account"] = int(account_id)
    else:
        cash = default_account(request.user)
        if cash is not None:
            initial["account"] = cash.pk
    section = request.GET.get("section", "")
    if section not in ExpenseGroup.Section.values:
        section = ""
    form = ExpenseForm(request.POST or None, initial=initial, section=section or None)
    fit_accounts(form, request.user, CashOperation.Effect.PAY_EXPENSE)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            money = record_money(
                operation=data.get("operation") or _expense_operation(),
                account=data["account"],
                amount=data["amount"],
                effective_date=data["effective_date"],
                expense_category=data["article"],
                order=data.get("order"),
                shipment=data.get("shipment"),
                counterparty=data.get("counterparty") or "",
                note=data.get("note") or "",
                actor=request.user,
            )
        except ValidationError as exc:
            form.add_error(None, error_text(exc))
        else:
            messages.success(request, f"Расход {money.document.number} проведён: {money.expense_category.name}, {format_money(money.amount)} {money.account.currency}.")
            return redirect(next_url(request, _back_to_book(money.account)))
    owner = section == ExpenseGroup.Section.OWNER
    return render(
        request,
        "ui/expense_form.html",
        {
            "form": form,
            "heading": "Собственнику" if owner else "Расход из кассы или с банка",
            "owner": owner,
            "cancel_url": next_url(request, reverse("cash_out")),
        },
    )


def _back_to_book(account):
    return f"{reverse('cash_book')}?account={account.pk}"


# Each kind of money document opens in the form it is made with.
MONEY_FORMS = {
    CashOperation.Effect.PAY_PARTY: PaymentForm,
    CashOperation.Effect.RECEIVE_FROM_PARTY: CustomerReceiptForm,
    CashOperation.Effect.PAY_EXPENSE: ExpenseForm,
    CashOperation.Effect.SHIPMENT_EXPENSE: ShipmentExpenseForm,
    CashOperation.Effect.TRANSFER: TransferForm,
    CashOperation.Effect.CONVERT: ConvertForm,
    CashOperation.Effect.GROUP_OUT: GroupOutForm,
    CashOperation.Effect.GROUP_IN: GroupInForm,
    CashOperation.Effect.LOAN_OUT: LoanGiveForm,
    CashOperation.Effect.LOAN_IN: LoanReturnForm,
    CashOperation.Effect.INCOME: IncomeForm,
}
PARTY_EFFECTS = (
    CashOperation.Effect.GROUP_OUT,
    CashOperation.Effect.GROUP_IN,
    CashOperation.Effect.LOAN_OUT,
    CashOperation.Effect.LOAN_IN,
)


def _is_deposit(money):
    """Cash desk → bank: opens in «Взнос наличных в банк»."""
    return (
        money.operation.effect == CashOperation.Effect.TRANSFER
        and money.account.kind == MoneyAccount.Kind.CASH
        and money.counter_account is not None
        and money.counter_account.kind == MoneyAccount.Kind.BANK
    )


def _money_initial(money):
    document = money.document
    effect = money.operation.effect
    initial = {
        "account": money.account_id,
        "amount": money.amount,
        "effective_date": document.effective_date,
        "note": document.note,
        "external_reference": money.external_reference,
        "operation": money.operation_id,
        "counterparty": money.counterparty,
    }
    if effect == CashOperation.Effect.PAY_PARTY:
        initial["supplier"] = money.party_id
    elif effect == CashOperation.Effect.RECEIVE_FROM_PARTY:
        initial["party"] = money.party_id
        initial["payment_method"] = money.payment_method or (
            PaymentMethod.CASH if money.account.kind == MoneyAccount.Kind.CASH else PaymentMethod.TRANSFER
        )
    elif effect == CashOperation.Effect.PAY_EXPENSE:
        initial.update(
            {
                "article": money.expense_category_id,
                "order": money.order_id,
                "shipment": money.shipment_id,
                "counterparty": money.counterparty,
            }
        )
    elif effect == CashOperation.Effect.SHIPMENT_EXPENSE:
        initial.update({"category": money.expense_category_id, "order": money.order_id, "shipment": money.shipment_id})
    elif effect in (CashOperation.Effect.TRANSFER, CashOperation.Effect.CONVERT):
        initial.update({"counter_account": money.counter_account_id, "destination_amount": money.destination_amount})
    elif effect in PARTY_EFFECTS:
        initial["party"] = money.party_id
    elif effect == CashOperation.Effect.INCOME:
        initial["article"] = money.expense_category_id
    return initial


def _payment_debts(money, supplier, account):
    """Open debts this payment may close: the ones still open plus what this payment closes now."""
    currency = account.currency if account is not None else money.account.currency
    rows = {row["field"]: row for row in _open_debts(supplier, currency)} if supplier else {}
    if supplier is not None and supplier.pk == money.party_id:
        own = (
            Allocation.objects.filter(document=money.document, reversal_of__isnull=True, reversal__isnull=True)
            .select_related("we_owe__order__document", "we_owe__order__contract", "we_owe__document__receipt")
            .order_by("pk")
        )
        for allocation in own:
            item = allocation.we_owe
            if item.currency != currency or (not item.order_id and not hasattr(item.document, "receipt")):
                continue
            target = _payment_target(item)
            row = rows.setdefault(target["field"], target)
            row["left"] += allocation.amount
            row["value"] = format_money(row.get("value_amount", Decimal("0")) + allocation.amount)
            row["value_amount"] = row.get("value_amount", Decimal("0")) + allocation.amount
    return sorted(rows.values(), key=lambda row: row["label"])


@erp_page
def money_detail(request, pk):
    """A money document opened from the journal: its own form, ready to change or delete."""
    money = get_object_or_404(
        MoneyDocument.objects.select_related(
            "document",
            "operation",
            "account",
            "counter_account",
            "party",
            "order__document",
            "order__contract",
            "shipment",
            "expense_category",
            "sale__document",
        ),
        pk=pk,
    )
    if not may_handle_money(request.user, money):
        return forbidden(request, _money_side(money))
    try:
        reversal = money.document.reversal
    except ObjectDoesNotExist:
        reversal = None
    effect = money.operation.effect
    locked = money_edit_blocker(money)
    form_class = MONEY_FORMS.get(effect)
    if _is_deposit(money):
        from apps.ui.cashdesk import DepositForm

        form_class = DepositForm
    form = None
    debts = []
    preview = None
    if form_class is not None and not locked:
        form = form_class(request.POST or None, initial=_money_initial(money))
        fit_accounts(form, request.user, effect)
        if effect == CashOperation.Effect.PAY_PARTY:
            supplier = money.party
            account = money.account
            if request.method == "POST" and form.is_valid():
                supplier, account = form.cleaned_data["supplier"], form.cleaned_data["account"]
            debts = _payment_debts(money, supplier, account)
            if request.method == "POST":
                for row in debts:
                    row["value"] = request.POST.get(row["field"], "")
        if effect == CashOperation.Effect.CONVERT and request.method == "POST":
            preview = _convert_preview(request.POST)
        if request.method == "POST" and request.POST.get("action") == "post" and form.is_valid():
            data = form.cleaned_data
            values = {
                "account": data["account"],
                "amount": data["amount"],
                "effective_date": data["effective_date"],
                "note": data.get("note") or "",
                "external_reference": data.get("external_reference") or "",
                "actor": request.user,
                "operation": data.get("operation"),
            }
            try:
                if not may_move(request.user, effect, data["account"], data.get("counter_account")):
                    raise ValidationError("Хотя бы одна сторона перевода должна быть вашей кассой или счётом.")
                if effect == CashOperation.Effect.PAY_PARTY:
                    values["party"] = data["supplier"]
                    values["allocations"] = _allocations(request.POST, debts) or None
                elif effect == CashOperation.Effect.RECEIVE_FROM_PARTY:
                    values["party"] = data["party"]
                    values["payment_method"] = data["payment_method"]
                elif effect == CashOperation.Effect.PAY_EXPENSE:
                    values.update(
                        expense_category=data["article"],
                        order=data.get("order"),
                        shipment=data.get("shipment"),
                        counterparty=data.get("counterparty") or "",
                    )
                elif effect == CashOperation.Effect.SHIPMENT_EXPENSE:
                    values.update(
                        expense_category=data["category"], order=data.get("order"), shipment=data.get("shipment")
                    )
                elif effect == CashOperation.Effect.TRANSFER:
                    operation = data.get("operation") or transfer_operation(data["account"], data["counter_account"])
                    if operation is None:
                        raise ValidationError("Нет операции перевода для этой пары кассы и банка.")
                    values.update(operation=operation, counter_account=data["counter_account"])
                    if "counterparty" in data:
                        values["counterparty"] = data.get("counterparty") or ""
                elif effect == CashOperation.Effect.CONVERT:
                    values.update(
                        counter_account=data["counter_account"], destination_amount=data["destination_amount"]
                    )
                elif effect in PARTY_EFFECTS:
                    values.update(party=data["party"], counterparty=data.get("counterparty") or "")
                elif effect == CashOperation.Effect.INCOME:
                    values.update(expense_category=data["article"], counterparty=data.get("counterparty") or "")
                update_money(money, **values)
            except (ValidationError, forms.ValidationError) as exc:
                form.add_error(None, error_text(exc))
            else:
                messages.success(request, f"Документ {money.document.number} изменён и проведён заново.")
                return redirect("finance_home")
    doc_menu = []
    if money.sale_id:
        doc_menu.append({"label": f"Открыть продажу {money.sale.document.number}", "url": reverse("sale_detail", args=[money.sale_id])})
    if reversal is None and not money.sale_id:
        doc_menu += [
            {"label": "Отменить с записью в журнале…", "url": f"{reverse('money_detail', args=[money.pk])}?cancel=1#cancel"},
            {
                "label": "Удалить",
                "url": reverse("money_delete", args=[money.pk]),
                "post": True,
                "danger": True,
                "confirm": "Удалить документ? Деньги вернутся на счёт, зачёт долга по нему снимется.",
            },
        ]
    return render(
        request,
        "ui/money_detail.html",
        {
            "money": money,
            "reversal": reversal,
            "moves": money.document.money_moves.select_related("account"),
            "split": _payment_split(money),
            "today": timezone.localdate(),
            "form": form,
            "debts": debts,
            "preview": preview,
            "locked": locked,
            "state": "cancelled" if reversal is not None else "posted",
            "doc_menu": doc_menu,
            "show_cancel": request.GET.get("cancel") == "1" and reversal is None and not money.sale_id,
            "related_url": reverse("money_related", args=[money.pk]),
        },
    )


@erp_page
def money_related(request, pk):
    """«Связанные документы» of money: the sale it was taken with and the debts it closed."""
    money = get_object_or_404(
        MoneyDocument.objects.select_related("document", "operation", "account", "counter_account", "party", "sale__document", "sale__customer"),
        pk=pk,
    )
    if not may_handle_money(request.user, money):
        return forbidden(request, _money_side(money))
    return related.related_page(
        request,
        money.document,
        f"{money.operation.name} {money.document.number}",
        reverse("money_detail", args=[money.pk]),
        related.money_documents(money),
    )


@erp_page
@require_POST
def money_delete(request, pk):
    from apps.core.posting import delete_document

    money = get_object_or_404(
        MoneyDocument.objects.select_related("document", "sale__document", "operation", "account", "counter_account"),
        pk=pk,
    )
    if not may_handle_money(request.user, money):
        return forbidden(request, _money_side(money))
    number = money.document.number
    if money.sale_id:
        messages.error(request, f"Эта оплата принята в продаже {money.sale.document.number}. Измените или удалите её в продаже.")
        return redirect("money_detail", pk)
    try:
        delete_document(money.document, actor=request.user)
    except ValidationError as exc:
        messages.error(request, error_text(exc))
        return redirect("money_detail", pk)
    messages.success(request, f"Документ {number} удалён: деньги вернулись на счёт, зачёт долга снят.")
    return redirect("finance_home")


def _money_side(money):
    """The right a money document needs: its cash desk's or its bank account's."""
    return CASH if money.account.kind == MoneyAccount.Kind.CASH else BANK


def _payment_split(money):
    """For a supplier payment: how much closed which debt and how much stayed as an advance."""
    if money.operation.effect != CashOperation.Effect.PAY_PARTY:
        return None
    rows = []
    used = Decimal("0")
    allocations = (
        Allocation.objects.filter(document=money.document, reversal_of__isnull=True)
        .select_related("we_owe__order__document", "we_owe__order__contract", "we_owe__document")
        .order_by("pk")
    )
    for allocation in allocations:
        debt = allocation.we_owe
        order = debt.order
        if order and order.specification_number:
            label = f"{order.contract.number} / спец. {order.specification_number}"
        elif order:
            label = order.document.number
        else:
            label = debt.memo or debt.document.number
        rows.append(
            {
                "label": label,
                "amount": allocation.amount,
                "url": reverse("purchase_detail", args=[order.pk]) if order else "",
            }
        )
        used += allocation.amount
    return {"rows": rows, "advance": money.amount - used}


@erp_page
@require_POST
def money_reverse(request, pk):
    money = get_object_or_404(
        MoneyDocument.objects.select_related("document", "operation", "account", "counter_account"), pk=pk
    )
    if not may_handle_money(request.user, money):
        return forbidden(request, _money_side(money))
    effective, note = cancel_request(request)
    if effective is None:
        return redirect("money_detail", money.pk)
    try:
        reverse_document(money.document, effective_date=effective, note=note, actor=request.user)
    except ValidationError as exc:
        messages.error(request, error_text(exc))
    else:
        messages.success(request, "Документ отменён. Деньги и зачёт долга возвращены как было.")
    return redirect("money_detail", money.pk)
