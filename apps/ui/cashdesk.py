"""Касса и банк: кассовая книга, подотчёт, долги покупателей."""

from datetime import date, timedelta
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Max, Sum
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from apps.core.models import Currency, Document, Party
from apps.finance.models import (
    CashOperation,
    ExpenseCategory,
    MoneyAccount,
    MoneyDocument,
    MoneyMove,
    OpenItem,
)
from apps.finance.queries import item_remaining, party_amount
from apps.finance.services import recognize_accountable, record_money
from apps.procurement.models import Shipment
from apps.sales.models import Sale
from apps.ui.fields import StyledForm, date_field, money_field
from apps.ui.formatting import format_money
from apps.ui.http import erp_page, error_text


def _day(value, fallback):
    try:
        return date.fromisoformat(value) if value else fallback
    except ValueError:
        return fallback


def _accounts():
    return list(MoneyAccount.objects.filter(active=True).order_by("kind", "name"))


# ---------- Кассовая книга ----------


@erp_page
def cash_book(request):
    """Every movement of one cash desk or bank account for a period, with the balance after each line."""
    accounts = _accounts()
    chosen = request.GET.get("account", "")
    account = next((a for a in accounts if str(a.pk) == chosen), None)
    if account is None:
        account = next((a for a in accounts if a.kind == MoneyAccount.Kind.CASH), accounts[0] if accounts else None)
    today = timezone.localdate()
    date_from = _day(request.GET.get("date_from"), today)
    date_to = _day(request.GET.get("date_to"), today)
    if date_to < date_from:
        date_from, date_to = date_to, date_from
    rows = []
    opening = income = spent = Decimal("0")
    if account is not None:
        opening = (
            MoneyMove.objects.filter(account=account, effective_date__lt=date_from).aggregate(total=Sum("amount_delta"))[
                "total"
            ]
            or Decimal("0")
        )
        moves = list(
            MoneyMove.objects.filter(account=account, effective_date__gte=date_from, effective_date__lte=date_to)
            .select_related("document", "document__reverses", "operation")
            .order_by("effective_date", "pk")
        )
        money = {
            row.document_id: row
            for row in MoneyDocument.objects.filter(document_id__in={move.document_id for move in moves}).select_related(
                "party", "expense_category", "counter_account", "account", "sale__document"
            )
        }
        balance = opening
        for move in moves:
            doc = money.get(move.document_id)
            balance += move.amount_delta
            if move.amount_delta > 0:
                income += move.amount_delta
            else:
                spent -= move.amount_delta
            if move.document.kind == Document.Kind.REVERSAL:
                what, who = f"Отмена {move.document.reverses.number}", ""
            elif move.document.kind == Document.Kind.OPENING:
                what, who = "Начальный остаток", ""
            elif doc is None:
                what, who = move.document.get_kind_display(), ""
            else:
                what = doc.expense_category.name if doc.expense_category_id else doc.operation.name
                if doc.party_id:
                    who = doc.party.name
                elif doc.counter_account_id:
                    other = doc.counter_account if doc.account_id == account.pk else doc.account
                    who = f"{'→' if move.amount_delta < 0 else '←'} {other.name}"
                else:
                    who = doc.counterparty
            rows.append(
                {
                    "move": move,
                    "money": doc,
                    "what": what,
                    "who": who,
                    "basis": (doc.sale.document.number if doc and doc.sale_id else "") or move.document.note,
                    "income": move.amount_delta if move.amount_delta > 0 else None,
                    "spent": -move.amount_delta if move.amount_delta < 0 else None,
                    "balance": balance,
                }
            )
    return render(
        request,
        "ui/cash_book.html",
        {
            "accounts": accounts,
            "account": account,
            "date_from": date_from,
            "date_to": date_to,
            "opening": opening,
            "income": income,
            "spent": spent,
            "closing": opening + income - spent,
            "rows": rows,
            "yesterday": date_from - timedelta(days=1),
            "tomorrow": date_to + timedelta(days=1),
        },
    )


# ---------- Подотчёт ----------


class AdvanceForm(StyledForm):
    party = forms.ModelChoiceField(label="Сотрудник", queryset=Party.objects.none())
    account = forms.ModelChoiceField(label="Откуда", queryset=MoneyAccount.objects.none())
    amount = money_field("Сумма")
    effective_date = date_field("Дата")
    note = forms.CharField(label="На что", required=False, widget=forms.Textarea)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["party"].queryset = Party.objects.filter(is_employee=True, active=True).order_by("name")
        self.fields["party"].help_text = "Нет в списке — добавьте в Справочники → Контрагенты с отметкой «Сотрудник»."
        self.fields["account"].queryset = MoneyAccount.objects.filter(active=True).order_by("kind", "name")
        self.fields["account"].label_from_instance = lambda a: f"{a.name} — {a.currency}"


class ReportForm(StyledForm):
    advance = forms.ModelChoiceField(label="Из какого подотчёта", queryset=OpenItem.objects.none())
    article = forms.ModelChoiceField(label="Статья расхода", queryset=ExpenseCategory.objects.none())
    amount = money_field("Сумма по чеку")
    effective_date = date_field("Дата")
    shipment = forms.ModelChoiceField(label="Поставка пшеницы", queryset=Shipment.objects.none(), required=False)
    note = forms.CharField(label="Основание", required=False, widget=forms.Textarea)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["advance"].queryset = _open_advances_qs()
        self.fields["advance"].label_from_instance = lambda item: (
            f"{item.party.name} — {item.document.number} от {item.effective_date:%d.%m.%Y}, "
            f"осталось {format_money(item_remaining(item))} {item.currency}"
        )
        self.fields["article"].queryset = ExpenseCategory.objects.filter(active=True).order_by("name")
        self.fields["shipment"].queryset = Shipment.objects.select_related("order__contract").order_by("-pk")
        self.fields["shipment"].label_from_instance = lambda s: f"Поставка №{s.pk}" + (
            f" ({s.order.contract.number} / {s.order.specification_number})" if s.order.contract_id else ""
        )
        self.fields["shipment"].empty_label = "Не относится к поставке"


def _open_advances_qs():
    ids = [
        item.pk
        for item in OpenItem.objects.filter(lane=OpenItem.Lane.ACCOUNTABLE, side=OpenItem.Side.THEY_OWE)
        if item_remaining(item) > 0
    ]
    return OpenItem.objects.filter(pk__in=ids).select_related("party", "document").order_by("effective_date", "pk")


@erp_page
def accountable_list(request):
    rows = []
    for item in _open_advances_qs():
        rows.append({"item": item, "left": item_remaining(item)})
    by_person = {}
    for row in rows:
        key = (row["item"].party, row["item"].currency)
        by_person[key] = by_person.get(key, Decimal("0")) + row["left"]
    return render(
        request,
        "ui/accountable_list.html",
        {"rows": rows, "totals": [{"party": p, "currency": c, "left": v} for (p, c), v in by_person.items()]},
    )


def _operation(code, name):
    operation = CashOperation.objects.filter(code=code, active=True).first()
    if operation is None:
        raise ValidationError(f"Операция «{name}» не настроена.")
    return operation


@erp_page
def accountable_issue(request):
    initial = {}
    if (request.GET.get("account") or "").isdigit():
        initial["account"] = int(request.GET["account"])
    else:
        cash = MoneyAccount.objects.filter(active=True, kind=MoneyAccount.Kind.CASH).order_by("pk").first()
        if cash is not None:
            initial["account"] = cash.pk
    form = AdvanceForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            money = record_money(
                operation=_operation("accountable-advance", "Выдача под отчёт"),
                account=data["account"],
                amount=data["amount"],
                effective_date=data["effective_date"],
                party=data["party"],
                note=data.get("note") or "",
                actor=request.user,
            )
        except ValidationError as exc:
            form.add_error(None, error_text(exc))
        else:
            messages.success(request, f"Выдано под отчёт {money.party.name}: {format_money(money.amount)} {money.account.currency}.")
            return redirect("accountable_list")
    return render(
        request,
        "ui/cash_form.html",
        {
            "form": form,
            "heading": "Выдача под отчёт",
            "note": "Деньги уходят из кассы или с банка к сотруднику. Потом он отчитывается чеками (расход по статье) или возвращает остаток.",
            "button": "Выдать",
        },
    )


@erp_page
def accountable_report(request):
    initial = {}
    if (request.GET.get("advance") or "").isdigit():
        initial["advance"] = int(request.GET["advance"])
    form = ReportForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            money = recognize_accountable(
                advance=data["advance"],
                operation=_operation("expense", "Расход по статье"),
                amount=data["amount"],
                effective_date=data["effective_date"],
                shipment=data.get("shipment"),
                note=data.get("note") or "",
                actor=request.user,
                expense_category=data["article"],
            )
        except ValidationError as exc:
            form.add_error(None, error_text(exc))
        else:
            messages.success(request, f"Расход из подотчёта {money.party.name} записан: {money.expense_category.name}, {format_money(money.amount)}.")
            return redirect("accountable_list")
    return render(
        request,
        "ui/cash_form.html",
        {
            "form": form,
            "heading": "Отчёт по подотчёту",
            "note": "Сотрудник потратил выданные деньги: запишите расход по статье. Касса не меняется — деньги ушли, когда их выдали.",
            "button": "Записать расход",
        },
    )


@erp_page
def accountable_return(request):
    form = AdvanceForm(request.POST or None, initial={"party": request.GET.get("party") or None})
    form.fields["account"].label = "Куда вернул"
    form.fields["note"].label = "Комментарий"
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            money = record_money(
                operation=_operation("accountable-return", "Возврат подотчёта"),
                account=data["account"],
                amount=data["amount"],
                effective_date=data["effective_date"],
                party=data["party"],
                note=data.get("note") or "",
                actor=request.user,
            )
        except ValidationError as exc:
            form.add_error(None, error_text(exc))
        else:
            messages.success(request, f"Возврат подотчёта от {money.party.name}: {format_money(money.amount)} в {money.account.name}.")
            return redirect("accountable_list")
    return render(
        request,
        "ui/cash_form.html",
        {"form": form, "heading": "Возврат подотчёта", "note": "Сотрудник вернул неизрасходованные деньги.", "button": "Принять возврат"},
    )


# ---------- Покупатели и долги ----------


@erp_page
def customer_debts(request):
    month_start = timezone.localdate().replace(day=1)
    rows = []
    for party in Party.objects.filter(is_customer=True, active=True).order_by("name"):
        debt = party_amount(party, "receivable", "they_owe", Currency.KGS)
        advance = party_amount(party, "receivable", "we_owe", Currency.KGS)
        sales = Sale.objects.filter(customer=party, document__reversal__isnull=True)
        last_sale = sales.aggregate(last=Max("document__effective_date"))["last"]
        month = (
            sales.filter(document__effective_date__gte=month_start).aggregate(total=Sum("lines__amount"))["total"]
            or Decimal("0")
        )
        last_payment = MoneyDocument.objects.filter(
            party=party, operation__effect=CashOperation.Effect.RECEIVE_FROM_PARTY, document__reversal__isnull=True
        ).aggregate(last=Max("document__effective_date"))["last"]
        rows.append(
            {
                "party": party,
                "debt": debt,
                "advance": advance,
                "last_sale": last_sale,
                "last_payment": last_payment,
                "days": (timezone.localdate() - last_payment).days if last_payment else None,
                "month": month,
                "menu": [
                    {"label": "Принять оплату", "url": f"{reverse('customer_receipt_create')}?party={party.pk}"},
                    {"label": "Новая продажа", "url": f"{reverse('sale_create')}?customer={party.pk}"},
                    {"label": "Продажи покупателя", "url": f"{reverse('sale_list')}?customer={party.pk}"},
                ],
            }
        )
    q = (request.GET.get("q") or "").strip().lower()
    if q:
        rows = [row for row in rows if q in row["party"].name.lower()]
    only = request.GET.get("only") or ""
    if only == "debt":
        rows = [row for row in rows if row["debt"]]
    rows.sort(key=lambda row: row["debt"], reverse=True)
    return render(
        request,
        "ui/customer_debts.html",
        {
            "rows": rows,
            "q": request.GET.get("q") or "",
            "only": only,
            "total": sum((row["debt"] for row in rows), Decimal("0")),
            "advance": sum((row["advance"] for row in rows), Decimal("0")),
        },
    )

