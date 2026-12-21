"""A year of bank statements (the banks' 1C exchange files) next to what the 1C load already put in the books.

The folder holds one subfolder per bank with its .txt statements; the currency of a file is told by its
name (сом, долл, руб, тенге). Files next to them name the accounts and the decisions, so names of
people stay out of the code:

счета-банка.csv — Банк;Валюта;Счёт в программе;Остаток на начало;Дата остатка
    «Банк» is a word of the subfolder name (Мбанк, Элдик, Айыл, Оптима). The currency is told by the
    file name, else by the subfolder name, else it is сом.

перенос-1с.csv (not required) — Счёт;Дата в 1С;Сумма в 1С;Контрагент;Сумма;Дата по банку;Пояснение
    Part of a 1C document that the bank had on another day (a QR paid on 29.12 that 1C wrote on 05.01).
    Posting reverses the 1C document and writes it again as two: the rest on the 1C day, the part on the
    bank's day. A part dated before the opening is already in the bank's opening, so the opening
    document is less by it and the balance on the opening day stays the bank's.

правила-банка.csv — №;Счёт;Направление;Кто содержит;Назначение содержит;Дата;Сумма;Операция;Статья;Контрагент;Проверить;Пояснение;Курс;Сумма в 1С;Заменить в 1С;Комиссия;Не записано в 1С
    First match wins. Empty cells match anything. «Кто содержит» and «Назначение содержит» take
    several words through «|»; case is ignored. «Направление» is приход or расход. «Операция» is
    one of OPERATIONS; «Дата» is a day or a period «01.12.2026-31.12.2026»; «Статья» is an article code (apps/finance/reference_data.py); «Контрагент» is
    the name in the program. «Проверить» (да) puts the line on the list to look at. «Курс» (not
    required) is for convert-from-cash: the som cash is the line's sum times the rate. «Сумма в 1С»: the
    line is the 1C document of that sum (the difference shows in the reconciliation). «Заменить в 1С»: words
    of the comment of a 1C cash document that wrote this money as something else; posting reverses it and
    the new document keeps its comment. «Комиссия»: what the bank kept back from the line (1% of a QR paid
    from another bank's app); it is posted as a bank fee on the line's day, whether the line is new or not.
    «Не записано в 1С»: the other way round, the bank paid that much more than 1C wrote (1C has 75 367,
    the bank 75 370); it is posted as a QR payment of the rule's «Контрагент» on the line's day.

Lines between our own accounts (our INN or name on both sides) become one transfer; the two halves of a
currency exchange become one conversion. A line the 1C load already has on the same account
(a cash deposit, a QR payment, a withdrawal) is «уже в программе» and is not added again.

post() puts the new lines in the books: bank accounts and their opening balances, parties by name,
one money document per line (one per pair). The 1C load's documents are not touched: what differs is
in the reconciliation for a person to decide.
"""

import csv
import hashlib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from itertools import combinations
from pathlib import Path

ZERO = Decimal("0")
CENT = Decimal("0.01")

OPERATIONS = {
    "receive-customer": "Поступление от покупателя",
    "pay-supplier": "Оплата поставщику",
    "expense": "Расход по статье",
    "income": "Прочее поступление",
    "group-in": "Поступление от предприятия группы",
    "group-out": "Передача предприятию группы",
    "loan-take": "Получение кредита или займа",
    "loan-repay": "Погашение кредита или займа",
    "deposit-to-bank": "Взнос наличных в банк",
    "withdraw-from-bank": "Снятие наличных из банка",
    "withdraw-to-group": "Снятие наличных и передача предприятию группы",
    "convert-from-cash": "Наличные сомы на валютный счёт",
    "qr": "QR от покупателей",
    "qr-customer": "QR покупателя, которого нет в 1С",
    "transfer-bank": "Перевод между нашими счетами",
    "convert": "Обмен валюты",
    "skip": "Не загружается",
}
PARTY_OPERATIONS = (
    "receive-customer",
    "pay-supplier",
    "group-in",
    "group-out",
    "loan-take",
    "loan-repay",
    "withdraw-to-group",
    "qr-customer",
)
ARTICLE_OPERATIONS = ("expense", "income")
# Lines of these operations may already be in the books, put there by the 1C cash load.
CASH_SIDE = (
    "deposit-to-bank",
    "withdraw-from-bank",
    "withdraw-to-group",
    "qr",
    "receive-customer",
    "group-in",
)
# A bank line is the same as a 1C document of one of these operations. 1C writes a customer's money,
# brought to the bank by hand, as a cash deposit: such a match is shown for a check.
SAME_IN_BOOKS = {
    "deposit-to-bank": ("deposit-to-bank",),
    "withdraw-from-bank": ("withdraw-from-bank",),
    "withdraw-to-group": ("withdraw-from-bank",),
    "receive-customer": ("receive-customer", "deposit-to-bank"),
    "group-in": ("group-in", "deposit-to-bank"),
}
UNKNOWN = "?"

CURRENCY_WORDS = (
    ("долл", "USD"),
    ("usd", "USD"),
    ("руб", "RUB"),
    ("rub", "RUB"),
    ("тенге", "KZT"),
    ("kzt", "KZT"),
)
CONVERSION = re.compile(
    r"конвертац|покупка\s+[\d.,]+\s*[a-z]{3}|продажа\s+[\d.,]+\s*[a-z]{3}|покупка валюты",
    re.IGNORECASE,
)
RATE = re.compile(r"курсу\s+([0-9]+(?:[.,][0-9]+)?)", re.IGNORECASE)
SELF_BUY = re.compile(r"покупка\s+[\d.,]+\s*([a-z]{3})", re.IGNORECASE)
SELF_SELL = re.compile(r"продажа\s+[\d.,]+\s*([a-z]{3})", re.IGNORECASE)
YES = ("да", "yes", "1", "+")


class BankError(Exception):
    """The folder cannot be read: a file or a rule is wrong. The text says which and why."""


@dataclass
class Account:
    bank: str
    currency: str
    name: str
    opening: Decimal
    opening_date: date
    numbers: set = field(default_factory=set)

    def __hash__(self):
        return hash(self.name)


@dataclass
class Rule:
    number: int
    account: str
    direction: str
    who: tuple
    purpose: tuple
    date: object
    date_to: object
    amount: Decimal | None
    operation: str
    article: str
    party: str
    check: bool
    note: str
    rate: Decimal | None = None
    books_amount: Decimal | None = None
    replaces: str = ""
    fee: Decimal | None = None
    extra: Decimal | None = None

    def matches(self, line):
        if self.account and self.account != line.account.name:
            return False
        if self.direction and self.direction != line.direction:
            return False
        if self.date and not (self.date <= line.date <= (self.date_to or self.date)):
            return False
        if self.amount is not None and self.amount != line.amount:
            return False
        if self.who and not any(word in line.who.lower() for word in self.who):
            return False
        if self.purpose and not any(word in line.purpose.lower() for word in self.purpose):
            return False
        return True


@dataclass
class Line:
    account: Account
    date: date
    number: str
    direction: str
    amount: Decimal
    who: str
    who_inn: str
    who_account: str
    purpose: str
    file: str
    operation: str = UNKNOWN
    article: str = ""
    party: str = ""
    note: str = ""
    check: bool = False
    rule: str = ""
    rate: Decimal | None = None
    books_amount: Decimal | None = None
    replaces: str = ""
    fee: Decimal | None = None
    extra: Decimal | None = None
    replaced: object = None
    pair: "Line | None" = None
    books: list = field(default_factory=list)
    # The 1C document of this line sits on another account of ours: the load moves it here.
    moved_from: str = ""
    moved_amount: Decimal | None = None

    @property
    def key(self):
        return (self.account.name, self.date, self.number, self.direction, self.amount)

    @property
    def signed(self):
        return self.amount if self.direction == "in" else -self.amount

    @property
    def is_new(self):
        """A document the bank load adds: not skipped, not already in the books, not the second half of a pair."""
        if self.operation == "skip" or self.books:
            return False
        return not (self.pair is not None and self.direction == "in")


@dataclass
class Plan:
    folder: Path
    until: date
    accounts: dict
    lines: list = field(default_factory=list)
    later: list = field(default_factory=list)
    files: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    books: dict = field(default_factory=dict)
    unmatched_books: list = field(default_factory=list)
    residuals: list = field(default_factory=list)
    our_inn: str = ""
    our_names: set = field(default_factory=set)
    books_until: date | None = None
    moves: list = field(default_factory=list)

    @property
    def accounts_by_name(self):
        return {account.name: account for account in self.accounts.values()}


@dataclass
class Move:
    """Part of a 1C document that came to the bank on another day."""

    account: str
    date: date
    amount: Decimal
    party: str
    part: Decimal
    new_date: date
    note: str
    item: "Booked | None" = None


# ---------- reading ----------


def _decimal(text):
    text = (text or "").strip().replace(" ", "").replace("\xa0", "").replace(",", ".")
    if not text:
        return None
    try:
        return Decimal(text).quantize(CENT)
    except InvalidOperation:
        return None


def _day(text):
    try:
        return datetime.strptime((text or "").strip(), "%d.%m.%Y").date()
    except ValueError:
        return None


def read_table(path):
    if not path.exists():
        raise BankError(f"Нет файла {path.name} в папке {path.parent}.")
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle, delimiter=";"))
    if not rows:
        raise BankError(f"Файл {path.name} пустой.")
    head = [cell.strip() for cell in rows[0]]
    return [
        dict(zip(head, [cell.strip() for cell in row]))
        for row in rows[1:]
        if any(cell.strip() for cell in row)
    ]


def read_accounts(folder):
    accounts = {}
    for number, row in enumerate(read_table(folder / "счета-банка.csv"), start=2):
        currency = row.get("Валюта", "").upper()
        opening = _decimal(row.get("Остаток на начало", "")) or ZERO
        when = _day(row.get("Дата остатка", ""))
        if (
            not row.get("Банк")
            or not row.get("Счёт в программе")
            or currency not in ("KGS", "USD", "RUB", "KZT")
            or when is None
        ):
            raise BankError(
                f"счета-банка.csv, строка {number}: нужны банк, валюта (KGS, USD, RUB, KZT), счёт и дата остатка."
            )
        account = Account(row["Банк"], currency, row["Счёт в программе"], opening, when)
        accounts[(account.bank.lower(), currency)] = account
    return accounts


def read_moves(folder):
    path = folder / "перенос-1с.csv"
    if not path.exists():
        return []
    moves = []
    for number, row in enumerate(read_table(path), start=2):
        amount, part = _decimal(row.get("Сумма в 1С", "")), _decimal(row.get("Сумма", ""))
        when, new_date = _day(row.get("Дата в 1С", "")), _day(row.get("Дата по банку", ""))
        if not row.get("Счёт") or None in (amount, part, when, new_date) or not 0 < part <= amount:
            raise BankError(
                f"перенос-1с.csv, строка {number}: нужны счёт, дата и сумма документа 1С, сумма части "
                "(больше нуля, не больше документа) и дата по банку."
            )
        moves.append(
            Move(
                row["Счёт"],
                when,
                amount,
                row.get("Контрагент", ""),
                part,
                new_date,
                row.get("Пояснение", ""),
            )
        )
    return moves


def read_rules(folder):
    rules = []
    for row in read_table(folder / "правила-банка.csv"):
        number = row.get("№", "")
        operation = row.get("Операция", "")
        if operation not in OPERATIONS:
            raise BankError(
                f"правила-банка.csv, правило {number}: нет операции «{operation}». Есть: {', '.join(OPERATIONS)}."
            )
        direction = {"приход": "in", "расход": "out", "": ""}.get(
            row.get("Направление", "").lower()
        )
        if direction is None:
            raise BankError(
                f"правила-банка.csv, правило {number}: направление пишется «приход» или «расход»."
            )
        if operation == "convert-from-cash" and _decimal(row.get("Курс", "")) is None:
            raise BankError(
                f"правила-банка.csv, правило {number}: у обмена наличных нужен курс в столбце «Курс»."
            )
        if operation in ARTICLE_OPERATIONS and not row.get("Статья"):
            raise BankError(
                f"правила-банка.csv, правило {number}: у операции «{operation}» нужна статья."
            )
        if operation in PARTY_OPERATIONS and not row.get("Контрагент"):
            raise BankError(
                f"правила-банка.csv, правило {number}: у операции «{operation}» нужен контрагент."
            )
        fee = _decimal(row.get("Комиссия", ""))
        if fee is not None and fee <= 0:
            raise BankError(
                f"правила-банка.csv, правило {number}: комиссия пишется суммой больше нуля."
            )
        extra = _decimal(row.get("Не записано в 1С", ""))
        if extra is not None and (extra <= 0 or not row.get("Контрагент")):
            raise BankError(
                f"правила-банка.csv, правило {number}: «Не записано в 1С» — сумма больше нуля и контрагент, от кого она."
            )
        words = lambda text: tuple(word.strip().lower() for word in text.split("|") if word.strip())  # noqa: E731
        first, _, last = row.get("Дата", "").partition("-")
        if first and _day(first) is None or last and _day(last) is None:
            raise BankError(
                f"правила-банка.csv, правило {number}: дата пишется 01.12.2026 или 01.12.2026-31.12.2026."
            )
        rules.append(
            Rule(
                number=int(number) if number.isdigit() else 0,
                account=row.get("Счёт", ""),
                direction=direction,
                who=words(row.get("Кто содержит", "")),
                purpose=words(row.get("Назначение содержит", "")),
                date=_day(first),
                date_to=_day(last),
                amount=_decimal(row.get("Сумма", "")),
                operation=operation,
                article=row.get("Статья", ""),
                party=row.get("Контрагент", ""),
                check=row.get("Проверить", "").lower() in YES,
                note=row.get("Пояснение", ""),
                rate=_decimal(row.get("Курс", "")),
                books_amount=_decimal(row.get("Сумма в 1С", "")),
                replaces=row.get("Заменить в 1С", "").strip(),
                fee=fee,
                extra=extra,
            )
        )
    return rules


def _file_currency(file_name, folder_name=""):
    for text in (file_name.lower(), folder_name.lower()):
        for word, currency in CURRENCY_WORDS:
            if word in text:
                return currency
    return "KGS"


def _account_of(accounts, folder_name, file_name):
    folder = folder_name.lower()
    for (bank, currency), account in accounts.items():
        if bank.lower() in folder and currency == _file_currency(file_name, folder_name):
            return account
    return None


def parse_file(raw):
    """Header and documents of one exchange file. Our account is the header's, else the one on every line."""
    text = raw.decode("cp1251") if isinstance(raw, bytes) else raw
    if "1CClientBankExchange" not in text[:200]:
        raise BankError("в начале файла нет «1CClientBankExchange»")
    head, *parts = text.split("СекцияДокумент=")
    header = {}
    for line in head.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            header.setdefault(key.strip(), value.strip())
    docs = []
    for part in parts:
        body = {}
        for line in part.splitlines()[1:]:
            if line.startswith("КонецДокумента"):
                break
            key, sep, value = line.partition("=")
            if sep:
                body[key.strip()] = value.strip()
        docs.append(body)
    own = header.get("РасчСчет", "")
    if not own:
        seen = Counter()
        for body in docs:
            for key in ("ПлательщикСчет", "ПолучательСчет"):
                if body.get(key):
                    seen[body[key]] += 1
        own = seen.most_common(1)[0][0] if seen else ""
    return header, own, docs


def _direction(body, own, currency):
    payer, receiver = body.get("ПлательщикСчет", ""), body.get("ПолучательСчет", "")
    if payer == own and receiver == own:
        # Optima writes a currency deal on the same account number: the text tells which way it went.
        purpose = body.get("НазначениеПлатежа", "")
        bought, sold = SELF_BUY.search(purpose), SELF_SELL.search(purpose)
        if bought:
            return "in" if currency == bought.group(1).upper() else "out"
        if sold:
            return "out" if currency == sold.group(1).upper() else "in"
        return None
    if receiver == own:
        return "in"
    if payer == own:
        return "out"
    return None


def read_statements(plan):
    seen_files = {}
    seen_lines = set()
    for path in sorted(plan.folder.rglob("*.txt")):
        relative = path.relative_to(plan.folder).as_posix()
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if digest in seen_files:
            plan.warnings.append(
                f"Файл {relative} — копия {seen_files[digest]}: не читается второй раз."
            )
            continue
        seen_files[digest] = relative
        account = _account_of(plan.accounts, path.parent.name, path.name)
        if account is None:
            plan.warnings.append(
                f"Файл {relative}: нет счёта для папки «{path.parent.name}» и валюты {_file_currency(path.name, path.parent.name)} в счета-банка.csv."
            )
            continue
        try:
            header, own, docs = parse_file(raw)
        except (BankError, UnicodeDecodeError) as exc:
            raise BankError(f"Файл {relative}: {exc}") from exc
        account.numbers.add(own)
        info = {
            "file": relative,
            "account": account,
            "start": _day(header.get("ДатаНачала", "")),
            "end": _day(header.get("ДатаКонца", "")),
            "opening": _decimal(header.get("НачальныйОстаток", "")),
            "closing": _decimal(header.get("КонечныйОстаток", "")),
            "total_in": _decimal(header.get("ВсегоПоступило", "")),
            "total_out": _decimal(header.get("ВсегоСписано", "")),
            "in": ZERO,
            "out": ZERO,
        }
        plan.files.append(info)
        for body in docs:
            amount = _decimal(body.get("Сумма", ""))
            when = (
                _day(body.get("ДатаПоступило", ""))
                or _day(body.get("ДатаСписано", ""))
                or _day(body.get("Дата", ""))
            )
            if amount is None or amount <= 0 or when is None:
                continue
            direction = _direction(body, own, account.currency)
            if direction is None:
                plan.warnings.append(
                    f"Файл {relative}: строка {when:%d.%m.%Y} на {amount} не относится к счёту {own}."
                )
                continue
            info[direction] += amount
            if direction == "in":
                who, inn, other = (
                    body.get("Плательщик1") or body.get("Плательщик", ""),
                    body.get("ПлательщикИНН", ""),
                    body.get("ПлательщикСчет", ""),
                )
            else:
                who, inn, other = (
                    body.get("Получатель1") or body.get("Получатель", ""),
                    body.get("ПолучательИНН", ""),
                    body.get("ПолучательСчет", ""),
                )
            line = Line(
                account=account,
                date=when,
                number=(body.get("Номер") or "").strip(),
                direction=direction,
                amount=amount,
                who=who.strip(),
                who_inn=inn.strip(),
                who_account=other.strip(),
                purpose=body.get("НазначениеПлатежа", "").strip(),
                file=relative,
            )
            if line.key in seen_lines:
                continue
            seen_lines.add(line.key)
            if when > plan.until:
                plan.later.append(line)
            else:
                plan.lines.append(line)
        for side, total in (("in", "total_in"), ("out", "total_out")):
            if info[total] is not None and info[total] != info[side]:
                word = "поступило" if side == "in" else "списано"
                plan.warnings.append(
                    f"Файл {relative}: по банку {word} {info[total]}, а строк на {info[side]}."
                )
    plan.lines.sort(key=lambda line: (line.date, line.account.name, line.direction, line.amount))
    _guess_us(plan)


def _letters(text):
    return re.sub(r"[^a-zа-яё0-9]", "", text.lower())


def _guess_us(plan):
    """Our INN and our name: the payer's on the lines where the payer is one of our accounts.
    The name is the part in quotes, letters only, so «ОсОО "Дан-Юг" KGS» and «ОсОО Дан ЮГ» are one name."""
    ours = set().union(*(account.numbers for account in plan.accounts.values()))
    mine = [line for line in plan.lines if line.who_account in ours]
    seen = Counter(line.who_inn for line in mine if line.who_inn)
    plan.our_inn = seen.most_common(1)[0][0] if seen else ""
    names = Counter()
    for line in mine:
        quoted = re.search(r'"([^"]+)"', line.who)
        if quoted and len(_letters(quoted.group(1))) >= 3:
            names[_letters(quoted.group(1))] += 1
    plan.our_names = {name for name, _count in names.most_common(1)}


# ---------- pairs: our own transfers and currency deals ----------


def _is_conversion(line):
    return bool(CONVERSION.search(line.purpose))


def _rate(line):
    match = RATE.search(line.purpose)
    return Decimal(match.group(1).replace(",", ".")) if match else None


def _fits(out_line, in_line):
    """The two halves of one deal: som on one side is the other currency times the bank's rate."""
    kgs, other = (out_line, in_line) if out_line.account.currency == "KGS" else (in_line, out_line)
    if kgs.account.currency != "KGS" or other.account.currency == "KGS":
        return False
    rate = _rate(out_line) or _rate(in_line)
    if rate is None:
        return True
    expected = other.amount * rate
    return abs(kgs.amount - expected) <= max(Decimal("1"), expected * Decimal("0.0005"))


def pair_lines(plan):
    ours = set().union(*(account.numbers for account in plan.accounts.values()))
    conversions_out = [
        line for line in plan.lines if line.direction == "out" and _is_conversion(line)
    ]
    conversions_in = [
        line for line in plan.lines if line.direction == "in" and _is_conversion(line)
    ]
    for out_line in conversions_out:
        candidates = [
            line
            for line in conversions_in
            if line.pair is None
            and line.account.bank == out_line.account.bank
            and line.account.currency != out_line.account.currency
            and abs((line.date - out_line.date).days) <= 1
            and _fits(out_line, line)
        ]
        if candidates:
            match = min(candidates, key=lambda line: abs((line.date - out_line.date).days))
            out_line.pair, match.pair = match, out_line
            for line in (out_line, match):
                line.operation, line.rule = "convert", "обмен"
    for line in conversions_out + conversions_in:
        if line.pair is None:
            line.operation, line.rule, line.check = "convert", "обмен", True
            line.note = "нет второй половины обмена в выписках"
    transfers_out = [
        line
        for line in plan.lines
        if line.direction == "out"
        and line.pair is None
        and line.operation == UNKNOWN
        and line.who_account in ours
    ]
    transfers_in = [
        line
        for line in plan.lines
        if line.direction == "in"
        and line.pair is None
        and line.operation == UNKNOWN
        and line.who_account in ours
    ]
    for out_line in transfers_out:
        candidates = [
            line
            for line in transfers_in
            if line.pair is None
            and line.account is not out_line.account
            and line.account.currency == out_line.account.currency
            and line.amount == out_line.amount
            and 0 <= (line.date - out_line.date).days <= 5
            and out_line.account.numbers & {line.who_account}
        ]
        if candidates:
            match = min(candidates, key=lambda line: (line.date - out_line.date).days)
            out_line.pair, match.pair = match, out_line
            for line in (out_line, match):
                line.operation, line.rule = "transfer-bank", "свой перевод"
    # Some banks name neither side: «Пополнение счета» out of one account of ours and in from us on another.
    for out_line in plan.lines:
        if (
            out_line.direction != "out"
            or out_line.operation != UNKNOWN
            or not _ours(out_line, plan, allow_blank=True)
        ):
            continue
        if "пополнение" not in out_line.purpose.lower():
            continue
        candidates = [
            line
            for line in plan.lines
            if line.direction == "in"
            and line.operation == UNKNOWN
            and line.account is not out_line.account
            and line.account.currency == out_line.account.currency
            and line.amount == out_line.amount
            and 0 <= (line.date - out_line.date).days <= 5
            and _ours(line, plan)
        ]
        if candidates:
            match = min(candidates, key=lambda line: (line.date - out_line.date).days)
            out_line.pair, match.pair = match, out_line
            for line in (out_line, match):
                line.operation, line.rule = "transfer-bank", "свой перевод"


def _ours(line, plan, allow_blank=False):
    """The other side of the line is our company: our INN or our name, or no name at all when allowed."""
    if plan.our_inn and line.who_inn == plan.our_inn:
        return True
    name = _letters(line.who)
    if any(ours in name for ours in plan.our_names):
        return True
    return allow_blank and not line.who and not line.who_inn


# ---------- rules ----------


def _clean_name(text):
    """The bank's name of a person or a company, without the bank's extra words."""
    return re.sub(r"\s+", " ", text.replace("?", "й")).strip()[:120]


def apply_rules(plan, rules):
    for line in plan.lines:
        if line.operation != UNKNOWN:
            continue
        for rule in rules:
            if rule.matches(line):
                line.operation = rule.operation
                line.article = rule.article
                line.party = _clean_name(line.who) if rule.party == "=Банк" else rule.party
                line.note = rule.note
                line.check = rule.check
                line.rule = str(rule.number)
                line.rate = rule.rate
                line.books_amount = rule.books_amount
                line.replaces = rule.replaces
                line.fee = rule.fee
                line.extra = rule.extra
                break
        else:
            line.check = True
            line.note = "нет правила"


# ---------- what the 1C load already has ----------


@dataclass
class Booked:
    pk: int
    number: str
    date: date
    operation: str
    amount: Decimal
    direction: str
    party: str
    qr: bool
    lines: list = field(default_factory=list)


def read_books(plan):
    """Money documents already on our bank accounts in the program (from the 1C cash load), by account name."""
    from apps.finance.models import MONEY_IN_EFFECTS, CashOperation, MoneyDocument, PaymentMethod

    names = {account.name for account in plan.accounts.values()}
    found = defaultdict(list)
    rows = (
        MoneyDocument.objects.filter(document__reversal__isnull=True, document__state="POSTED")
        .select_related("account", "counter_account", "operation", "party", "document")
        .order_by("document__effective_date", "pk")
    )
    for money in rows:
        plan.books_until = max(
            plan.books_until or money.document.effective_date, money.document.effective_date
        )
        effect = money.operation.effect
        exchange = effect in (CashOperation.Effect.TRANSFER, CashOperation.Effect.CONVERT)
        if money.account.name in names:
            direction = "in" if effect in MONEY_IN_EFFECTS else "out"
            found[money.account.name].append(
                Booked(
                    money.pk,
                    money.document.number,
                    money.document.effective_date,
                    money.operation.code,
                    money.amount,
                    direction,
                    money.party.name if money.party else "",
                    money.payment_method == PaymentMethod.QR,
                )
            )
        if exchange and money.counter_account and money.counter_account.name in names:
            found[money.counter_account.name].append(
                Booked(
                    money.pk,
                    money.document.number,
                    money.document.effective_date,
                    money.operation.code,
                    money.destination_amount,
                    "in",
                    "",
                    False,
                )
            )
    plan.books = found


def apply_moves(plan):
    """The 1C document keeps only the rest on its day; the part goes to the bank's day, or into the opening."""
    openings = {account.name: account.opening_date for account in plan.accounts.values()}
    for move in plan.moves:
        found = [
            item
            for item in plan.books.get(move.account, [])
            if item.date == move.date
            and item.amount == move.amount
            and move.party.lower() in item.party.lower()
        ]
        if len(found) != 1:
            continue
        move.item = item = found[0]
        item.amount -= move.part
        if move.new_date >= openings.get(move.account, move.new_date):
            plan.books[move.account].append(
                Booked(
                    item.pk,
                    item.number,
                    move.new_date,
                    item.operation,
                    move.part,
                    item.direction,
                    item.party,
                    item.qr,
                )
            )


def match_books(plan):
    """Lines the books already have: one to one first (same account, direction and sum, up to 3 days apart),
    then cash deposits by the day's sum, then QR by the month's sum."""
    for account_name, booked in plan.books.items():
        lines = [
            line
            for line in plan.lines
            if line.account.name == account_name and line.pair is None and line.operation != "skip"
        ]
        free = list(booked)

        def take(line, items):
            for item in items:
                free.remove(item)
                item.lines.append(line)
            line.books.extend(items)

        # 1. One to one, the nearest day first. QR goes by the month only: the bank pays QR back as a day's sum.
        for line in lines:
            fits = SAME_IN_BOOKS.get(line.operation)
            if not fits:
                continue
            candidates = [
                item
                for item in free
                if (not item.qr or line.operation == "receive-customer")
                and item.operation in fits
                and item.direction == line.direction
                and item.amount == line.amount
                and abs((item.date - line.date).days) <= 3
            ]
            if candidates:
                item = min(
                    candidates, key=lambda item: (abs((item.date - line.date).days), item.pk)
                )
                take(line, [item])
                if item.operation != line.operation:
                    line.check = True
                    line.note = _join(
                        line.note,
                        f"В 1С это «{OPERATIONS.get(item.operation, item.operation)}» {item.number}.",
                    )
        # 2. Cash deposits by the day's sum.
        days = defaultdict(list)
        for line in lines:
            if line.operation == "deposit-to-bank" and not line.books:
                days[line.date].append(line)
        for day, group in sorted(days.items()):
            items = [
                item for item in free if item.operation == "deposit-to-bank" and item.date == day
            ]
            found = _same_sum(items, group)
            if found:
                items, group = found
                for line in group:
                    line.books.extend(items)
                for item in items:
                    free.remove(item)
                    item.lines.extend(group)
        # 3. QR by the month's sum; what is left is shown, not hidden.
        months = defaultdict(list)
        for line in lines:
            if line.operation == "qr" and not line.books:
                months[(line.date.year, line.date.month)].append(line)
        booked_qr = defaultdict(list)
        for item in free:
            if item.qr:
                booked_qr[(item.date.year, item.date.month)].append(item)
        for month in sorted(set(months) | set(booked_qr)):
            group, items = months.get(month, []), booked_qr.get(month, [])
            # The bank kept the fee back: the books have the sum before it, and not what 1C never wrote.
            bank = sum(
                (line.amount + (line.fee or ZERO) - (line.extra or ZERO) for line in group), ZERO
            )
            books = sum((item.amount for item in items), ZERO)
            for line in group:
                line.books.extend(items or ["QR"])
            for item in items:
                free.remove(item)
                item.lines.extend(group)
            if bank != books:
                plan.residuals.append((account_name, month, bank, books))
        plan.unmatched_books.extend((account_name, item) for item in free)
    _deposits_elsewhere(plan)
    # Cash comes from 1C only up to its last day: a deposit or a withdrawal after it has no cash in the program yet.
    if plan.books_until:
        for line in plan.lines:
            if line.is_new and line.operation in CASH_SIDE and line.date > plan.books_until:
                line.check = True
                line.note = _join(
                    line.note,
                    f"После {plan.books_until:%d.%m.%Y}: касса из 1С загружена только по этот день.",
                )


MOVED_DAYS = 7
MOVED_OPERATIONS = ("receive-customer", "deposit-to-bank", "convert-from-cash", "group-in")


def _som(line):
    """The line's sum in som: its own, or the foreign sum times the rule's rate."""
    if line.account.currency == "KGS":
        return line.amount
    return (line.amount * line.rate).quantize(CENT) if line.rate else None


def _deposits_elsewhere(plan):
    """A 1C cash deposit the statement of its account does not have, found as money that came to us
    some other way: on another account (1C keeps one bank account), or a few days apart.
    The line is then in the books; a deposit on another account is moved by a correcting transfer."""
    left = []
    for account_name, item in sorted(
        plan.unmatched_books, key=lambda pair: (pair[1].date, pair[1].pk)
    ):
        if item.operation != "deposit-to-bank" or item.direction != "in":
            left.append((account_name, item))
            continue
        candidates = [
            line
            for line in plan.lines
            if line.is_new
            and line.direction == "in"
            and line.operation in MOVED_OPERATIONS
            and (line.books_amount or _som(line)) == item.amount
            and abs((line.date - item.date).days) <= MOVED_DAYS
        ]
        if not candidates:
            left.append((account_name, item))
            continue
        line = min(
            candidates,
            key=lambda line: (abs((line.date - item.date).days), line.account.name != account_name),
        )
        line.books.append(item)
        item.lines.append(line)
        line.check = True
        where = "" if line.account.name == account_name else f" на «{account_name}»"
        line.note = _join(
            line.note, f"В 1С это взнос {item.number} от {item.date:%d.%m.%Y}{where}."
        )
        if line.account.name != account_name:
            line.moved_from, line.moved_amount = account_name, item.amount
    plan.unmatched_books = left


def find_replaced(plan):
    """The 1C cash document a line replaces (rule column «Заменить в 1С»: words of its comment), when 1C
    wrote the bank's money as something else: same sum, up to 7 days apart, not reversed yet."""
    from apps.finance.models import MoneyAccount, MoneyDocument

    for line in plan.lines:
        if not line.replaces or not line.is_new:
            continue
        amount = line.books_amount or line.amount
        found = list(
            MoneyDocument.objects.filter(
                account__kind=MoneyAccount.Kind.CASH,
                amount=amount,
                document__state="POSTED",
                document__reversal__isnull=True,
                document__note__icontains=line.replaces,
                document__effective_date__range=(
                    date.fromordinal(line.date.toordinal() - MOVED_DAYS),
                    date.fromordinal(line.date.toordinal() + MOVED_DAYS),
                ),
            ).select_related("document")
        )
        line.check = True
        if len(found) == 1:
            line.replaced = found[0]
            line.note = _join(
                line.note,
                f"Вместо документа 1С {found[0].document.number} от {found[0].document.effective_date:%d.%m.%Y} "
                f"«{found[0].document.note}»: он сторнируется.",
            )
        else:
            line.note = _join(
                line.note,
                f"Документов 1С «{line.replaces}» на {money(amount)}: {len(found)}, нужен один.",
            )


def _join(*parts):
    return " ".join(part for part in parts if part)


def _same_sum(items, lines):
    """A part of the day's deposits in the books and a part of the bank's that add up to the same sum,
    the biggest parts first. A day has a few deposits, so every part is tried."""
    if not items or not lines or len(items) > 12 or len(lines) > 12:
        return None
    for size_lines in range(len(lines), 0, -1):
        for some_lines in combinations(lines, size_lines):
            total = sum(line.amount for line in some_lines)
            for size_items in range(len(items), 0, -1):
                for some_items in combinations(items, size_items):
                    if sum(item.amount for item in some_items) == total:
                        return list(some_items), list(some_lines)
    return None


# ---------- the whole plan ----------


def read(folder, until, *, with_books=True):
    folder = Path(folder)
    plan = Plan(folder=folder, until=until, accounts=read_accounts(folder))
    rules = read_rules(folder)
    read_statements(plan)
    pair_lines(plan)
    apply_rules(plan, rules)
    plan.moves = read_moves(folder)
    if with_books:
        read_books(plan)
        apply_moves(plan)
        match_books(plan)
        find_replaced(plan)
    return plan


def money(value):
    return f"{value:,.2f}".replace(",", " ")


def write_review(plan, path):
    head = [
        "Счёт",
        "Дата",
        "Номер",
        "Приход",
        "Расход",
        "Кто в банке",
        "Назначение",
        "Операция у нас",
        "Статья",
        "Контрагент",
        "Пара",
        "Уже в программе",
        "Правило",
        "Проверить",
        "Пояснение",
        "Комиссия",
        "Не записано в 1С",
        "Файл",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(head)
        for line in plan.lines:
            pair = ""
            if line.pair is not None:
                pair = (
                    f"{line.pair.account.name} {line.pair.date:%d.%m.%Y} {money(line.pair.amount)}"
                )
            books = ", ".join(
                item
                if isinstance(item, str)
                else f"{item.number} {item.date:%d.%m} {money(item.amount)}"
                for item in line.books
            )
            writer.writerow(
                [
                    line.account.name,
                    f"{line.date:%d.%m.%Y}",
                    line.number,
                    money(line.amount) if line.direction == "in" else "",
                    money(line.amount) if line.direction == "out" else "",
                    line.who,
                    line.purpose,
                    OPERATIONS.get(line.operation, "не разобрано"),
                    line.article,
                    line.party,
                    pair,
                    books,
                    line.rule,
                    "да" if line.check else "",
                    line.note,
                    money(line.fee) if line.fee else "",
                    money(line.extra) if line.extra else "",
                    line.file,
                ]
            )


def summary(plan):
    out = [
        f"Строк в выписках по {plan.until:%d.%m.%Y}: {len(plan.lines)}; позже: {len(plan.later)}."
    ]
    counts = Counter()
    sums = defaultdict(lambda: ZERO)
    for line in plan.lines:
        state = (
            "уже в программе"
            if line.books
            else ("пара" if not line.is_new and line.pair else "новый документ")
        )
        if line.operation == "skip":
            state = "не загружается"
        counts[(line.operation, state)] += 1
        sums[(line.operation, state)] += line.amount
    for (operation, state), count in sorted(
        counts.items(), key=lambda item: (OPERATIONS.get(item[0][0], "я"), item[0][1])
    ):
        out.append(
            f"  {OPERATIONS.get(operation, 'НЕ РАЗОБРАНО')} — {state}: {count} строк на {money(sums[(operation, state)])}"
        )
    moved = [move for move in plan.moves if move.item is not None]
    if moved:
        out.append(
            f"  Документ 1С по дате банка: {len(moved)} на {money(sum((move.part for move in moved), ZERO))}"
        )
    extras = [line for line in plan.lines if line.extra]
    if extras:
        out.append(
            f"  {EXTRA_TITLE} — новый документ: {len(extras)} строк на {money(sum((line.extra for line in extras), ZERO))}"
        )
    fees = [line for line in plan.lines if line.fee]
    if fees:
        out.append(
            f"  {FEE_TITLE} — новый документ: {len(fees)} строк на {money(sum((line.fee for line in fees), ZERO))}"
        )
    if plan.warnings:
        out.append("Замечания к файлам:")
        out.extend(f"  {text}" for text in plan.warnings)
    return "\n".join(out)


def _month_end(year, month):
    following = date(year + (month == 12), month % 12 + 1, 1)
    return date.fromordinal(following.toordinal() - 1)


def reconcile(plan):
    """For every account: the bank's turnover and balance by month next to the program's after the load."""
    out = [f"# Сверка банка на {plan.until:%d.%m.%Y}", ""]
    out.append(
        "«Банк» — по строкам выписок. «У нас после загрузки» — документы, которые уже есть в программе "
        "(из загрузки кассы 1С), и новые документы из выписок. Разница объясняется ниже по счёту."
    )
    for account in sorted(plan.accounts.values(), key=lambda a: (a.bank, a.currency)):
        lines = [line for line in plan.lines if line.account is account]
        booked = plan.books.get(account.name, [])
        if not lines and not booked:
            continue
        out += ["", f"## {account.name} ({account.currency})", ""]
        out.append(f"Остаток на {account.opening_date:%d.%m.%Y}: {money(account.opening)}")
        for move in plan.moves:
            if move.account == account.name and move.item is not None:
                out.append(
                    f"\nДокумент 1С {move.item.number} от {move.date:%d.%m.%Y} на {money(move.amount)}: "
                    f"{money(move.part)} из него по банку {move.new_date:%d.%m.%Y} — {move.note}"
                )
        out += [
            "",
            "| Месяц | Банк приход | Банк расход | Банк остаток | У нас приход | У нас расход | У нас остаток |  |",
            "|---|---|---|---|---|---|---|---|",
        ]
        months = sorted(
            {(line.date.year, line.date.month) for line in lines}
            | {(item.date.year, item.date.month) for item in booked}
        )
        bank_balance = ours_balance = account.opening
        for year, month in months:
            in_month = [
                line for line in lines if (line.date.year, line.date.month) == (year, month)
            ]
            bank_in = sum((line.amount for line in in_month if line.direction == "in"), ZERO)
            bank_out = sum((line.amount for line in in_month if line.direction == "out"), ZERO)
            new = [line for line in in_month if not line.books and line.operation != "skip"]
            ours_in = sum((line.amount for line in new if line.direction == "in"), ZERO)
            ours_out = sum((line.amount for line in new if line.direction == "out"), ZERO)
            for item in booked:
                if (item.date.year, item.date.month) == (year, month):
                    if item.direction == "in":
                        ours_in += item.amount
                    else:
                        ours_out += item.amount
            # A 1C deposit found on another account: the correcting transfer brings it here.
            for line in plan.lines:
                if line.moved_from and (line.date.year, line.date.month) == (year, month):
                    if line.account is account:
                        ours_in += line.amount
                    if line.moved_from == account.name:
                        ours_out += line.moved_amount
            # What the bank kept back from a line is posted as a bank fee.
            ours_out += sum((line.fee or ZERO for line in in_month), ZERO)
            ours_in += sum((line.extra or ZERO for line in in_month), ZERO)
            bank_balance += bank_in - bank_out
            ours_balance += ours_in - ours_out
            mark = (
                "сходится"
                if bank_balance == ours_balance
                else f"разница {money(ours_balance - bank_balance)}"
            )
            out.append(
                f"| {month:02d}.{year} | {money(bank_in)} | {money(bank_out)} | {money(bank_balance)} | "
                f"{money(ours_in)} | {money(ours_out)} | {money(ours_balance)} | {mark} |"
            )
        files = [
            info
            for info in plan.files
            if info["account"] is account and info["opening"] is not None
        ]
        for info in sorted(files, key=lambda info: info["start"] or date.min):
            before = account.opening + sum(
                (line.signed for line in lines if info["start"] and line.date < info["start"]), ZERO
            )
            same = "сходится" if before == info["opening"] else f"у нас {money(before)}"
            out.append(
                f"\nВыписка {info['file']}: остаток на {info['start']:%d.%m.%Y} по банку {money(info['opening'])} — {same}."
            )
        unequal, seen = [], set()
        for line in lines:
            items = [item for item in line.books if not isinstance(item, str)]
            if not items or line.moved_from or line.operation == "qr" or id(items[0]) in seen:
                continue
            seen.update(id(item) for item in items)
            group = {id(other): other for item in items for other in item.lines}.values()
            books, bank_sum = (
                sum(item.amount for item in items),
                sum(other.amount + (other.fee or ZERO) - (other.extra or ZERO) for other in group),
            )
            if books != bank_sum:
                unequal.append((line, items, books, bank_sum))
        if unequal:
            out += ["", "Сопоставлено с документом 1С на другую сумму:", ""]
            for line, items, books, bank_sum in unequal:
                out.append(
                    f"- {line.date:%d.%m.%Y} банк {money(bank_sum)}, в 1С {money(books)} "
                    f"({', '.join(item.number for item in items)}), разница {money(bank_sum - books)}: {line.note}"
                )
        extra = [item for name, item in plan.unmatched_books if name == account.name]
        if extra:
            total = sum(
                (item.amount if item.direction == "in" else -item.amount for item in extra), ZERO
            )
            out += [
                "",
                f"В программе есть, в выписке нет ({len(extra)} документов, {money(total)}):",
                "",
            ]
            for item in extra:
                sign = "+" if item.direction == "in" else "−"
                out.append(
                    f"- {item.date:%d.%m.%Y} {item.number} {OPERATIONS.get(item.operation, item.operation)} {item.party} {sign}{money(item.amount)}"
                )
        rest = [r for r in plan.residuals if r[0] == account.name]
        if rest:
            out += ["", "QR по месяцам: в банке и в программе (из 1С):", ""]
            for _name, (year, month), bank, books in rest:
                out.append(
                    f"- {month:02d}.{year}: банк {money(bank)}, в программе {money(books)}, разница {money(bank - books)}"
                )
        skipped = [line for line in lines if line.operation == "skip"]
        if skipped:
            out += ["", "Не загружаются:", ""]
            out += [
                f"- {line.date:%d.%m.%Y} {money(line.signed)} {line.who}: {line.note or line.purpose[:80]}"
                for line in skipped
            ]
    if plan.later:
        out += [
            "",
            f"Строки после {plan.until:%d.%m.%Y} не загружаются: {len(plan.later)} на {money(sum((line.amount for line in plan.later), ZERO))}.",
        ]
    return "\n".join(out) + "\n"


# ---------- posting ----------

REFERENCE = "Выписка"
FEE_ARTICLE = "BANK"
FEE_TITLE = "Комиссия банка из возмещения"
EXTRA_TITLE = "QR сверх записанного в 1С"
PARTY_ROLE = {
    "receive-customer": "is_customer",
    "qr-customer": "is_customer",
    "pay-supplier": "is_supplier",
    "loan-take": "is_supplier",
    "loan-repay": "is_supplier",
    "group-in": "is_group",
    "group-out": "is_group",
    "withdraw-to-group": "is_group",
}


def _reference(line):
    return f"{REFERENCE} {line.date:%d.%m.%Y} №{line.number or '-'} {line.amount}"[:80]


def _note(line):
    parts = [
        line.note,
        f"Банк: {line.purpose}" if line.purpose else "",
        f"{line.who}" if line.who else "",
    ]
    return " · ".join(part for part in parts if part)


def refusals(plan):
    """What stops the posting, in words for the person who runs it. Empty when the plan can be posted."""
    from apps.finance.models import MoneyDocument

    out = []
    unknown = [line for line in plan.lines if line.operation == UNKNOWN]
    if unknown:
        out.append(f"Строк без правила: {len(unknown)}. Дайте им правило в правила-банка.csv.")
    qr = [line for line in plan.lines if line.is_new and line.operation == "qr"]
    if qr:
        out.append(
            f"QR без документов 1С за тот же месяц: {len(qr)} строк. Сначала загрузите QR из 1С за эти месяцы."
        )
    for move in plan.moves:
        if move.item is None:
            out.append(
                f"перенос-1с.csv: не найден один документ 1С «{move.party}» на {money(move.amount)} "
                f"от {move.date:%d.%m.%Y} на счёте «{move.account}»."
            )
    lost = [line for line in plan.lines if line.replaces and line.is_new and line.replaced is None]
    for line in lost:
        out.append(
            f"{line.account.name} {line.date:%d.%m.%Y} {money(line.amount)}: не найден один документ 1С «{line.replaces}» для замены."
        )
    late = [
        line
        for line in plan.lines
        if line.is_new
        and line.operation in CASH_SIDE
        and plan.books_until
        and line.date > plan.books_until
    ]
    if late:
        out.append(
            f"Касса из 1С загружена по {plan.books_until:%d.%m.%Y}, а в выписках позже есть взносы или снятия "
            f"({len(late)} строк). Загрузите выписки с --until {plan.books_until:%d.%m.%Y} или сначала догрузите кассу."
        )
    if MoneyDocument.objects.filter(external_reference__startswith=f"{REFERENCE} ").exists():
        out.append(
            "Выписки уже проведены. Чтобы провести заново, начните с загрузки 1С в чистую базу."
        )
    return out


def post(plan, *, actor=None):
    """Posts the plan's new lines in one transaction. Returns (counts by operation, problems)."""
    from django.core.exceptions import ValidationError
    from django.db import transaction

    from apps.core.models import Party
    from apps.core.services import record_opening, reverse_document
    from apps.finance.models import (
        CashOperation,
        ExpenseCategory,
        MoneyAccount,
        MoneyDocument,
        MoneyMove,
        OpeningMoneyLine,
        PaymentMethod,
    )
    from apps.finance.services import record_money

    stop = refusals(plan)
    if stop:
        raise BankError("\n".join(stop))
    posted = Counter()
    problems = []
    with transaction.atomic():
        operations = {row.code: row for row in CashOperation.objects.all()}
        articles = {row.code: row for row in ExpenseCategory.objects.all()}
        needed = {line.article for line in plan.lines if line.is_new and line.article}
        if any(line.fee for line in plan.lines):
            needed.add(FEE_ARTICLE)
        missing = sorted(needed - set(articles))
        if missing:
            raise BankError(f"Нет статей с кодами: {', '.join(missing)}.")
        accounts = {}
        for account in plan.accounts.values():
            row = MoneyAccount.objects.filter(name=account.name).first()
            if row is None:
                row = MoneyAccount.objects.create(
                    name=account.name, kind=MoneyAccount.Kind.BANK, currency=account.currency
                )
            elif row.kind != MoneyAccount.Kind.BANK or row.currency != account.currency:
                raise BankError(
                    f"Счёт «{account.name}» в программе не банковский или не в {account.currency}."
                )
            accounts[account.name] = row
        cash_side = [
            line
            for line in plan.lines
            if line.is_new
            and line.operation
            in (
                "deposit-to-bank",
                "withdraw-from-bank",
                "withdraw-to-group",
                "convert-from-cash",
            )
        ]
        cash = None
        if cash_side:
            desks = list(
                MoneyAccount.objects.filter(
                    kind=MoneyAccount.Kind.CASH, currency="KGS", active=True
                )
            )
            if len(desks) != 1:
                raise BankError(
                    f"Для взносов и снятий нужна одна касса в сомах, а их в программе {len(desks)}."
                )
            cash = desks[0]
        # Minus is allowed while posting, as the 1C load does; the lowest balance is told afterwards.
        touched = list(accounts.values()) + ([cash] if cash else [])
        limits = {row.pk: row.overdraft_limit for row in touched}
        MoneyAccount.objects.filter(pk__in=limits).update(overdraft_limit=Decimal("10") ** 15)
        for row in touched:
            row.refresh_from_db()

        by_date = defaultdict(list)
        early = defaultdict(lambda: ZERO)
        for move in plan.moves:
            if move.new_date < plan.accounts_by_name[move.account].opening_date:
                early[move.account] += move.part
        for account in plan.accounts.values():
            amount = account.opening - early[account.name]
            if (
                amount
                and not OpeningMoneyLine.objects.filter(account=accounts[account.name]).exists()
            ):
                by_date[account.opening_date].append(
                    {"account": accounts[account.name], "amount": amount}
                )
        for when, rows in sorted(by_date.items()):
            note = f"Остатки банковских счетов на {when:%d.%m.%Y} по выпискам"
            for account in plan.accounts.values():
                if early[account.name] and account.opening_date == when:
                    note += (
                        f"; {account.name}: по банку {money(account.opening)}, из них "
                        f"{money(early[account.name])} записаны документами раньше этой даты (перенос-1с.csv)"
                    )
            record_opening(effective_date=when, money=rows, note=note, actor=actor)
            posted["Начальные остатки банка"] += len(rows)

        # Part of a 1C document came on the bank's day: the document is written again as two.
        for move in plan.moves:
            money_row = MoneyDocument.objects.select_related(
                "document", "operation", "party", "account", "expense_category"
            ).get(pk=move.item.pk)
            if money_row.counter_account_id:
                raise BankError(
                    f"перенос-1с.csv: документ {money_row.document.number} — перевод между счетами, его не делят."
                )
            old = money_row.document
            same = {
                "operation": money_row.operation,
                "account": money_row.account,
                "party": money_row.party,
                "payment_method": money_row.payment_method,
                "expense_category": money_row.expense_category,
                "counterparty": money_row.counterparty,
                "actor": actor,
            }
            try:
                reverse_document(
                    old,
                    effective_date=old.effective_date,
                    note=f"Исправление по выписке: {money(move.part)} из этой суммы пришли в банк {move.new_date:%d.%m.%Y}.",
                    actor=actor,
                )
                rest = money_row.amount - move.part
                if rest:
                    record_money(
                        amount=rest,
                        effective_date=old.effective_date,
                        note=f"{old.note} · {money(move.part)} из этой суммы — по банку {move.new_date:%d.%m.%Y}, записаны отдельно",
                        external_reference=f"{REFERENCE} перенос {old.number}"[:80],
                        **same,
                    )
                record_money(
                    amount=move.part,
                    effective_date=move.new_date,
                    note=f"{move.note} · 1С: {old.number} от {old.effective_date:%d.%m.%Y}, {old.note}",
                    external_reference=f"{REFERENCE} перенос {old.number} на {move.new_date:%d.%m.%Y}"[
                        :80
                    ],
                    **same,
                )
            except ValidationError as error:
                raise BankError(
                    f"перенос-1с.csv, документ {old.number}: {'; '.join(error.messages)}"
                ) from error
            posted["Документ 1С по дате банка"] += 1

        parties = {}

        def party_of(line, role=None):
            role = role or PARTY_ROLE[line.operation]
            key = (line.party.lower(), role)
            if key not in parties:
                party = Party.objects.filter(name__iexact=line.party).first()
                if party is None:
                    party = Party(
                        name=line.party,
                        inn=line.who_inn if role != "is_group" else "",
                        note="Из выписок банка",
                    )
                if not getattr(party, role):
                    setattr(party, role, True)
                    party.save()
                parties[key] = party
            return parties[key]

        new = sorted(
            (line for line in plan.lines if line.is_new),
            # In a day: money in first, then our transfers and exchanges, then payments out.
            key=lambda line: (
                line.date,
                0 if line.direction == "in" else (1 if line.pair else 2),
                line.account.name,
                line.number,
            ),
        )
        for line in new:
            account = accounts[line.account.name]
            base = {
                "amount": line.amount,
                "effective_date": line.date,
                "note": _note(line),
                "actor": actor,
                "external_reference": _reference(line),
            }
            try:
                if line.replaced is not None:
                    # 1C wrote this money as something else: its document is reversed, its comment stays.
                    old = line.replaced.document
                    reverse_document(
                        old,
                        effective_date=old.effective_date,
                        note=f"Исправление по выписке: это «{OPERATIONS[line.operation]}» «{account.name}» {line.date:%d.%m.%Y}.",
                        actor=actor,
                    )
                    base["note"] = old.note
                    posted["Сторно документа 1С"] += 1
                if line.operation in ("expense", "income"):
                    record_money(
                        operation=operations[line.operation],
                        account=account,
                        expense_category=articles[line.article],
                        counterparty=_clean_name(line.who),
                        **base,
                    )
                elif line.operation == "qr-customer":
                    record_money(
                        operation=operations["receive-customer"],
                        account=account,
                        party=party_of(line),
                        payment_method=PaymentMethod.QR,
                        **base,
                    )
                elif line.operation in (
                    "receive-customer",
                    "pay-supplier",
                    "group-in",
                    "group-out",
                    "loan-take",
                    "loan-repay",
                ):
                    record_money(
                        operation=operations[line.operation],
                        account=account,
                        party=party_of(line),
                        **base,
                    )
                elif line.operation == "deposit-to-bank":
                    record_money(
                        operation=operations["deposit-to-bank"],
                        account=cash,
                        counter_account=account,
                        **base,
                    )
                elif line.operation == "withdraw-from-bank":
                    record_money(
                        operation=operations["withdraw-from-bank"],
                        account=account,
                        counter_account=cash,
                        **base,
                    )
                elif line.operation == "withdraw-to-group":
                    record_money(
                        operation=operations["withdraw-from-bank"],
                        account=account,
                        counter_account=cash,
                        **base,
                    )
                    base["external_reference"] = ""
                    record_money(
                        operation=operations["group-out"],
                        account=cash,
                        party=party_of(line),
                        **base,
                    )
                elif line.operation == "convert-from-cash":
                    som = (line.amount * line.rate).quantize(CENT)
                    record_money(
                        operation=operations["convert"],
                        account=cash,
                        counter_account=account,
                        **{**base, "amount": som},
                        destination_amount=line.amount,
                    )
                elif line.operation == "transfer-bank":
                    record_money(
                        operation=operations["transfer-bank"],
                        account=account,
                        counter_account=accounts[line.pair.account.name],
                        **base,
                    )
                elif line.operation == "convert":
                    if line.pair is None:
                        raise BankError(
                            f"{line.account.name} {line.date:%d.%m.%Y} {line.amount}: у обмена нет второй половины."
                        )
                    record_money(
                        operation=operations["convert"],
                        account=account,
                        counter_account=accounts[line.pair.account.name],
                        destination_amount=line.pair.amount,
                        **base,
                    )
                else:
                    raise BankError(
                        f"{line.account.name} {line.date:%d.%m.%Y} {line.amount}: операция «{line.operation}» не проводится."
                    )
            except ValidationError as error:
                raise BankError(
                    f"{line.account.name} {line.date:%d.%m.%Y} {line.amount} {OPERATIONS[line.operation]}: {'; '.join(error.messages)}"
                ) from error
            posted[OPERATIONS[line.operation]] += 1

        # 1C put a deposit on another account than the bank did: one correcting transfer moves it.
        for line in sorted(
            (line for line in plan.lines if line.moved_from), key=lambda line: line.date
        ):
            source = accounts[line.moved_from]
            target = accounts[line.account.name]
            item = line.books[0]
            when = max(line.date, item.date)
            kwargs = {
                "account": source,
                "counter_account": target,
                "amount": line.moved_amount,
                "effective_date": when,
                "actor": actor,
                "note": (
                    f"Исправление по выписке: в 1С взнос {item.number} от {item.date:%d.%m.%Y} записан на «{source.name}», "
                    f"а деньги пришли на «{target.name}» {line.date:%d.%m.%Y}. {line.note}"
                ),
            }
            try:
                if source.currency == target.currency:
                    record_money(operation=operations["transfer-bank"], **kwargs)
                else:
                    record_money(
                        operation=operations["convert"], destination_amount=line.amount, **kwargs
                    )
            except ValidationError as error:
                raise BankError(
                    f"{target.name} {line.date:%d.%m.%Y} {line.amount} исправление счёта взноса: {'; '.join(error.messages)}"
                ) from error
            posted["Исправление счёта взноса из 1С"] += 1

        # What the bank kept back from a line (1% of a QR from another bank's app) is a bank fee that day.
        for line in sorted((line for line in plan.lines if line.fee), key=lambda line: line.date):
            try:
                record_money(
                    operation=operations["expense"],
                    account=accounts[line.account.name],
                    expense_category=articles[FEE_ARTICLE],
                    counterparty=_clean_name(line.who),
                    amount=line.fee,
                    effective_date=line.date,
                    note=f"Банк удержал из строки {money(line.amount)}. {line.note}".strip(),
                    actor=actor,
                    external_reference=f"{REFERENCE} {line.date:%d.%m.%Y} №{line.number or '-'} комиссия {line.fee}"[
                        :80
                    ],
                )
            except ValidationError as error:
                raise BankError(
                    f"{line.account.name} {line.date:%d.%m.%Y} комиссия {line.fee}: {'; '.join(error.messages)}"
                ) from error
            posted[FEE_TITLE] += 1

        # The bank paid more than 1C wrote: the rest is a QR payment of the rule's party that day.
        for line in sorted((line for line in plan.lines if line.extra), key=lambda line: line.date):
            try:
                record_money(
                    operation=operations["receive-customer"],
                    account=accounts[line.account.name],
                    party=party_of(line, "is_customer"),
                    payment_method=PaymentMethod.QR,
                    amount=line.extra,
                    effective_date=line.date,
                    note=f"Банк зачислил больше, чем записано в 1С. {line.note}".strip(),
                    actor=actor,
                    external_reference=f"{REFERENCE} {line.date:%d.%m.%Y} №{line.number or '-'} сверх 1С {line.extra}"[
                        :80
                    ],
                )
            except ValidationError as error:
                raise BankError(
                    f"{line.account.name} {line.date:%d.%m.%Y} сверх 1С {line.extra}: {'; '.join(error.messages)}"
                ) from error
            posted[EXTRA_TITLE] += 1

        for pk, limit in limits.items():
            MoneyAccount.objects.filter(pk=pk).update(overdraft_limit=limit)
        # A bank tells the balance at the end of a day; the order inside a day is not known.
        for row in touched:
            days = defaultdict(lambda: ZERO)
            for when, delta in MoneyMove.objects.filter(account=row).values_list(
                "effective_date", "amount_delta"
            ):
                days[when] += delta
            running = lowest = ZERO
            low_day = None
            for when in sorted(days):
                running += days[when]
                if running < lowest:
                    lowest, low_day = running, when
            if lowest < 0:
                problems.append(
                    f"{row.name}: остаток на конец дня уходит в минус до {money(lowest)} ({low_day:%d.%m.%Y})."
                )
    return posted, problems
