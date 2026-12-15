"""Bank statements from the bank's 1C exchange file (1CClientBankExchange, as МБанк gives it).

Loading a file stores the statement (period and the bank's balances) and its lines once.
A line that is already in the books (same account, date, amount and direction) is marked
«уже в учёте». QR money comes from the bank as one sum per day («Возмещение QR платежей»):
it is in the books when the QR payments taken in sales that day add up to the same sum.
Every other line gets a suggestion from its text; the accountant confirms it and the line
becomes an ordinary money document. The statement page compares the bank's balances with
the books for the same period.
"""

import re
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, Sum

from apps.core.models import Party
from apps.finance.models import (
    BankLine,
    BankStatement,
    CashOperation,
    ExpenseCategory,
    ExpenseGroup,
    MoneyAccount,
    MoneyDocument,
    MoneyMove,
    PaymentMethod,
)

ZERO = Decimal("0")
FIELD = re.compile(r"^([^=]+)=(.*)$")
RATE = re.compile(r"курсу\s+([0-9]+(?:[.,][0-9]+)?)", re.IGNORECASE)
CONVERSION = re.compile(r"конвертац\w*\s+([A-Z]{3})\s+на\s+([A-Z]{3})", re.IGNORECASE)
QR_DAY = re.compile(r"(\d{4}-\d{2}-\d{2})")
BALANCES = {
    "НачальныйОстаток": "opening",
    "ВсегоПоступило": "total_in",
    "ВсегоСписано": "total_out",
    "КонечныйОстаток": "closing",
}

# Expense articles recognised from the purpose of payment: words in the text → words in the article name.
ARTICLE_RULES = (
    (("налог", "ндс", "соцфонд", "страхов", "сбор за", "угнс"), ("налог",)),
    (("заработн", "зарплат", "з/п"), ("зарплат",)),
    (("комисс",), ("комисс",)),
    (("гсм", "нефть", "бензин", "топлив", "дизел"), ("гсм", "топлив")),
    (
        ("электроэнерг", "за ээ", "электричеств", "водоканал", "за воду", "водоснабж", "связ", "телеком", "интернет"),
        ("коммунал", "электр", "вод", "связ"),
    ),
)


def decode(raw):
    for encoding in ("cp1251", "utf-8"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValidationError("Файл не читается. Нужна выписка из интернет-банка в формате 1С (.txt).")


def _amount(text):
    try:
        return Decimal((text or "").strip().replace(",", ".")).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def _day(text):
    try:
        return datetime.strptime((text or "").strip(), "%d.%m.%Y").date()
    except ValueError:
        return None


def parse(raw):
    """Header (our account number, period, the bank's balances) and the documents of a 1C exchange file."""
    text = decode(raw) if isinstance(raw, bytes) else raw
    if "1CClientBankExchange" not in text[:200]:
        raise ValidationError("Это не выписка в формате 1С: в начале файла нет «1CClientBankExchange».")
    head, *parts = text.split("СекцияДокумент=")
    header = {}
    for line in head.splitlines():
        match = FIELD.match(line.strip())
        if match:
            header.setdefault(match.group(1), match.group(2).strip())
    own = header.get("РасчСчет", "")
    rows = []
    for part in parts:
        body = {}
        for line in part.splitlines()[1:]:
            if line.startswith("КонецДокумента"):
                break
            match = FIELD.match(line)
            if match:
                body[match.group(1)] = match.group(2)
        amount = _amount(body.get("Сумма", "0"))
        when = _day(body.get("Дата", ""))
        if amount is None or when is None or amount <= 0:
            continue
        if body.get("ПлательщикСчет") == own:
            direction = BankLine.Direction.OUT
            other = body.get("Получатель1") or body.get("Получатель", "")
            inn = body.get("ПолучательИНН", "")
        elif body.get("ПолучательСчет") == own:
            direction = BankLine.Direction.IN
            other = body.get("Плательщик1") or body.get("Плательщик", "")
            inn = body.get("ПлательщикИНН", "")
        else:
            continue
        rows.append(
            {
                "date": when,
                "number": (body.get("Номер") or "").strip()[:40],
                "direction": direction,
                "amount": amount,
                "counterparty": other.strip()[:200],
                "counterparty_inn": inn.strip()[:20],
                "purpose": body.get("НазначениеПлатежа", "").strip(),
            }
        )
    balances = {field: _amount(header[key]) if key in header else None for key, field in BALANCES.items()}
    return {
        "account_number": own,
        "start": _day(header.get("ДатаНачала", "")),
        "end": _day(header.get("ДатаКонца", "")),
        "rows": rows,
        **balances,
    }


def file_currency(parsed):
    """The currency of a statement, told by its conversions: money arriving «KGS на RUB» is rubles."""
    seen = Counter()
    for row in parsed["rows"]:
        match = CONVERSION.search(row["purpose"])
        if match:
            source, target = match.group(1).upper(), match.group(2).upper()
            seen[target if row["direction"] == BankLine.Direction.IN else source] += 1
    return seen.most_common(1)[0][0] if seen else None


def name_currency(filename):
    lowered = (filename or "").lower()
    for marks, currency in ((("руб", "rub"), "RUB"), (("тенге", "kzt"), "KZT"), (("долл", "usd"), "USD"), (("сом", "kgs"), "KGS")):
        if any(mark in lowered for mark in marks):
            return currency
    return None


def _check_file(account, parsed, filename):
    """Refuse a file that belongs to another currency or another bank account."""
    currency = file_currency(parsed)
    if currency and currency != account.currency:
        raise ValidationError(
            f"Это выписка в {currency}: в ней обмен валюты с зачислением или списанием {currency}. "
            f"Выбран счёт «{account.name}» в {account.currency}. Выберите счёт в {currency}."
        )
    by_name = name_currency(filename)
    if currency is None and by_name and by_name != account.currency:
        raise ValidationError(
            f"Имя файла «{filename}» говорит о валюте {by_name}, а выбран счёт «{account.name}» в {account.currency}."
        )
    number = parsed["account_number"]
    other = (
        BankStatement.objects.filter(account=account).exclude(bank_number="").exclude(bank_number=number).first()
    )
    if number and other is not None:
        raise ValidationError(
            f"Файл — выписка счёта {number}, а в «{account.name}» загружались выписки счёта {other.bank_number}."
        )
    if parsed["start"] is None or parsed["end"] is None:
        raise ValidationError("В файле нет периода выписки (ДатаНачала и ДатаКонца).")


# ---------- Already in the books ----------


def is_qr(line):
    return line.direction == BankLine.Direction.IN and "qr" in (line.purpose or "").lower()


def qr_day(line):
    """The day of QR payments the bank pays back in this line: «Возмещение QR платежей2026-01-12»."""
    match = QR_DAY.search(line.purpose or "")
    if match:
        try:
            return datetime.strptime(match.group(1), "%Y-%m-%d").date()
        except ValueError:
            pass
    return line.date


def qr_in_books(account, day):
    """QR payments taken on this account that day, as the books have them."""
    return (
        MoneyDocument.objects.filter(
            account=account,
            payment_method=PaymentMethod.QR,
            operation__effect=CashOperation.Effect.RECEIVE_FROM_PARTY,
            document__effective_date=day,
            document__reversal__isnull=True,
        ).aggregate(total=Sum("amount"))["total"]
        or ZERO
    )


def _qr_lines(account, day):
    near = BankLine.objects.filter(
        account=account, direction=BankLine.Direction.IN, date__gte=day, date__lte=day + timedelta(days=10)
    )
    return [line for line in near if is_qr(line) and qr_day(line) == day]


def _match_qr(account, day):
    """Mark the day's QR lines «уже в учёте» when they add up to the QR payments in the books."""
    lines = _qr_lines(account, day)
    bank = sum((line.amount for line in lines), ZERO)
    books = qr_in_books(account, day)
    if not lines or bank != books:
        return 0
    marked = 0
    for line in lines:
        if line.status == BankLine.Status.NEW:
            line.status = BankLine.Status.MATCHED
            line.money = None
            line.save(update_fields=["status", "money"])
            marked += 1
    return marked


def _existing(account, row):
    """A money document already in the books for this line: same account, date, amount and direction."""
    if row["direction"] == BankLine.Direction.OUT:
        found = MoneyDocument.objects.filter(
            account=account, amount=row["amount"], document__effective_date=row["date"], document__reversal__isnull=True
        )
        found = found.exclude(operation__effect=CashOperation.Effect.RECEIVE_FROM_PARTY)
    else:
        found = MoneyDocument.objects.filter(
            Q(account=account, amount=row["amount"]) | Q(counter_account=account, destination_amount=row["amount"]),
            document__effective_date=row["date"],
            document__reversal__isnull=True,
        ).exclude(operation__effect__in=[CashOperation.Effect.PAY_PARTY, CashOperation.Effect.PAY_EXPENSE])
    found = found.exclude(bank_lines__account=account)
    return found.order_by("pk").first()


def match_lines(lines):
    """Look for every new line in the books again. Returns how many became «уже в учёте»."""
    matched = 0
    qr_days = set()
    for line in lines:
        if line.status != BankLine.Status.NEW:
            continue
        if is_qr(line):
            qr_days.add((line.account_id, qr_day(line)))
            continue
        money = _existing(line.account, {"direction": line.direction, "amount": line.amount, "date": line.date})
        if money is not None:
            line.status = BankLine.Status.MATCHED
            line.money = money
            line.save(update_fields=["status", "money"])
            matched += 1
    accounts = {account.pk: account for account in MoneyAccount.objects.filter(pk__in={pk for pk, _ in qr_days})}
    for account_id, day in sorted(qr_days):
        matched += _match_qr(accounts[account_id], day)
    return matched


# ---------- Loading ----------


@transaction.atomic
def load_statement(*, account, raw, filename=""):
    """Store the statement and its lines for this account.

    Returns a dict: the statement, lines added, lines loaded before, lines found in the books,
    and warnings when the file's own totals do not agree with its lines.
    """
    parsed = parse(raw)
    _check_file(account, parsed, filename)
    statement = BankStatement.objects.filter(account=account, date_from=parsed["start"], date_to=parsed["end"]).first()
    if statement is None:
        # A statement loaded before the bank's balances were kept: the same file again.
        statement = BankStatement.objects.filter(account=account, source_file=filename[:200], opening__isnull=True).first()
    if statement is None:
        statement = BankStatement(account=account)
    statement.bank_number = parsed["account_number"][:40]
    statement.date_from = parsed["start"]
    statement.date_to = parsed["end"]
    for field in BALANCES.values():
        setattr(statement, field, parsed[field])
    statement.source_file = filename[:200]
    statement.save()
    added = known = 0
    touched = []
    for row in parsed["rows"]:
        line = BankLine.objects.filter(
            account=account,
            date=row["date"],
            number=row["number"],
            direction=row["direction"],
            amount=row["amount"],
        ).first()
        if line is not None:
            known += 1
            if line.statement_id is None:
                line.statement = statement
                line.save(update_fields=["statement"])
        else:
            line = BankLine.objects.create(account=account, statement=statement, source_file=filename[:200], **row)
            added += 1
        touched.append(line)
    matched = match_lines(touched)
    warnings = []
    lines_in = sum((row["amount"] for row in parsed["rows"] if row["direction"] == BankLine.Direction.IN), ZERO)
    lines_out = sum((row["amount"] for row in parsed["rows"] if row["direction"] == BankLine.Direction.OUT), ZERO)
    if parsed["total_in"] is not None and parsed["total_in"] != lines_in:
        warnings.append(f"по банку поступило {parsed['total_in']}, а строк поступления на {lines_in}")
    if parsed["total_out"] is not None and parsed["total_out"] != lines_out:
        warnings.append(f"по банку списано {parsed['total_out']}, а строк списания на {lines_out}")
    return {"statement": statement, "added": added, "known": known, "matched": matched, "warnings": warnings}


@transaction.atomic
def delete_statement(statement):
    """Remove a loaded statement and its lines. Lines already posted as documents keep it."""
    statement = BankStatement.objects.select_for_update().get(pk=statement.pk)
    posted = statement.lines.filter(status=BankLine.Status.POSTED, money__isnull=False).select_related("money__document")
    if posted.exists():
        numbers = ", ".join(line.money.document.number for line in posted[:5])
        raise ValidationError(
            f"Из этой выписки уже проведены документы: {numbers}. Сначала удалите их — строки вернутся в работу."
        )
    statement.lines.all().delete()
    statement.delete()


def statement_lines(statement):
    """Every line of the account inside the statement's period, whichever file brought it."""
    return BankLine.objects.filter(
        account=statement.account, date__gte=statement.date_from, date__lte=statement.date_to
    )


def reconcile(statement):
    """The bank's balances for the period next to the books' for the same account and period."""
    account = statement.account
    before = MoneyMove.objects.filter(account=account, effective_date__lt=statement.date_from)
    opening = before.aggregate(total=Sum("amount_delta"))["total"] or ZERO
    period = MoneyMove.objects.filter(
        account=account, effective_date__gte=statement.date_from, effective_date__lte=statement.date_to
    )
    came = period.filter(amount_delta__gt=0).aggregate(total=Sum("amount_delta"))["total"] or ZERO
    went = -(period.filter(amount_delta__lt=0).aggregate(total=Sum("amount_delta"))["total"] or ZERO)
    closing = opening + came - went
    lines = statement_lines(statement)

    def total(qs, direction):
        return qs.filter(direction=direction).aggregate(total=Sum("amount"))["total"] or ZERO

    new = lines.filter(status=BankLine.Status.NEW)
    skipped = lines.filter(status=BankLine.Status.SKIPPED)
    new_in, new_out = total(new, BankLine.Direction.IN), total(new, BankLine.Direction.OUT)

    def diff(bank, books):
        return None if bank is None else bank - books

    rows = [
        {"label": "Остаток на начало", "bank": statement.opening, "books": opening},
        {"label": "Поступило", "bank": statement.total_in, "books": came},
        {"label": "Списано", "bank": statement.total_out, "books": went},
        {"label": "Остаток на конец", "bank": statement.closing, "books": closing},
    ]
    for row in rows:
        row["diff"] = diff(row["bank"], row["books"])
    gap = diff(statement.closing, closing)
    return {
        "rows": rows,
        "known": statement.closing is not None,
        "agrees": gap == 0,
        "gap": gap,
        "opening_gap": diff(statement.opening, opening),
        "new_count": new.count(),
        "new_in": new_in,
        "new_out": new_out,
        "gap_after_new": None if gap is None else gap - new_in + new_out,
        "skipped_count": skipped.count(),
        "skipped_in": total(skipped, BankLine.Direction.IN),
        "skipped_out": total(skipped, BankLine.Direction.OUT),
    }


# ---------- What a new line is ----------


def _words(text):
    return re.sub(r"[«»\"'().,]", " ", (text or "").lower())


def _party_like(name, **flags):
    """A party whose name shares its main word with the bank's counterparty name."""
    text = _words(name)
    noise = {"осоо", "оао", "зао", "ао", "тоо", "ооо", "ип", "гп", "филиал", "ч-з", "от", "по"}
    words = [w for w in text.split() if len(w) > 2 and w not in noise]
    for party in Party.objects.filter(active=True, **flags):
        own = [w for w in _words(party.name).split() if len(w) > 2 and w not in noise]
        if own and any(w in words for w in own):
            return party
    return None


def _article(purpose):
    # Compared in Python: the database may not fold the case of Cyrillic letters.
    text = (purpose or "").lower()
    articles = list(
        ExpenseCategory.objects.filter(active=True).exclude(group__section=ExpenseGroup.Section.INCOME).order_by("pk")
    )
    for marks, names in ARTICLE_RULES:
        if any(mark in text for mark in marks):
            for article in articles:
                if any(name in article.name.lower() for name in names):
                    return article
    return None


def _account_in(currency):
    return MoneyAccount.objects.filter(active=True, kind=MoneyAccount.Kind.BANK, currency=currency).order_by("pk").first()


def suggest(line):
    """The choice the accountant most likely wants, as «kind:id», with a short reason. Empty when unknown."""
    text = (line.purpose or "").lower()
    conversion = CONVERSION.search(line.purpose or "")
    if conversion:
        source, target = conversion.group(1).upper(), conversion.group(2).upper()
        other = target if line.direction == BankLine.Direction.OUT else source
        account = _account_in(other)
        if account is not None and account.pk != line.account_id:
            return f"convert:{account.pk}", f"обмен {source} → {target}"
        return "", f"обмен {source} → {target}: нет счёта в {other}"
    if line.direction == BankLine.Direction.IN:
        if is_qr(line):
            day = qr_day(line)
            bank = sum((item.amount for item in _qr_lines(line.account, day)), ZERO)
            books = qr_in_books(line.account, day)
            return "", f"QR за {day:%d/%m/%Y}: банк вернул {bank:,.2f}, в продажах QR-оплат {books:,.2f}".replace(",", " ")
        if "пополнение" in text or "взнос налич" in text:
            cash = MoneyAccount.objects.filter(active=True, kind=MoneyAccount.Kind.CASH, currency=line.account.currency).first()
            if cash is not None:
                return f"deposit:{cash.pk}", "взнос наличных из кассы"
            return "", "взнос наличных: кассы нет"
        customer = _party_like(line.counterparty, is_customer=True)
        if customer is not None:
            return f"customer:{customer.pk}", "плательщик найден среди покупателей"
        return "", ""
    supplier = _party_like(line.counterparty, is_supplier=True)
    if supplier is not None and "комисс" not in text:
        return f"supplier:{supplier.pk}", "получатель найден среди поставщиков"
    article = _article(line.purpose)
    if article is not None:
        return f"article:{article.pk}", "статья по назначению платежа"
    return "", ""


def choices_for(line, *, customers, suppliers, articles, accounts):
    """Grouped options for one line's «что это» list."""
    groups = []
    others = [a for a in accounts if a.pk != line.account_id]
    if line.direction == BankLine.Direction.IN:
        groups.append(("Поступление от покупателя", [(f"customer:{p.pk}", p.name) for p in customers]))
        cash = [a for a in others if a.kind == MoneyAccount.Kind.CASH and a.currency == line.account.currency]
        groups.append(("Взнос наличных из кассы", [(f"deposit:{a.pk}", a.name) for a in cash]))
    else:
        groups.append(("Расход по статье", [(f"article:{a.pk}", a.name) for a in articles]))
        groups.append(("Оплата поставщику", [(f"supplier:{p.pk}", p.name) for p in suppliers]))
    banks = [a for a in others if a.kind == MoneyAccount.Kind.BANK and a.currency != line.account.currency]
    groups.append(("Обмен валюты", [(f"convert:{a.pk}", f"{a.name} ({a.currency})") for a in banks]))
    return [group for group in groups if group[1]]


def _rate(line):
    match = RATE.search(line.purpose or "")
    if not match:
        raise ValidationError("В назначении платежа нет курса обмена. Проведите обмен вручную: Финансы → Конвертация.")
    return Decimal(match.group(1).replace(",", "."))


def deposit_operation():
    """The cash desk → bank operation («Взнос наличных в банк»)."""
    operation = CashOperation.objects.filter(
        effect=CashOperation.Effect.TRANSFER,
        active=True,
        source_kind=MoneyAccount.Kind.CASH,
        destination_kind=MoneyAccount.Kind.BANK,
    ).order_by("pk").first()
    if operation is None:
        raise ValidationError("Нет операции «Взнос наличных в банк» (перевод из кассы в банк). Добавьте её в Справочники → Виды операций.")
    return operation


@transaction.atomic
def post_line(line, choice, *, actor=None):
    """Turn a statement line into a money document. ``choice`` is «kind:id» from the line's list."""
    from apps.core.quantities import q_money
    from apps.finance.services import record_money

    line = BankLine.objects.select_for_update().select_related("account").get(pk=line.pk)
    if line.status != BankLine.Status.NEW:
        raise ValidationError("Строка уже разобрана.")
    kind, _, raw_id = (choice or "").partition(":")
    if kind == "skip":
        return skip_line(line, actor=actor)
    if not raw_id.isdigit():
        raise ValidationError("Выберите, что это за строка.")
    target = int(raw_id)
    account = line.account
    reference = f"{line.date:%Y%m%d}-{line.number}" if line.number else ""
    note = f"Выписка банка: {line.purpose}"[:500]
    common = {
        "effective_date": line.date,
        "note": note,
        "actor": actor,
        "external_reference": reference,
        "counterparty": line.counterparty,
    }
    inbound = line.direction == BankLine.Direction.IN
    if kind == "customer" and inbound:
        money = record_money(
            operation=CashOperation.objects.get(code="receive-customer"),
            account=account,
            amount=line.amount,
            party=Party.objects.get(pk=target, is_customer=True),
            payment_method=PaymentMethod.QR if is_qr(line) else PaymentMethod.TRANSFER,
            **common,
        )
    elif kind == "supplier" and not inbound:
        money = record_money(
            operation=CashOperation.objects.get(code="pay-supplier"),
            account=account,
            amount=line.amount,
            party=Party.objects.get(pk=target, is_supplier=True),
            **common,
        )
    elif kind == "article" and not inbound:
        money = record_money(
            operation=CashOperation.objects.get(code="expense"),
            account=account,
            amount=line.amount,
            expense_category=ExpenseCategory.objects.get(pk=target),
            **common,
        )
    elif kind == "deposit" and inbound:
        cash = MoneyAccount.objects.get(pk=target, kind=MoneyAccount.Kind.CASH)
        common.pop("external_reference")
        money = record_money(operation=deposit_operation(), account=cash, counter_account=account, amount=line.amount, **common)
    elif kind == "convert":
        other = MoneyAccount.objects.get(pk=target)
        rate = _rate(line)
        operation = CashOperation.objects.get(code="convert")
        if inbound:
            # Money came here in another currency: it left the other account at the bank's rate.
            money = record_money(
                operation=operation,
                account=other,
                counter_account=account,
                amount=q_money(line.amount * rate),
                destination_amount=line.amount,
                **{key: value for key, value in common.items() if key != "external_reference"},
            )
        else:
            money = record_money(
                operation=operation,
                account=account,
                counter_account=other,
                amount=line.amount,
                destination_amount=q_money(line.amount / rate),
                **common,
            )
    else:
        raise ValidationError("Этот выбор не подходит к строке.")
    line.status = BankLine.Status.POSTED
    line.money = money
    line.save(update_fields=["status", "money"])
    return line


@transaction.atomic
def skip_line(line, *, actor=None):
    line = BankLine.objects.select_for_update().get(pk=line.pk)
    if line.status not in (BankLine.Status.NEW, BankLine.Status.SKIPPED):
        raise ValidationError("Строка уже проведена.")
    line.status = BankLine.Status.SKIPPED
    line.save(update_fields=["status"])
    return line


@transaction.atomic
def reopen_line(line):
    """Return a skipped line to the work list. A posted line goes back only when its document is gone."""
    line = BankLine.objects.select_for_update().get(pk=line.pk)
    if line.status == BankLine.Status.POSTED and line.money_id:
        raise ValidationError("Строка проведена документом. Удалите документ, чтобы разобрать строку заново.")
    line.status = BankLine.Status.NEW
    line.money = None
    line.save(update_fields=["status", "money"])
    return line
