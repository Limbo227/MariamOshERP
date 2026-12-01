"""Bank statements from the bank's 1C exchange file (1CClientBankExchange, as МБанк gives it).

Loading a file stores its lines once. A line that is already in the books (same account,
date, amount and direction) is marked «уже в учёте». Every other line gets a suggestion
from its text; the accountant confirms it and the line becomes an ordinary money document.
"""

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from apps.core.models import Party
from apps.finance.models import (
    BankLine,
    CashOperation,
    ExpenseCategory,
    MoneyAccount,
    MoneyDocument,
    PaymentMethod,
)

FIELD = re.compile(r"^([^=]+)=(.*)$")
RATE = re.compile(r"курсу\s+([0-9]+(?:[.,][0-9]+)?)", re.IGNORECASE)
CONVERSION = re.compile(r"конвертац\w*\s+([A-Z]{3})\s+на\s+([A-Z]{3})", re.IGNORECASE)

# Expense articles recognised from the purpose of payment: words in the text → words in the article name.
ARTICLE_RULES = (
    (("налог", "соцфонд", "страхов", "сбор за", "угнс"), ("налог",)),
    (("заработн", "зарплат", "з/п"), ("зарплат",)),
    (("комисс",), ("комисс",)),
    (("электроэнерг", "за ээ", "электричеств"), ("электр",)),
    (("гсм", "нефть", "бензин", "топлив", "дизел"), ("гсм", "топлив")),
    (("связ", "телеком", "интернет"), ("связ",)),
    (("водоканал", "за воду", "водоснабж"), ("вод",)),
)


def decode(raw):
    for encoding in ("cp1251", "utf-8"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValidationError("Файл не читается. Нужна выписка из интернет-банка в формате 1С (.txt).")


def parse(raw):
    """Header (our account number, period) and the documents of a 1C exchange file."""
    text = decode(raw) if isinstance(raw, bytes) else raw
    if "1CClientBankExchange" not in text[:200]:
        raise ValidationError("Это не выписка в формате 1С: в начале файла нет «1CClientBankExchange».")
    head, *parts = text.split("СекцияДокумент=")
    header = {}
    for line in head.splitlines():
        match = FIELD.match(line.strip())
        if match:
            header.setdefault(match.group(1), match.group(2))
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
        try:
            amount = Decimal(body.get("Сумма", "0").replace(",", "."))
            when = datetime.strptime(body.get("Дата", ""), "%d.%m.%Y").date()
        except (InvalidOperation, ValueError):
            continue
        if amount <= 0:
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
                "amount": amount.quantize(Decimal("0.01")),
                "counterparty": other.strip()[:200],
                "counterparty_inn": inn.strip()[:20],
                "purpose": body.get("НазначениеПлатежа", "").strip(),
            }
        )
    return {"account_number": own, "start": header.get("ДатаНачала", ""), "end": header.get("ДатаКонца", ""), "rows": rows}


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


@transaction.atomic
def load_statement(*, account, raw, filename=""):
    """Store the file's lines for this account. Returns (added, already loaded, matched with the books)."""
    parsed = parse(raw)
    added = known = matched = 0
    for row in parsed["rows"]:
        exists = BankLine.objects.filter(
            account=account,
            date=row["date"],
            number=row["number"],
            direction=row["direction"],
            amount=row["amount"],
        ).exists()
        if exists:
            known += 1
            continue
        line = BankLine.objects.create(account=account, source_file=filename[:200], **row)
        added += 1
        money = _existing(account, row)
        if money is not None:
            line.status = BankLine.Status.MATCHED
            line.money = money
            line.save(update_fields=["status", "money"])
            matched += 1
    return added, known, matched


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
    articles = list(ExpenseCategory.objects.filter(active=True).order_by("pk"))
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
        if "qr" in text:
            return "skip", "QR-оплаты вносятся в продажах"
        if "пополнение" in text or "взнос налич" in text:
            cash = MoneyAccount.objects.filter(active=True, kind=MoneyAccount.Kind.CASH, currency=line.account.currency).first()
            if cash is not None:
                return f"deposit:{cash.pk}", "сдача наличных из кассы"
            return "", "пополнение счёта: кассы нет"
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
        groups.append(("Сдача наличных из кассы", [(f"deposit:{a.pk}", a.name) for a in cash]))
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
            payment_method=PaymentMethod.QR if "qr" in line.purpose.lower() else PaymentMethod.TRANSFER,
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
        operation = CashOperation.objects.filter(
            effect=CashOperation.Effect.TRANSFER, active=True, source_kind=cash.kind, destination_kind=account.kind
        ).first()
        if operation is None:
            raise ValidationError("Нет операции «Сдача в банк».")
        common.pop("external_reference")
        money = record_money(operation=operation, account=cash, counter_account=account, amount=line.amount, **common)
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
