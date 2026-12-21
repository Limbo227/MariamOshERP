"""What each cash or bank line of 1C becomes in the program.

The decisions live in two files next to the 1C reports, not in the code: they name people.

правила-1с.csv — rules, first match wins:
    №;Где;Операция 1С;Статья 1С;От кого 1С;Комментарий содержит;Дата;Сумма;Наша операция;Статья;Контрагент;Проверить;Пояснение;В документ
    «Где» is приход, расход or банк. Empty cells match anything. «Комментарий содержит» takes
    several words separated by «|». «Наша операция» is the code of a cash operation
    (apps/finance/reference_data.py) or one of: qr-via-cash, skip. «Контрагент» is the name in the
    program; «=Откуда» takes the 1C name of the line through the names file. For an expense or other
    income it is only written into the document («Кому / от кого»): such money makes no debt.
    «Пояснение» is for the person who checks; «В документ» (may be missing) is added to the note of
    the document.

контрагенты-1с.csv — names:
    Имя в 1С;Наше имя;Роль      roles: покупатель, группа, поставщик, сотрудник (several through «,»)
"""

from dataclasses import dataclass, field
from decimal import Decimal

from apps.onec.readers import ReportError, day, number, read_csv

OPERATIONS = {
    "receive-customer": "Поступление от покупателя",
    "pay-supplier": "Оплата поставщику",
    "expense": "Расход по статье",
    "deposit-to-bank": "Взнос наличных в банк",
    "withdraw-from-bank": "Снятие наличных из банка",
    "group-out": "Передача предприятию группы",
    "group-in": "Поступление от предприятия группы",
    "loan-give": "Выдача займа",
    "loan-return": "Возврат займа",
    "income": "Прочее поступление",
    "qr-via-cash": "QR, проведённый через кассу: приход переносится на счёт, взнос не нужен",
    "skip": "Не загружается",
}
PARTY_OPERATIONS = ("receive-customer", "pay-supplier", "group-out", "group-in", "loan-give", "loan-return")
ARTICLE_OPERATIONS = ("expense", "income")
ROLES = {"покупатель": "is_customer", "группа": "is_group", "поставщик": "is_supplier", "сотрудник": "is_employee"}
OPERATION_ROLE = {
    "receive-customer": "is_customer",
    "pay-supplier": "is_supplier",
    "group-out": "is_group",
    "group-in": "is_group",
}


@dataclass
class Rule:
    number: int
    where: str
    operation: str
    article: str
    party: str
    comment: tuple
    date: object
    amount: Decimal | None
    target: str
    target_article: str
    target_party: str
    check: bool
    note: str
    document_note: str = ""

    def matches(self, row):
        if self.where and self.where != row.source:
            return False
        if self.operation and self.operation != row.operation:
            return False
        if self.article and self.article != row.article:
            return False
        if self.party and self.party != row.party:
            return False
        if self.date and self.date != row.date:
            return False
        if self.amount is not None and self.amount != row.amount:
            return False
        if self.comment:
            text = row.comment.lower()
            if not any(word in text for word in self.comment):
                return False
        return True


@dataclass
class Decision:
    row: object
    operation: str
    article: str = ""
    party: str = ""
    check: bool = False
    note: str = ""
    rule: int = 0
    document_note: str = ""
    extra: dict = field(default_factory=dict)


def load_rules(path):
    rules = []
    for index, row in enumerate(read_csv(path), start=1):
        target = row.get("Наша операция", "").strip()
        if not target:
            continue
        if target not in OPERATIONS:
            raise ReportError(f"Правило {row.get('№') or index}: неизвестная операция «{target}».")
        words = tuple(word.strip().lower() for word in row.get("Комментарий содержит", "").split("|") if word.strip())
        amount = row.get("Сумма", "").strip()
        when = row.get("Дата", "").strip()
        rule = Rule(
            number=int(row.get("№") or index),
            where=row.get("Где", "").strip(),
            operation=row.get("Операция 1С", "").strip(),
            article=row.get("Статья 1С", "").strip(),
            party=row.get("От кого 1С", "").strip(),
            comment=words,
            date=day(when) if when else None,
            amount=number(amount) if amount else None,
            target=target,
            target_article=row.get("Статья", "").strip(),
            target_party=row.get("Контрагент", "").strip(),
            check=row.get("Проверить", "").strip().lower() in ("да", "1", "+"),
            note=row.get("Пояснение", "").strip(),
            document_note=row.get("В документ", "").strip(),
        )
        if rule.target in ARTICLE_OPERATIONS and not rule.target_article:
            raise ReportError(f"Правило {rule.number}: для «{OPERATIONS[rule.target]}» нужна статья.")
        if rule.target in PARTY_OPERATIONS and not rule.target_party:
            raise ReportError(f"Правило {rule.number}: для «{OPERATIONS[rule.target]}» нужен контрагент.")
        rules.append(rule)
    return rules


def load_names(path):
    """{1C name: (our name, {role flags})}."""
    names = {}
    for row in read_csv(path):
        source = row.get("Имя в 1С", "").strip()
        if not source:
            continue
        roles = set()
        for word in row.get("Роль", "").split(","):
            word = word.strip().lower()
            if not word:
                continue
            if word not in ROLES:
                raise ReportError(f"Контрагент «{source}»: неизвестная роль «{word}».")
            roles.add(ROLES[word])
        names[source] = ((row.get("Наше имя", "") or source).strip(), roles)
    return names


def our_name(names, source):
    return names.get(source, (source, set()))[0]


def classify(rows, rules, names):
    """A decision for every row; a row no rule matches is skipped and marked for checking."""
    decisions = []
    for row in rows:
        rule = next((rule for rule in rules if rule.matches(row)), None)
        if rule is None:
            decisions.append(Decision(row, "skip", check=True, note="Ни одно правило не подошло"))
            continue
        party = rule.target_party
        if party == "=Откуда":
            if not row.party:
                raise ReportError(f"Правило {rule.number}: у строки {row.key} нет «Откуда».")
            party = our_name(names, row.party)
        decisions.append(
            Decision(
                row,
                rule.target,
                article=rule.target_article,
                party=party,
                check=rule.check,
                note=rule.note,
                rule=rule.number,
                document_note=rule.document_note,
            )
        )
    return decisions
