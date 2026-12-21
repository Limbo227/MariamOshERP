"""Money of a period by what it was.

The cash journals («Поступления», «Выплаты») and the report «Денежный поток» use one classification:
the kind of operation first, then the article's group for expenses. Transfers between the accounts
being looked at are left out: they are neither income nor spending.

A cancelled document stays on the side of the document it cancels, with the opposite sign, so a
period still adds up: opening + money in − money out = closing.

Two documents move no money but change what it was spent on: an expense reported by an employee
from money given «под отчёт», and a loan withheld from salary. In the report they move the amount
from «Под отчёт» or «Займы» to the article, so the article shows the whole expense.
"""

from decimal import Decimal

from django.db.models import Q, Sum

from apps.core.models import Document
from apps.finance.models import (
    GROUP_EFFECTS,
    CashOperation,
    ExpenseGroup,
    MoneyAccount,
    MoneyDocument,
    MoneyMove,
)

ZERO = Decimal("0")
Effect = CashOperation.Effect

KIND_LABELS = {
    "customers": "Покупатели",
    "suppliers": "Поставщики",
    "expenses": "Расходы предприятия",
    "investment": "Вложения",
    "owner": "Собственник",
    "income": "Прочие поступления",
    "group": "Предприятия группы",
    "loans": "Займы",
    "accountable": "Под отчёт",
    "transfers": "Перемещения",
    "exchange": "Обмен валюты",
    "opening": "Начальные остатки",
    "other": "Прочее",
}
IN_ORDER = ("customers", "income", "group", "loans", "accountable", "transfers", "exchange", "opening", "other")
OUT_ORDER = ("suppliers", "expenses", "investment", "owner", "group", "loans", "accountable", "transfers", "exchange", "other")
SECTION_KIND = {
    ExpenseGroup.Section.OPERATING: "expenses",
    ExpenseGroup.Section.INVESTMENT: "investment",
    ExpenseGroup.Section.OWNER: "owner",
    ExpenseGroup.Section.INCOME: "income",
}
MONEY_RELATED = ("operation", "account", "counter_account", "party", "expense_category__group", "sale__document")


def kind_of(money):
    """Which part of the journals and the report this money document falls in."""
    effect = money.operation.effect
    if effect == Effect.RECEIVE_FROM_PARTY:
        return "customers"
    if effect == Effect.PAY_PARTY:
        return "suppliers"
    if effect in (Effect.PAY_EXPENSE, Effect.SHIPMENT_EXPENSE, Effect.INCOME):
        return article_kind(money.expense_category)
    if effect in GROUP_EFFECTS:
        return "group"
    if effect in (Effect.LOAN_OUT, Effect.LOAN_IN, Effect.LOAN_WITHHOLD, Effect.BORROW, Effect.REPAY):
        return "loans"
    if effect in (Effect.ACCOUNTABLE, Effect.ACCOUNTABLE_RETURN):
        return "accountable"
    if effect == Effect.TRANSFER:
        return "transfers"
    if effect == Effect.CONVERT:
        return "exchange"
    return "other"


# Money from a customer: taken in the sale itself, or later, for a debt or ahead (an advance).
PAID_KINDS = {"sale": "Оплата при продаже", "debt": "Погашение долга и аванс"}


def paid_kind(money):
    return "sale" if money.sale_id else "debt"


def article_kind(article):
    if article is None or article.group_id is None:
        return "expenses"
    return SECTION_KIND.get(article.group.section, "expenses")


def is_out(move):
    """Money going out, or the cancellation of money that went out."""
    return (move.amount_delta < 0) != (move.document.kind == Document.Kind.REVERSAL)


def side_amount(move):
    """The amount as it counts on its side: a cancellation is negative."""
    return -move.amount_delta if is_out(move) else move.amount_delta


def _source_id(document):
    return document.reverses_id if document.kind == Document.Kind.REVERSAL else document.pk


def _moves(accounts, start, end):
    return (
        MoneyMove.objects.filter(account__in=accounts, effective_date__gte=start, effective_date__lte=end)
        .select_related("document", "document__reverses", "account")
        .order_by("effective_date", "pk")
    )


def _money_for(moves):
    ids = {_source_id(move.document) for move in moves}
    return {row.document_id: row for row in MoneyDocument.objects.filter(document_id__in=ids).select_related(*MONEY_RELATED)}


def _internal(money, account_ids):
    return bool(money and money.counter_account_id and money.account_id in account_ids and money.counter_account_id in account_ids)


def describe(money, move):
    """What the line is and who it is from or to, as the cashier says it."""
    kind = kind_of(money)
    article = money.expense_category
    if kind in ("expenses", "investment", "owner", "income") and article is not None:
        what = article.name
        group = article.group.name if article.group_id else ""
    elif kind == "customers" and not is_out(move):
        # As 1C names it: money taken with the sale, or money that came later for a debt or ahead.
        what = PAID_KINDS[paid_kind(money)]
        group = f"по продаже {money.sale.document.number}" if money.sale_id else ""
    else:
        what = money.operation.name
        group = ""
    if money.party_id:
        who = money.party.name
    elif money.counter_account_id:
        other = money.counter_account if money.account_id == move.account_id else money.account
        arrow = "→" if is_out(move) else "←"
        who = f"{arrow} {other.name}"
    else:
        who = money.counterparty
    return {"kind": kind, "what": what, "group": group, "who": who}


# ---------- Journals ----------


def journal(accounts, start, end, *, direction, cancelled=False):
    """Rows of «Поступления» (direction «in») or «Выплаты» («out») for these accounts and days.

    Without ``cancelled`` a cancelled document and its cancellation are both left out.
    """
    account_ids = {account.pk for account in accounts}
    moves = [
        move
        for move in _moves(accounts, start, end).exclude(document__kind=Document.Kind.OPENING)
        if is_out(move) == (direction == "out")
    ]
    reversed_ids = set(
        Document.objects.filter(reverses_id__in={move.document_id for move in moves}).values_list("reverses_id", flat=True)
    )
    if not cancelled:
        moves = [
            move
            for move in moves
            if move.document.kind != Document.Kind.REVERSAL and move.document_id not in reversed_ids
        ]
    money = _money_for(moves)
    rows = []
    for move in moves:
        doc = money.get(_source_id(move.document))
        if doc is None or _internal(doc, account_ids):
            continue
        reversal = move.document.kind == Document.Kind.REVERSAL
        row = describe(doc, move)
        row.update(
            {
                "move": move,
                "money": doc,
                "date": move.effective_date,
                "number": move.document.number,
                "amount": side_amount(move),
                "note": f"Отмена {move.document.reverses.number}" if reversal else move.document.note,
                "is_reversal": reversal,
                "cancelled": move.document_id in reversed_ids,
            }
        )
        rows.append(row)
    return rows


# ---------- Report «Денежный поток» ----------


class Heading:
    """A heading over lines that is not a group of articles: «Оплата при продаже», «Погашение долга»."""

    def __init__(self, pk, name, position, filters=None):
        self.pk = pk
        self.name = name
        self.position = position
        self.filters = filters or {}


AT_SALE = Heading("at-sale", "Оплата при продаже", 0, {"kind": "customers", "paid": "sale"})
REPAID = Heading("repaid", "Погашение долга и авансы", 1, {"kind": "customers", "paid": "debt"})


class _Side:
    def __init__(self, order):
        self.sections = {key: {"key": key, "label": KIND_LABELS[key], "total": ZERO, "lines": {}} for key in order}
        self.order = order

    def add(self, kind, label, amount, *, group=None, filters=None, position=0, note=""):
        section = self.sections[kind]
        section["total"] += amount
        lines = section["lines"]
        if group is not None:
            filters_of_group = group.filters if isinstance(group, Heading) else {"group": group.pk}
            parent = lines.setdefault(
                ("group", group.pk),
                {"label": group.name, "amount": ZERO, "children": {}, "position": group.position, "filters": filters_of_group},
            )
            parent["amount"] += amount
            lines = parent["children"]
        line = lines.setdefault(label, {"label": label, "amount": ZERO, "filters": filters or {}, "position": position, "note": note})
        line["amount"] += amount

    def result(self):
        out = []
        for key in self.order:
            section = self.sections[key]
            lines = [line for line in section["lines"].values() if line["amount"]]
            for line in lines:
                if "children" in line:
                    line["children"] = sorted(
                        (child for child in line["children"].values() if child["amount"]),
                        key=lambda child: -child["amount"],
                    )
            lines.sort(key=lambda line: (line.get("position", 0), -line["amount"]))
            if lines or section["total"]:
                out.append({"key": key, "label": section["label"], "total": section["total"], "lines": lines})
        return out


def _line(side, money, move, value):
    kind = kind_of(money)
    out = is_out(move)
    article = money.expense_category
    if kind in ("expenses", "investment", "owner", "income"):
        label = article.name if article is not None else money.operation.name
        group = article.group if kind == "expenses" and article is not None and article.group_id else None
        side.add(kind, label, value, group=group, filters={"kind": kind, "article": article.pk if article else ""})
    elif kind == "customers":
        # Money taken with the sale, and money that came later and paid off a debt (or ahead, as an advance):
        # under each, the customers.
        heading = AT_SALE if money.sale_id else REPAID
        name = money.party.name if money.party_id else "—"
        filters = {"kind": kind, "paid": paid_kind(money), "party": money.party_id or ""}
        side.add(kind, name, value, group=heading, filters=filters)
    elif kind in ("suppliers", "group", "loans"):
        side.add(kind, money.party.name if money.party_id else "—", value, filters={"kind": kind, "party": money.party_id or ""})
    elif kind == "accountable":
        label = "Выдано под отчёт" if out else "Возврат подотчёта"
        side.add(kind, label, value, filters={"kind": kind})
    elif kind in ("transfers", "exchange"):
        other = money.counter_account if money.account_id == move.account_id else money.account
        label = f"В «{other.name}»" if out else f"Из «{other.name}»"
        side.add(kind, label, value, filters={"kind": kind})
    else:
        side.add("other", money.operation.name, value)


def _reclassified(accounts, start, end):
    """Expenses reported from «под отчёт» and loans withheld from salary in these days: (money, sign)."""
    base = Q(operation__effect=Effect.LOAN_WITHHOLD) | Q(operation__effect=Effect.PAY_EXPENSE, party__isnull=False)
    rows = []
    for money in MoneyDocument.objects.filter(
        base,
        account__in=accounts,
        document__state=Document.State.POSTED,
        document__effective_date__gte=start,
        document__effective_date__lte=end,
    ).select_related(*MONEY_RELATED):
        rows.append((money, 1))
    cancels = Document.objects.filter(
        kind=Document.Kind.REVERSAL,
        state=Document.State.POSTED,
        effective_date__gte=start,
        effective_date__lte=end,
        reverses__money__account__in=accounts,
    ).filter(
        Q(reverses__money__operation__effect=Effect.LOAN_WITHHOLD)
        | Q(reverses__money__operation__effect=Effect.PAY_EXPENSE, reverses__money__party__isnull=False)
    )
    for document in cancels.select_related("reverses"):
        money = MoneyDocument.objects.select_related(*MONEY_RELATED).get(document_id=document.reverses_id)
        rows.append((money, -1))
    return rows


def cash_flow(accounts, start, end):
    """The report «Денежный поток»: opening, money in and out by sections and lines, closing."""
    accounts = list(accounts)
    account_ids = {account.pk for account in accounts}
    opening = (
        MoneyMove.objects.filter(account__in=accounts, effective_date__lt=start).aggregate(total=Sum("amount_delta"))["total"]
        or ZERO
    )
    moves = list(_moves(accounts, start, end))
    money = _money_for(moves)
    side_in, side_out = _Side(IN_ORDER), _Side(OUT_ORDER)
    for move in moves:
        side = side_out if is_out(move) else side_in
        value = side_amount(move)
        source = move.document.reverses if move.document.kind == Document.Kind.REVERSAL else move.document
        if source.kind == Document.Kind.OPENING:
            side.add("opening" if side is side_in else "other", "Начальные остатки", value)
            continue
        doc = money.get(source.pk)
        if doc is None:
            side.add("other", source.get_kind_display(), value)
            continue
        if _internal(doc, account_ids):
            continue
        _line(side, doc, move, value)
    for doc, sign in _reclassified(accounts, start, end):
        amount = doc.amount * sign
        article = doc.expense_category
        kind = article_kind(article)
        group = article.group if kind == "expenses" and article is not None and article.group_id else None
        label = article.name if article is not None else doc.operation.name
        side_out.add(kind, label, amount, group=group, filters={"kind": kind, "article": article.pk if article else ""})
        if doc.operation.effect == Effect.LOAN_WITHHOLD:
            side_out.add("loans", doc.party.name, -amount, filters={"kind": "loans", "party": doc.party_id})
        else:
            side_out.add("accountable", "Израсходовано по отчётам", -amount, position=1)
    money_in = side_in.result()
    money_out = side_out.result()
    total_in = sum((section["total"] for section in money_in), ZERO)
    total_out = sum((section["total"] for section in money_out), ZERO)
    return {
        "opening": opening,
        "money_in": money_in,
        "money_out": money_out,
        "total_in": total_in,
        "total_out": total_out,
        "closing": opening + total_in - total_out,
    }


def months_of(start, end):
    """[(first day, last day)] of every month the period touches, cut to the period."""
    import calendar
    from datetime import date

    result = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        first = max(start, date(year, month, 1))
        last = min(end, date(year, month, calendar.monthrange(year, month)[1]))
        result.append((first, last))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return result


def cash_flow_by_month(accounts, start, end):
    """The report for the period, and in every section and line the amount of each month beside the total."""
    accounts = list(accounts)
    report = cash_flow(accounts, start, end)
    months = months_of(start, end)
    parts = [cash_flow(accounts, first, last) for first, last in months]

    def amounts(report_side):
        found = {}
        for section in report_side:
            found[(section["key"],)] = section["total"]
            for line in section["lines"]:
                found[(section["key"], line["label"])] = line["amount"]
                for child in line.get("children", []):
                    found[(section["key"], line["label"], child["label"])] = child["amount"]
        return found

    for side in ("money_in", "money_out"):
        by_month = [amounts(part[side]) for part in parts]
        for section in report[side]:
            section["months"] = [found.get((section["key"],), ZERO) for found in by_month]
            for line in section["lines"]:
                line["months"] = [found.get((section["key"], line["label"]), ZERO) for found in by_month]
                for child in line.get("children", []):
                    child["months"] = [found.get((section["key"], line["label"], child["label"]), ZERO) for found in by_month]
    report["months"] = months
    report["month_opening"] = [part["opening"] for part in parts]
    report["month_in"] = [part["total_in"] for part in parts]
    report["month_out"] = [part["total_out"] for part in parts]
    report["month_closing"] = [part["closing"] for part in parts]
    return report


# ---------- Which accounts ----------


def scope_choices(kinds=None):
    """Accounts to look at: every cash desk and bank account, all cash desks, everything (in soms).

    `kinds` keeps only cash desks or only bank accounts; None keeps both.
    """
    accounts = MoneyAccount.objects.filter(active=True).order_by("kind", "name")
    if kinds is not None:
        accounts = accounts.filter(kind__in=kinds)
    accounts = list(accounts)
    choices = [(str(account.pk), f"{account.name} — {account.currency}") for account in accounts]
    present = {account.kind for account in accounts}
    cash_in_soms = sum(1 for account in accounts if account.kind == MoneyAccount.Kind.CASH and account.currency == "KGS")
    if present == {MoneyAccount.Kind.CASH}:
        choices.append(("all", "Все кассы — KGS"))
    elif present == {MoneyAccount.Kind.BANK}:
        choices.append(("all", "Все банковские счета — KGS"))
    elif present:
        if cash_in_soms > 1:
            choices.append(("cash", "Все кассы — KGS"))
        choices.append(("all", "Все кассы и банки — KGS"))
    return accounts, choices


def scope_accounts(value, accounts, default="cash-first"):
    """The accounts a scope value stands for. Unknown value: the first cash desk, else everything in soms."""
    if value == "all":
        return [a for a in accounts if a.currency == "KGS"]
    if value == "cash":
        return [a for a in accounts if a.kind == MoneyAccount.Kind.CASH and a.currency == "KGS"]
    if value == "bank":
        return [a for a in accounts if a.kind == MoneyAccount.Kind.BANK and a.currency == "KGS"]
    chosen = [a for a in accounts if str(a.pk) == value]
    if chosen:
        return chosen
    if default == "all":
        return [a for a in accounts if a.currency == "KGS"]
    cash = [a for a in accounts if a.kind == MoneyAccount.Kind.CASH]
    return cash[:1] or [a for a in accounts if a.currency == "KGS"]
