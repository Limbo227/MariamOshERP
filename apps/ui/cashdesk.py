"""Касса и банк: кассовая книга, подотчёт, долги покупателей, выписки банка."""

from datetime import timedelta
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Max, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.core.models import Currency, Document, Party
from apps.finance.models import (
    BankLine,
    BankStatement,
    CashOperation,
    MoneyAccount,
    MoneyDocument,
    MoneyMove,
    OpenItem,
)
from apps.finance.queries import item_remaining, party_position
from apps.finance.services import recognize_accountable, record_money
from apps.finance.statements import (
    choices_for,
    delete_statement,
    deposit_operation,
    load_statement,
    match_lines,
    post_line,
    reconcile,
    reopen_line,
    skip_line,
    statement_lines,
    suggest,
)
from apps.procurement.models import Shipment
from apps.sales.models import Sale
from apps.ui.access import default_account, fit_accounts, may_handle_money, own_accounts
from apps.ui.cashforms import article_field, articles, next_url
from apps.ui.fields import StyledForm, date_field, money_field, parse_day
from apps.ui.formatting import format_money
from apps.ui.http import erp_page, error_text, pager, reversed_ids
from apps.ui.money import add_operation_choice


def _day(value, fallback):
    return parse_day(value, fallback)


def _accounts():
    return list(MoneyAccount.objects.filter(active=True).order_by("kind", "name"))


# ---------- Кассовая книга ----------


@erp_page
def cash_book(request):
    """Every movement of one cash desk or bank account for a period, with the balance after each line."""
    accounts = own_accounts(request.user, _accounts())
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
        cancelled = reversed_ids(move.document_id for move in moves)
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
                    "cancelled": move.document_id in cancelled,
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
    article = article_field("Статья расхода")
    amount = money_field("Сумма по чеку")
    effective_date = date_field("Дата")
    shipment = forms.ModelChoiceField(label="Поставка пшеницы", queryset=Shipment.objects.none(), required=False)
    note = forms.CharField(label="Основание", required=False, widget=forms.Textarea)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["advance"].queryset = _open_advances_qs()
        self.fields["advance"].label_from_instance = lambda item: (
            f"{item.party.name} — {item.document.number} от {item.effective_date:%d/%m/%Y}, "
            f"осталось {format_money(item_remaining(item))} {item.currency}"
        )
        self.fields["article"].queryset = articles()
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
    return (
        OpenItem.objects.filter(pk__in=ids)
        .select_related(
            "party",
            "document__money__operation",
            "document__money__account",
            "document__money__counter_account",
        )
        .order_by("effective_date", "pk")
    )


@erp_page
def accountable_list(request):
    rows = []
    for item in _open_advances_qs():
        money = getattr(item.document, "money", None)
        # An advance paid from an account the person does not keep is listed, but not opened.
        opens = money is not None and may_handle_money(request.user, money)
        rows.append({"item": item, "left": item_remaining(item), "money": money if opens else None})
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
        cash = default_account(request.user)
        if cash is not None:
            initial["account"] = cash.pk
    form = AdvanceForm(request.POST or None, initial=initial)
    fit_accounts(form, request.user, CashOperation.Effect.ACCOUNTABLE)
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
            return redirect(next_url(request, reverse("accountable_list")))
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
    initial = {"party": request.GET.get("party") or None}
    if (request.GET.get("account") or "").isdigit():
        initial["account"] = int(request.GET["account"])
    form = AdvanceForm(request.POST or None, initial=initial)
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
            return redirect(next_url(request, reverse("accountable_list")))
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
        lane = party_position(party)["receivable"].get(Currency.KGS, {})
        debt = lane.get("they_owe", Decimal("0"))
        advance = lane.get("we_owe", Decimal("0"))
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




# ---------- Выписки банка ----------


class StatementUploadForm(StyledForm):
    account = forms.ModelChoiceField(label="Счёт в банке", queryset=MoneyAccount.objects.none())
    file = forms.FileField(label="Файл выписки (.txt, формат 1С)")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["account"].queryset = MoneyAccount.objects.filter(active=True, kind=MoneyAccount.Kind.BANK).order_by(
            "currency", "name"
        )
        self.fields["account"].label_from_instance = lambda a: f"{a.name} — {a.currency}"
        self.fields["file"].widget.attrs["class"] = "mt-1 block text-sm"
        self.fields["file"].widget.attrs["accept"] = ".txt"


STATUS_ALL = "ALL"


def _statement_url(statement, status=""):
    url = f"{reverse('bank_statements')}?account={statement.account_id}&statement={statement.pk}"
    return f"{url}&status={status}" if status else url


@erp_page
def bank_statements(request):
    banks = list(MoneyAccount.objects.filter(active=True, kind=MoneyAccount.Kind.BANK).order_by("currency", "name"))
    upload = StatementUploadForm(request.POST or None, request.FILES or None)
    if request.method == "POST":
        if upload.is_valid():
            account = upload.cleaned_data["account"]
            source = upload.cleaned_data["file"]
            try:
                result = load_statement(account=account, raw=source.read(), filename=source.name)
            except ValidationError as exc:
                messages.error(request, f"Выписка «{source.name}» не загружена. {error_text(exc)}")
                return redirect(f"{reverse('bank_statements')}?account={account.pk}")
            statement = result["statement"]
            text = (
                f"Выписка {statement.date_from:%d/%m/%Y} — {statement.date_to:%d/%m/%Y} загружена: "
                f"новых строк {result['added']}, загружено раньше {result['known']}, "
                f"найдено в учёте {result['matched']}."
            )
            if result["warnings"]:
                messages.warning(request, text + " Проверьте файл: " + "; ".join(result["warnings"]) + ".")
            else:
                messages.success(request, text)
            return redirect(_statement_url(statement))
    chosen = request.GET.get("account", "")
    account = next((a for a in banks if str(a.pk) == chosen), banks[0] if banks else None)
    statements = list(BankStatement.objects.filter(account=account).order_by("-date_from", "-pk")) if account else []
    wanted = request.GET.get("statement", "")
    statement = next((s for s in statements if str(s.pk) == wanted), None)
    if statement is None and statements:
        statement = max(statements, key=lambda s: (s.loaded_at, s.pk))
    summary = []
    for item in statements:
        check = reconcile(item)
        summary.append(
            {
                "statement": item,
                "check": check,
                "menu": [
                    {"label": "Открыть", "url": _statement_url(item)},
                    {
                        "label": "Удалить выписку",
                        "url": reverse("bank_statement_delete", args=[item.pk]),
                        "post": True,
                        "danger": True,
                        "confirm": "Удалить загруженную выписку и её строки? Документы учёта не меняются. "
                        "Если из неё уже проведены документы, сначала удалите их.",
                    },
                ],
            }
        )
    check = next((row["check"] for row in summary if row["statement"] == statement), None)
    lines = BankLine.objects.none()
    counts = {}
    if statement is not None:
        base = statement_lines(statement)
        counts = {value: base.filter(status=value).count() for value in BankLine.Status.values}
        counts[STATUS_ALL] = sum(counts.values())
    status = request.GET.get("status") or (BankLine.Status.NEW if counts.get(BankLine.Status.NEW) else STATUS_ALL)
    if statement is not None:
        lines = statement_lines(statement)
        if status != STATUS_ALL:
            lines = lines.filter(status=status)
        lines = lines.select_related("account", "money__document").order_by("date", "pk")
    page, query = pager(request, lines, per_page=50)
    customers = list(Party.objects.filter(is_customer=True, active=True).order_by("name"))
    suppliers = list(Party.objects.filter(is_supplier=True, active=True).order_by("name"))
    spend = list(articles())
    all_accounts = _accounts()
    rows = []
    for line in page:
        new = line.status == BankLine.Status.NEW
        chosen_value, reason = suggest(line) if new else ("", "")
        rows.append(
            {
                "line": line,
                "suggested": chosen_value,
                "reason": reason,
                "groups": choices_for(line, customers=customers, suppliers=suppliers, articles=spend, accounts=all_accounts)
                if new
                else [],
            }
        )
    tabs = [{"value": STATUS_ALL, "label": "Все", "count": counts.get(STATUS_ALL, 0)}]
    tabs += [{"value": value, "label": label, "count": counts.get(value, 0)} for value, label in BankLine.Status.choices]
    return render(
        request,
        "ui/bank_statements.html",
        {
            "upload": upload,
            "banks": banks,
            "account": account,
            "summary": summary,
            "statement": statement,
            "check": check,
            "status": status,
            "status_tabs": tabs,
            "rows": rows,
            "page": page,
            "query": query,
        },
    )


def _back(line):
    if line.statement_id:
        return _statement_url(line.statement, BankLine.Status.NEW)
    return f"{reverse('bank_statements')}?account={line.account_id}"


@erp_page
@require_POST
def bank_line_post(request, pk):
    line = get_object_or_404(BankLine.objects.select_related("statement"), pk=pk)
    try:
        post_line(line, request.POST.get("choice") or "", actor=request.user)
    except ValidationError as exc:
        messages.error(request, f"Строка {line.date:%d/%m/%Y} на {format_money(line.amount)}: {error_text(exc)}")
    else:
        messages.success(request, f"Строка {line.date:%d/%m/%Y} на {format_money(line.amount)} проведена.")
    return redirect(_back(line))


@erp_page
@require_POST
def bank_line_skip(request, pk):
    line = get_object_or_404(BankLine.objects.select_related("statement"), pk=pk)
    try:
        skip_line(line, actor=request.user)
    except ValidationError as exc:
        messages.error(request, error_text(exc))
    return redirect(_back(line))


@erp_page
@require_POST
def bank_line_reopen(request, pk):
    line = get_object_or_404(BankLine.objects.select_related("statement"), pk=pk)
    try:
        reopen_line(line)
    except ValidationError as exc:
        messages.error(request, error_text(exc))
    return redirect(_back(line))


@erp_page
@require_POST
def bank_post_suggested(request):
    statement = get_object_or_404(BankStatement.objects.select_related("account"), pk=request.POST.get("statement") or 0)
    lines = list(statement_lines(statement).filter(status=BankLine.Status.NEW).order_by("date", "pk"))
    found = match_lines(lines)
    posted = failed = 0
    problems = []
    for line in lines:
        line.refresh_from_db()
        if line.status != BankLine.Status.NEW:
            continue
        choice, _reason = suggest(line)
        if not choice:
            continue
        try:
            post_line(line, choice, actor=request.user)
        except ValidationError as exc:
            failed += 1
            if len(problems) < 3:
                problems.append(f"{line.date:%d/%m/%Y} {format_money(line.amount)}: {error_text(exc)}")
        else:
            posted += 1
    text = f"Найдено в учёте: {found}. Проведено распознанных строк: {posted}."
    if failed:
        text += f" Не прошли: {failed} — " + "; ".join(problems)
    messages.success(request, text) if not failed else messages.warning(request, text)
    return redirect(_statement_url(statement))


@erp_page
@require_POST
def bank_statement_delete(request, pk):
    statement = get_object_or_404(BankStatement.objects.select_related("account"), pk=pk)
    account_id = statement.account_id
    label = f"{statement.date_from:%d/%m/%Y} — {statement.date_to:%d/%m/%Y}"
    try:
        delete_statement(statement)
    except ValidationError as exc:
        messages.error(request, error_text(exc))
        return redirect(_statement_url(statement))
    messages.success(request, f"Выписка {label} и её строки удалены. Документы учёта не изменились.")
    return redirect(f"{reverse('bank_statements')}?account={account_id}")


# ---------- Взнос наличных в банк ----------


class DepositForm(StyledForm):
    account = forms.ModelChoiceField(label="Из кассы", queryset=MoneyAccount.objects.none())
    counter_account = forms.ModelChoiceField(label="На счёт в банке", queryset=MoneyAccount.objects.none())
    amount = money_field("Сумма")
    effective_date = date_field("Дата")
    counterparty = forms.CharField(label="Кто вносил", required=False, max_length=200)
    note = forms.CharField(label="Комментарий", required=False, widget=forms.Textarea)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        accounts = MoneyAccount.objects.filter(active=True).order_by("currency", "name")
        self.fields["account"].queryset = accounts.filter(kind=MoneyAccount.Kind.CASH)
        self.fields["counter_account"].queryset = accounts.filter(kind=MoneyAccount.Kind.BANK)
        self.fields["account"].label_from_instance = lambda a: f"{a.name} — {a.currency}"
        self.fields["counter_account"].label_from_instance = lambda a: f"{a.name} — {a.currency}"
        self.fields["counterparty"].widget.attrs["placeholder"] = "Например: Тагайкулов М.К."
        add_operation_choice(
            self,
            CashOperation.Effect.TRANSFER,
            "deposit-to-bank",
            source_kind=MoneyAccount.Kind.CASH,
            destination_kind=MoneyAccount.Kind.BANK,
        )

    def clean(self):
        cleaned = super().clean()
        cash, bank = cleaned.get("account"), cleaned.get("counter_account")
        if cash and bank and cash.currency != bank.currency:
            self.add_error("counter_account", "Касса и счёт должны быть в одной валюте.")
        return cleaned


def deposit_initial(request):
    initial = {}
    cash = None
    if (request.GET.get("account") or "").isdigit():
        cash = MoneyAccount.objects.filter(pk=request.GET["account"], kind=MoneyAccount.Kind.CASH).first()
    if cash is None:
        cash = MoneyAccount.objects.filter(active=True, kind=MoneyAccount.Kind.CASH).order_by("pk").first()
    if cash is not None:
        initial["account"] = cash.pk
        bank = (
            MoneyAccount.objects.filter(active=True, kind=MoneyAccount.Kind.BANK, currency=cash.currency).order_by("pk").first()
        )
        if bank is not None:
            initial["counter_account"] = bank.pk
    return initial


@erp_page
def deposit_create(request):
    form = DepositForm(request.POST or None, initial=deposit_initial(request))
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            money = record_money(
                operation=data.get("operation") or deposit_operation(),
                account=data["account"],
                counter_account=data["counter_account"],
                amount=data["amount"],
                effective_date=data["effective_date"],
                counterparty=data.get("counterparty") or "",
                note=data.get("note") or "",
                actor=request.user,
            )
        except ValidationError as exc:
            form.add_error(None, error_text(exc))
        else:
            messages.success(
                request,
                f"Взнос наличных {money.document.number}: {format_money(money.amount)} {money.account.currency} "
                f"из «{money.account.name}» на «{money.counter_account.name}». Это не расход и не приход.",
            )
            return redirect(next_url(request, f"{reverse('cash_book')}?account={money.account_id}"))
    return render(
        request,
        "ui/cash_form.html",
        {
            "form": form,
            "cancel_url": next_url(request, reverse("cash_out")),
            "heading": "Взнос наличных в банк",
            "note": "Наличные из кассы вносятся на счёт в банке. Это перевод между своими деньгами — не расход и не приход. "
            "Когда загрузите выписку, строка «Пополнение счёта» на ту же дату и сумму найдётся в учёте сама.",
            "button": "Провести взнос",
        },
    )
