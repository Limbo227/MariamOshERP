"""Кассир: журналы «Поступления» и «Выплаты», займы и предприятия группы, денежный поток."""

from decimal import Decimal
from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from apps.core.models import Document, Party
from apps.core.services import record_opening
from apps.finance.cashflow import (
    KIND_LABELS,
    PAID_KINDS,
    journal,
    paid_kind,
    scope_accounts,
    scope_choices,
)
from apps.finance.models import CashOperation, ExpenseCategory, ExpenseGroup, OpenItem
from apps.finance.services import group_balance, loan_balance, record_money
from apps.ui.access import default_account, fit_accounts, may_handle_money, money_kinds
from apps.ui.cashforms import (
    GroupInForm,
    GroupOutForm,
    IncomeForm,
    LoanGiveForm,
    LoanReturnForm,
    OpeningDebtForm,
    WithholdForm,
    group_parties,
    next_url,
)
from apps.ui.fields import parse_day
from apps.ui.formatting import format_money
from apps.ui.http import erp_page, error_text, show_cancelled
from apps.ui.navigation import money_word
from apps.ui.sections import page_allowed

ZERO = Decimal("0")

# What the cashier can enter from each journal: (url name, label, extra query).
CREATE_OUT = (
    ("expense_create", "Расход по статье", {}),
    ("expense_create", "Собственнику", {"section": ExpenseGroup.Section.OWNER}),
    ("payment_create", "Оплата поставщику", {}),
    ("group_out_create", "Передача предприятию группы", {}),
    ("loan_give", "Выдача займа", {}),
    ("accountable_issue", "Выдача под отчёт", {}),
    ("deposit_create", "Взнос наличных в банк", {}),
    ("transfer_create", "Перемещение в другую кассу или банк", {}),
)
CREATE_IN = (
    ("customer_receipt_create", "От покупателя", {}),
    ("income_create", "Прочее поступление", {}),
    ("group_in_create", "От предприятия группы", {}),
    ("loan_return", "Возврат займа", {}),
    ("accountable_return", "Возврат подотчёта", {}),
    ("transfer_create", "Из банка или другой кассы", {"to": True}),
)


def _period(request):
    today = timezone.localdate()
    start = parse_day(request.GET.get("date_from"), today.replace(day=1))
    end = parse_day(request.GET.get("date_to"), today)
    return (end, start) if end < start else (start, end)


def _create_links(direction, chosen, back, user):
    single = chosen[0] if len(chosen) == 1 else None
    links = []
    for name, label, extra in CREATE_OUT if direction == "out" else CREATE_IN:
        if not page_allowed(name, user):
            continue
        query = {key: value for key, value in extra.items() if key != "to"}
        if single is not None:
            query["to" if extra.get("to") else "account"] = single.pk
        query["next"] = back
        links.append({"label": label, "url": f"{reverse(name)}?{urlencode(query)}"})
    return links


@erp_page
def cash_journal(request, direction):
    """«Поступления» or «Выплаты» of a cash desk for a period, with what each line was and the totals by kind."""
    accounts, choices = scope_choices(money_kinds(request.user))
    scope = request.GET.get("account", "")
    chosen = scope_accounts(scope, accounts)
    start, end = _period(request)
    cancelled = show_cancelled(request)
    rows = journal(chosen, start, end, direction=direction, cancelled=cancelled) if chosen else []
    by_kind = {}
    by_paid = {}
    for row in rows:
        by_kind[row["kind"]] = by_kind.get(row["kind"], ZERO) + row["amount"]
        if row["kind"] == "customers" and direction == "in":
            by_paid[paid_kind(row["money"])] = by_paid.get(paid_kind(row["money"]), ZERO) + row["amount"]
    kind = request.GET.get("kind", "")
    article = request.GET.get("article", "")
    group = request.GET.get("group", "")
    party = request.GET.get("party", "")
    paid = request.GET.get("paid", "") if request.GET.get("paid") in PAID_KINDS else ""
    q = (request.GET.get("q") or "").strip()
    if kind:
        rows = [row for row in rows if row["kind"] == kind]
    if paid:
        rows = [row for row in rows if row["kind"] == "customers" and paid_kind(row["money"]) == paid]
    if article.isdigit():
        rows = [row for row in rows if row["money"].expense_category_id == int(article)]
    if group.isdigit():
        rows = [
            row
            for row in rows
            if row["money"].expense_category_id and row["money"].expense_category.group_id == int(group)
        ]
    if party.isdigit():
        rows = [row for row in rows if row["money"].party_id == int(party)]
    if q:
        needle = q.lower()
        rows = [
            row
            for row in rows
            if needle in " ".join([row["what"], row["group"], row["who"] or "", row["note"] or "", row["number"]]).lower()
        ]
    total = sum((row["amount"] for row in rows), ZERO)
    params = request.GET.copy()
    for key in ("kind", "article", "group", "party", "paid"):
        params.pop(key, None)
    base = params.urlencode()
    kinds = [
        {"key": key, "label": KIND_LABELS[key], "amount": amount, "url": f"?{base}&kind={key}" if base else f"?kind={key}"}
        for key, amount in sorted(by_kind.items(), key=lambda pair: -pair[1])
    ]
    paid_cards = [
        {"key": key, "label": label, "amount": by_paid[key], "url": f"?{base}&kind=customers&paid={key}" if base else f"?kind=customers&paid={key}"}
        for key, label in PAID_KINDS.items()
        if key in by_paid
    ]
    filter_label = ""
    if article.isdigit():
        filter_label = ExpenseCategory.objects.filter(pk=article).values_list("name", flat=True).first() or ""
    elif group.isdigit():
        filter_label = ExpenseGroup.objects.filter(pk=group).values_list("name", flat=True).first() or ""
    elif party.isdigit():
        filter_label = Party.objects.filter(pk=party).values_list("name", flat=True).first() or ""
    elif kind:
        filter_label = KIND_LABELS.get(kind, "")
    if paid:
        filter_label = " · ".join(label for label in (PAID_KINDS[paid], filter_label) if label)
    heading = money_word("cash_in" if direction == "in" else "cash_out", request.user)
    return render(
        request,
        "ui/cash_journal.html",
        {
            "direction": direction,
            "heading": heading,
            "choices": choices,
            "scope": scope or (str(chosen[0].pk) if len(chosen) == 1 else ""),
            "chosen": chosen,
            "date_from": start,
            "date_to": end,
            "rows": rows,
            "total": total,
            "kinds": kinds,
            "kind": kind,
            "paid_cards": paid_cards,
            "paid": paid,
            "filter_label": filter_label,
            "clear_url": f"?{base}" if base else "?",
            "keep": [(key, request.GET[key]) for key in ("kind", "article", "group", "party", "paid") if request.GET.get(key)],
            "q": q,
            "cancelled": cancelled,
            "create": _create_links(direction, chosen, request.get_full_path(), request.user),
        },
    )


# ---------- New documents ----------

# url name → operation code, form, heading, explanation, button
DOCUMENTS = {
    "group_out_create": (
        "group-out",
        GroupOutForm,
        "Передача предприятию группы",
        "Наличные уходят в МПЗ, Комбикорм или другое наше предприятие. Это не расход: предприятие становится "
        "должно нам, пока не вернёт деньги или не будет зачёта.",
        "Передать",
    ),
    "group_in_create": (
        "group-in",
        GroupInForm,
        "Поступление от предприятия группы",
        "Деньги пришли из нашего предприятия: например, касса масла сдала выручку. Это не доход: "
        "уменьшается его долг нам или растёт наш долг ему.",
        "Принять",
    ),
    "loan_give": (
        "loan-give",
        LoanGiveForm,
        "Выдача займа",
        "Займ человеку под 0 %. Это не расход и не подотчёт: человек должен вернуть деньги в кассу "
        "или их удержат из зарплаты.",
        "Выдать",
    ),
    "loan_return": (
        "loan-return",
        LoanReturnForm,
        "Возврат займа",
        "Человек вернул займ наличными. Больше, чем он должен, принять нельзя.",
        "Принять возврат",
    ),
    "loan_withhold": (
        "loan-withhold",
        WithholdForm,
        "Удержание займа из зарплаты",
        "Часть зарплаты не выдали, а зачли в погашение займа. Деньги из кассы не уходят: займ уменьшается, "
        "а удержанная сумма входит в расход по статье — обычно «Зарплата». В кассе запишите только то, "
        "что выдали на руки.",
        "Удержать",
    ),
    "income_create": (
        "income",
        IncomeForm,
        "Прочее поступление",
        "Деньги, которые пришли не от покупателя, не от нашего предприятия и не возврат займа: аренда, "
        "личные деньги собственника, прочее.",
        "Провести",
    ),
}


def _initial(request):
    initial = {}
    for key in ("account", "party", "article"):
        if (request.GET.get(key) or "").isdigit():
            initial[key] = int(request.GET[key])
    if "account" not in initial:
        cash = default_account(request.user)
        if cash is not None:
            initial["account"] = cash.pk
    return initial


def _done_message(money):
    amount = f"{format_money(money.amount)} {money.account.currency}"
    effect = money.operation.effect
    if effect in (CashOperation.Effect.GROUP_OUT, CashOperation.Effect.GROUP_IN):
        balance = group_balance(money.party, money.account.currency)
        if balance > 0:
            state = f"{money.party.name} должен нам {format_money(balance)}."
        elif balance < 0:
            state = f"Мы должны {money.party.name} {format_money(-balance)}."
        else:
            state = f"С {money.party.name} рассчитались."
        return f"{money.operation.name} {money.document.number}: {amount}. {state}"
    if effect in (CashOperation.Effect.LOAN_OUT, CashOperation.Effect.LOAN_IN, CashOperation.Effect.LOAN_WITHHOLD):
        balance = loan_balance(money.party, money.account.currency)
        state = f"{money.party.name} должен {format_money(balance)}." if balance > 0 else f"Займ {money.party.name} закрыт."
        return f"{money.operation.name} {money.document.number}: {amount}. {state}"
    return f"{money.operation.name} {money.document.number}: {money.expense_category.name}, {amount}."


@erp_page
def cash_document_create(request, kind):
    code, form_class, heading, note, button = DOCUMENTS[kind]
    form = form_class(request.POST or None, initial=_initial(request))
    effect = CashOperation.objects.filter(code=code).values_list("effect", flat=True).first()
    fit_accounts(form, request.user, effect)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            operation = CashOperation.objects.get(code=code, active=True)
            money = record_money(
                operation=operation,
                account=data["account"],
                amount=data["amount"],
                effective_date=data["effective_date"],
                party=data.get("party"),
                expense_category=data.get("article"),
                counterparty=data.get("counterparty") or "",
                note=data.get("note") or "",
                actor=request.user,
            )
        except CashOperation.DoesNotExist:
            form.add_error(None, f"Операция «{heading}» не настроена. Выполните миграции.")
        except ValidationError as exc:
            form.add_error(None, error_text(exc))
        else:
            messages.success(request, _done_message(money))
            fallback = reverse("settlements") if kind in ("loan_withhold",) else f"{reverse('cash_book')}?account={money.account_id}"
            return redirect(next_url(request, fallback))
    return render(
        request,
        "ui/cash_form.html",
        {
            "form": form,
            "heading": heading,
            "note": note,
            "button": button,
            "cancel_url": next_url(request, reverse("cash_out" if kind in ("group_out_create", "loan_give") else "cash_in")),
        },
    )


# ---------- Займы и предприятия группы ----------


def _party_ledger(party, lane, user):
    """Every document of this party in this kind of settlement, with the balance after each one.

    A money document opens from the row only if the person may open it (another kind of account: no link).
    """
    items = (
        OpenItem.objects.filter(party=party, lane=lane)
        .select_related(
            "document",
            "document__money__operation",
            "document__money__account",
            "document__money__counter_account",
            "document__reverses",
        )
        .order_by("effective_date", "pk")
    )
    rows = []
    balance = ZERO
    for item in items:
        sign = 1 if item.side == OpenItem.Side.THEY_OWE else -1
        balance += sign * item.amount
        money = getattr(item.document, "money", None) if item.document.kind == Document.Kind.MONEY else None
        rows.append(
            {
                "item": item,
                "money": money if money is not None and may_handle_money(user, money) else None,
                "gave": item.amount if sign > 0 else None,
                "got": item.amount if sign < 0 else None,
                "balance": balance,
                "what": (money.operation.name if money else item.memo) or item.document.get_kind_display(),
                "note": item.document.note,
            }
        )
    return rows


@erp_page
def settlements(request):
    groups = []
    for party in group_parties():
        balance = group_balance(party)
        groups.append(
            {
                "party": party,
                "balance": balance,
                "owed": balance if balance > 0 else None,
                "owe": -balance if balance < 0 else None,
                "menu": [
                    {"label": "Передать деньги", "url": f"{reverse('group_out_create')}?party={party.pk}"},
                    {"label": "Принять деньги", "url": f"{reverse('group_in_create')}?party={party.pk}"},
                    {"label": "История", "url": f"{reverse('settlements')}?party={party.pk}&lane=GROUP"},
                ],
            }
        )
    loans = []
    people = Party.objects.filter(open_items__lane=OpenItem.Lane.LOAN).distinct().order_by("name")
    for party in people:
        balance = loan_balance(party)
        loans.append(
            {
                "party": party,
                "balance": balance,
                "menu": [
                    {"label": "Выдать ещё", "url": f"{reverse('loan_give')}?party={party.pk}"},
                    {"label": "Принять возврат", "url": f"{reverse('loan_return')}?party={party.pk}"},
                    {"label": "Удержать из зарплаты", "url": f"{reverse('loan_withhold')}?party={party.pk}"},
                    {"label": "История", "url": f"{reverse('settlements')}?party={party.pk}&lane=LOAN"},
                ],
            }
        )
    show_closed = request.GET.get("closed") == "1"
    if not show_closed:
        loans = [row for row in loans if row["balance"]]
    loans.sort(key=lambda row: -row["balance"])
    ledger = None
    chosen = request.GET.get("party", "")
    lane = request.GET.get("lane", "")
    if chosen.isdigit() and lane in (OpenItem.Lane.GROUP, OpenItem.Lane.LOAN):
        party = get_object_or_404(Party, pk=chosen)
        ledger = {
            "party": party,
            "lane": lane,
            "title": "Расчёты с предприятием группы" if lane == OpenItem.Lane.GROUP else "Займы",
            "rows": _party_ledger(party, lane, request.user),
        }
    return render(
        request,
        "ui/settlements.html",
        {
            "groups": groups,
            "loans": loans,
            "ledger": ledger,
            "show_closed": show_closed,
            "group_owed": sum((row["balance"] for row in groups if row["balance"] > 0), ZERO),
            "group_owe": -sum((row["balance"] for row in groups if row["balance"] < 0), ZERO),
            "loans_total": sum((row["balance"] for row in loans if row["balance"] > 0), ZERO),
        },
    )


@erp_page
def settlement_opening(request):
    initial = {"effective_date": timezone.localdate().replace(month=1, day=1)}
    if (request.GET.get("party") or "").isdigit():
        initial["party"] = int(request.GET["party"])
    if request.GET.get("lane") in (OpenItem.Lane.GROUP, OpenItem.Lane.LOAN):
        initial["lane"] = request.GET["lane"]
    form = OpeningDebtForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            record_opening(
                effective_date=data["effective_date"],
                parties=[{"party": data["party"], "side": data["side"], "lane": data["lane"], "amount": data["amount"]}],
                note=data.get("note") or "Начальный остаток",
                actor=request.user,
            )
        except ValidationError as exc:
            form.add_error(None, error_text(exc))
        else:
            messages.success(
                request,
                f"Начальный остаток записан: {data['party'].name}, {format_money(data['amount'])} "
                f"({dict(OpeningDebtForm.SIDES)[data['side']].lower()}).",
            )
            return redirect(f"{reverse('settlements')}?party={data['party'].pk}&lane={data['lane']}")
    return render(
        request,
        "ui/cash_form.html",
        {
            "form": form,
            "heading": "Начальный остаток: предприятие группы или займ",
            "note": "Долг, который был до начала работы в программе. Вводится один раз на дату начала учёта. "
            "Деньги в кассе от этого не меняются.",
            "button": "Записать остаток",
            "cancel_url": reverse("settlements"),
        },
    )


# ---------- Отчёт «Денежный поток» ----------


def _flow_tabs(accounts, scope):
    """Касса / Банк / Все on top, as far as the person has both; a single account stays in the list below."""
    kinds = {account.kind for account in accounts if account.currency == "KGS"}
    tabs = []
    if "CASH" in kinds:
        tabs.append(("cash", "Касса"))
    if "BANK" in kinds:
        tabs.append(("bank", "Банк"))
    if len(tabs) < 2:
        return []
    tabs.append(("all", "Все"))
    return [{"key": key, "label": label, "active": key == scope} for key, label in tabs]


@erp_page
def report_cashflow(request):
    from apps.finance.cashflow import cash_flow_by_month
    from apps.ui.export import csv_response, wants_file

    accounts, choices = scope_choices(money_kinds(request.user))
    scope = request.GET.get("account", "") or "all"
    chosen = scope_accounts(scope, accounts, default="all")
    start, end = _period(request)
    months_mode = request.GET.get("months") == "1"
    report = cash_flow_by_month(chosen, start, end)
    if wants_file(request):
        return csv_response(f"denezhnyi-potok-{start:%Y%m%d}-{end:%Y%m%d}", _cashflow_rows(report, chosen, start, end, months_mode))
    journal_base = {"account": scope, "date_from": start.isoformat(), "date_to": end.isoformat()}
    for side, name in ((report["money_in"], "cash_in"), (report["money_out"], "cash_out")):
        url = reverse(name)
        for section in side:
            section["url"] = f"{url}?{urlencode({**journal_base, 'kind': section['key']})}"
            for line in section["lines"]:
                _link(line, url, journal_base)
                for child in line.get("children", []):
                    _link(child, url, journal_base)
    params = request.GET.copy()
    params.pop("export", None)

    def query(**changes):
        copy = params.copy()
        for key, value in changes.items():
            if value:
                copy[key] = value
            else:
                copy.pop(key, None)
        return copy.urlencode()

    tabs = _flow_tabs(accounts, scope)
    for tab in tabs:
        tab["query"] = query(account=tab["key"])
    if tabs:
        choices = [*choices, ("bank", "Все банковские счета — KGS")]
    return render(
        request,
        "ui/report_cashflow.html",
        {
            "report": report,
            "sides": [
                (report["money_in"], "Поступления", report["total_in"], report["month_in"]),
                (report["money_out"], "Выбытие", report["total_out"], report["month_out"]),
            ],
            "choices": choices,
            "tabs": tabs,
            "scope": scope,
            "chosen": chosen,
            "date_from": start,
            "date_to": end,
            "months_mode": months_mode,
            "month_names": [_month_name(first) for first, _last in report["months"]],
            "months_query": query(months="" if months_mode else "1"),
            "export_query": query(export="csv"),
        },
    )


MONTH_NAMES = ("Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь")


def _month_name(day):
    return MONTH_NAMES[day.month - 1] + ("" if day.year == timezone.localdate().year else f" {day.year}")


def _cashflow_rows(report, chosen, start, end, months_mode):
    names = [_month_name(first) for first, _last in report["months"]] if months_mode else []
    out = [
        [f"Денежный поток: {', '.join(account.name for account in chosen)}, с {start:%d.%m.%Y} по {end:%d.%m.%Y}"],
        ["Статья", "Итого", *names],
        ["Остаток на начало", report["opening"], *(report["month_opening"] if months_mode else [])],
    ]
    for side, title, total, month_totals in (
        (report["money_in"], "Поступления", report["total_in"], report["month_in"]),
        (report["money_out"], "Выбытие", report["total_out"], report["month_out"]),
    ):
        out.append([title, total, *(month_totals if months_mode else [])])
        for section in side:
            out.append(["  " + section["label"], section["total"], *(section["months"] if months_mode else [])])
            for line in section["lines"]:
                out.append(["    " + line["label"], line["amount"], *(line["months"] if months_mode else [])])
                for child in line.get("children", []):
                    out.append(["      " + child["label"], child["amount"], *(child["months"] if months_mode else [])])
    out.append(["Остаток на конец", report["closing"], *(report["month_closing"] if months_mode else [])])
    return out


def _link(line, url, base):
    filters = {key: value for key, value in line.get("filters", {}).items() if value not in ("", None)}
    line["url"] = f"{url}?{urlencode({**base, **filters})}" if filters else ""
