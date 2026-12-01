"""Rebuild МБанк from the Mariam statements through June 2026.

Keeps three accounts: soms, rubles, tenge. Posts the January balances, the cash
deposits from Dastan Ergeshev (often through Mukhammed Tagaykulov), every
conversion, and the supplier payments. Later grain payments stay on the свод
date with the note «Взято напрямую со свода». Other bank expenses are skipped.
"""

import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from apps.core.models import Document, OpeningBalance, Party
from apps.core.services import record_opening
from apps.finance.models import (
    Allocation,
    CashOperation,
    MoneyAccount,
    MoneyDocument,
    MoneyMove,
    OpeningMoneyLine,
    OpeningPartyLine,
    OpenItem,
)
from apps.finance.queries import money_balance
from apps.finance.services import record_money
from apps.inventory.models import OpeningStockLine
from apps.procurement.models import PurchaseOrder

OUR = "1031520000048321"
JUNE = date(2026, 6, 30)
OPENING = {"KGS": Decimal("1857165.64"), "RUB": Decimal("6.22")}
# Bank payment amount -> (supplier key, specification, amount to allocate).
# None means the whole payment closes that 2026 specification. A smaller amount
# is the part of a combined SWIFT that the свод attributes to it.
SPEC_ALLOC = {
    Decimal("2439755"): ("antera", "10", None),
    Decimal("2545110"): ("antera", "10", None),
    Decimal("5580220"): ("antera", "10", None),
    Decimal("2129605"): ("antera", "10", None),
    Decimal("2303575"): ("antera", "10", Decimal("636495")),
    Decimal("1366887"): ("antera", "10", Decimal("388815")),
    Decimal("5736220"): ("bp", "1", None),
    Decimal("3661570"): ("bp", "1", None),
    Decimal("6431855"): ("bp", "1", None),
    Decimal("1930870"): ("bp", "1", None),
    Decimal("2046035"): ("bp", "1", None),
    Decimal("5712655"): ("bp", "2", None),
}
FILE_CURRENCY = {
    "1031520000048321 (1) (1).txt": "RUB",
    "1031520000048321 (1).txt": "KGS",
    "1031520000048321 (2) (1).txt": "RUB",
    "1031520000048321 (2).txt": "KGS",
    "1031520000048321 (3).txt": "RUB",
    "1031520000048321 (4).txt": "KZT",
    "1031520000048321.txt": "KGS",
}
SVOD_NOTE = "Взято напрямую со свода."


class Command(BaseCommand):
    help = "Оставить МБанк KGS, RUB и KZT и провести выписку по июнь 2026."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        root = Path(__file__).resolve().parents[4] / "docs" / "Bank"
        if not root.is_dir():
            raise CommandError(f"Нет папки выписок: {root}")
        statements = _statements(root)
        captured = _capture_svod()
        plan = _plan(statements, captured)
        for line in plan["report"]:
            self.stdout.write(line)
        if not options["apply"]:
            self.stdout.write("Показан план. Для записи запустите с --apply.")
            return
        actor = get_user_model().objects.filter(is_superuser=True, is_active=True).order_by("pk").first()
        if actor is None:
            raise CommandError("Нет активного суперпользователя.")
        with transaction.atomic():
            _wipe_money()
            _apply(plan, actor)
        self.stdout.write(self.style.SUCCESS("Счета МБанк проведены по выписке до июня."))


def _capture_svod():
    rows = []
    payments = MoneyDocument.objects.filter(external_reference__startswith="SVOD-").select_related(
        "document", "party"
    )
    for money in payments:
        allocation = (
            Allocation.objects.filter(document=money.document, reversal_of__isnull=True)
            .select_related("we_owe__order")
            .first()
        )
        if allocation is None or allocation.we_owe.order_id is None:
            raise CommandError(f"У {money.external_reference} нет зачёта на спецификацию.")
        rows.append(
            {
                "row": money.external_reference.removeprefix("SVOD-"),
                "amount": money.amount,
                "when": money.document.effective_date,
                "party": money.party,
                "party_id": money.party_id,
                "order": allocation.we_owe.order,
                "used": False,
            }
        )
    if not rows:
        raise CommandError("Нет оплат свода.")
    return rows


def _plan(statements, captured):
    orders = {
        (order.supplier_id, str(order.specification_number)): order
        for order in PurchaseOrder.objects.select_related("supplier")
    }
    deposits = [row for row in statements if row["kind"] == "deposit"]
    conversions = _pair_conversions(statements)
    pays = [row for row in statements if row["kind"] == "supplier"]
    parties = _parties()
    for pay in pays:
        if pay["currency"] == "KZT":
            pay["party"] = parties["mega"]
            pay["svod"] = None
            continue
        pay["party"] = _grain_party(pay["purpose"], parties)
        if pay["party"] is None:
            raise CommandError(f"Не узнаю поставщика: {pay['when']} {pay['amount']} {pay['purpose']}")
        pay["svod"] = _spec_allocation(pay, parties, orders)
        if pay["svod"] is not None:
            _mark_used(captured, pay["svod"])
        else:
            pay["svod"] = _take_exact(captured, pay["party"], pay["amount"], pay["when"])
        if pay["svod"] is None:
            pay["svod"] = _take_slice(captured, pay["party"], pay["amount"], pay["when"], pay["purpose"])
    later = [row for row in captured if not row["used"]]
    report = [
        f"Пополнения: {len(deposits)} на {sum(row['amount'] for row in deposits)} KGS",
        f"Конвертации: {len(conversions)}",
        f"Оплаты поставщикам до июня: {len(pays)}",
        f"Оплаты после выписки, со свода: {len(later)}",
        f"Январский остаток: {OPENING['KGS']} KGS, {OPENING['RUB']} RUB, тенге 0",
    ]
    for row in later:
        report.append(
            f"  свод {row['when']:%d.%m.%Y} {row['party'].name} спец.{row['order'].specification_number} {row['amount']}"
        )
    return {"deposits": deposits, "conversions": conversions, "pays": pays, "later": later, "report": report}


def _apply(plan, actor):
    accounts = {
        "KGS": _account("KGS", "МБанк KGS"),
        "RUB": _account("RUB", "МБанк RUB"),
        "KZT": _account("KZT", "МБанк KZT"),
    }
    MoneyAccount.objects.exclude(pk__in=[item.pk for item in accounts.values()]).delete()
    accounts["KGS"].overdraft_limit = Decimal("15000000")
    accounts["KGS"].save(update_fields=["overdraft_limit"])
    record_opening(
        effective_date=date(2026, 1, 1),
        money=[{"account": accounts[code], "amount": amount} for code, amount in OPENING.items()],
        note="Начальный остаток МБанк на 01.01.2026 по выписке.",
        actor=actor,
    )
    receive = CashOperation.objects.get(code="receive-customer")
    convert = CashOperation.objects.get(code="convert")
    pay = CashOperation.objects.get(code="pay-supplier")
    depositor = _depositor()
    events = []
    for row in plan["deposits"]:
        events.append((row["when"], 0, "deposit", row))
    for row in plan["conversions"]:
        events.append((row["when"], 1, "convert", row))
    # Allocated 2026 payments go out before the earlier unallocated SWIFTs.
    # Otherwise the зачёт consumes the oldest advance instead of this payment.
    for row in plan["pays"]:
        if row["svod"] is not None:
            events.append((row["when"], 2, "pay", row))
    for _when, _order, kind, row in sorted(events, key=lambda item: (item[0], item[1], item[3]["number"])):
        if kind == "deposit":
            record_money(
                operation=receive,
                account=accounts["KGS"],
                amount=row["amount"],
                effective_date=row["when"],
                party=depositor,
                external_reference=f"MB-IN-{row['number']}",
                note=_deposit_note(row),
                actor=actor,
            )
        elif kind == "convert":
            source = accounts["KGS"]
            dest = accounts[row["dest_currency"]]
            record_money(
                operation=convert,
                account=source,
                counter_account=dest,
                amount=row["kgs"],
                destination_amount=row["dest"],
                effective_date=row["when"],
                external_reference=f"MB-CONV-{row['number']}",
                note=f"Выписка МБанк {row['number']}. Конвертация KGS на {row['dest_currency']} по курсу {row['rate']}.",
                actor=actor,
            )
        else:
            _pay_supplier(row, accounts[row["currency"]], pay, actor)
    for row in sorted(
        (row for row in plan["pays"] if row["svod"] is None),
        key=lambda item: (item["when"], item["number"]),
    ):
        _pay_supplier(row, accounts[row["currency"]], pay, actor)
    for row in sorted(plan["later"], key=lambda item: (item["when"], item["row"])):
        _pay_from_svod(row, accounts["RUB"], pay, actor)


def _pay_supplier(row, account, operation, actor):
    svod = row["svod"]
    kwargs = {"fifo": False}
    if svod is not None:
        kwargs = {"allocations": [{"order": svod["order"], "amount": svod["amount"]}]}
    elif row["currency"] == "RUB":
        kwargs = {"fifo": False}
    note = f"Выписка МБанк {row['number']} от {row['when']:%d.%m.%Y}. {row['purpose']}"
    if svod is not None and svod["amount"] != row["amount"]:
        note += (
            f" На спецификацию {svod['order'].specification_number} зачтено {svod['amount']} "
            "по своду, остаток этой оплаты относится к более ранним спецификациям."
        )
    record_money(
        operation=operation,
        account=account,
        amount=row["amount"],
        effective_date=row["when"],
        party=row["party"],
        external_reference=f"MB-{row['currency']}-{row['number']}",
        note=note,
        actor=actor,
        **kwargs,
    )


def _pay_from_svod(row, account, operation, actor):
    short = row["amount"] - money_balance(account)
    if short > 0:
        record_opening(
            effective_date=row["when"],
            money=[{"account": account, "amount": short}],
            note=f"{SVOD_NOTE} Строка {row['row']} в выписке по июнь не найдена.",
            actor=actor,
        )
    record_money(
        operation=operation,
        account=account,
        amount=row["amount"],
        effective_date=row["when"],
        party=row["party"],
        external_reference=f"SVOD-{row['row']}",
        note=(
            f"{SVOD_NOTE} Оплата по своду, строка {row['row']}, "
            f"спецификация {row['order'].specification_number}."
        ),
        actor=actor,
        allocations=[{"order": row["order"], "amount": row["amount"]}],
    )


def _deposit_note(row):
    payer = row["payer"]
    return f"Пополнение счёта от Эргешев Дастан. По выписке вносит: {payer}. {row['purpose']}"


def _depositor():
    party = Party.objects.filter(name__iexact="Эргешев Дастан").first()
    if party is None:
        party = Party(
            name="Эргешев Дастан",
            is_customer=True,
            note="Вносит наличные на МБанк. Часто через Тагайкулова Мухаммеда.",
        )
        party.save()
    elif not party.is_customer:
        party.is_customer = True
        party.save()
    return party


def _parties():
    def one(name):
        party = Party.objects.filter(name__iexact=name, is_supplier=True).first()
        if party is None:
            raise CommandError(f"Нет поставщика {name}.")
        return party

    mega = Party.objects.filter(name__iexact='ТОО "MEGA MEL PROM"').first()
    if mega is None:
        mega = Party(name='ТОО "MEGA MEL PROM"', is_supplier=True)
        mega.save()
    return {
        "antera": one('ООО "АНТЕРА"'),
        "bp": one('ООО ГП "Бизнес Партнер"'),
        "kulunda": one("АО КУЛУНДИНСКИЙ КХП"),
        "mega": mega,
    }


def _grain_party(purpose, parties):
    lowered = purpose.lower()
    if "1103" in lowered:
        return parties["bp"]
    if re.search(r"\b292\b", lowered):
        return parties["kulunda"]
    if "pqen" in lowered or "пшениц" in lowered:
        return parties["antera"]
    return None


def _mark_used(captured, svod):
    for row in captured:
        if row["used"] or row["order"].pk != svod["order"].pk or row["amount"] != svod["amount"]:
            continue
        row["used"] = True
        return


def _spec_allocation(pay, parties, orders):
    rule = SPEC_ALLOC.get(pay["amount"])
    if rule is None:
        return None
    key, spec, part = rule
    order = orders.get((parties[key].pk, spec))
    if order is None:
        raise CommandError(f"Нет спецификации {spec} для оплаты {pay['amount']}.")
    amount = pay["amount"] if part is None else part
    return {"order": order, "amount": amount, "party": parties[key]}


def _take_exact(captured, party, amount, when):
    found = [
        row
        for row in captured
        if not row["used"] and row["party_id"] == party.pk and row["amount"] == amount and abs((row["when"] - when).days) <= 10
    ]
    if not found:
        return None
    found.sort(key=lambda row: abs((row["when"] - when).days))
    found[0]["used"] = True
    return found[0]


def _take_slice(captured, party, amount, when, purpose):
    found = []
    for row in captured:
        if row["used"] or row["party_id"] != party.pk or row["amount"] >= amount:
            continue
        if abs((row["when"] - when).days) > 5:
            continue
        if _mentions_spec(purpose, row["order"].specification_number):
            found.append(row)
    if len(found) != 1:
        return None
    found[0]["used"] = True
    return found[0]


def _mentions_spec(purpose, number):
    compact = re.sub(r"[^a-z0-9]", "", purpose.lower())
    return re.search(rf"(spec|spetsn|spetc|n){re.escape(str(number))}(?!\d)", compact) is not None


def _pair_conversions(statements):
    incoming = [row for row in statements if row["kind"] == "conversion" and row["direction"] == "in"]
    used = set()
    pairs = []
    for source in statements:
        if source["kind"] != "conversion" or source["currency"] != "KGS" or source["direction"] != "out":
            continue
        dest_currency = "KZT" if "kzt" in source["purpose"].lower() else "RUB"
        expected = (source["amount"] / source["rate"]).quantize(Decimal("0.01"))
        found = [
            row
            for row in incoming
            if row["number"] not in used
            and row["currency"] == dest_currency
            and row["when"] == source["when"]
            and row["rate"] == source["rate"]
            and abs(row["amount"] - expected) <= Decimal("0.05")
        ]
        if len(found) != 1:
            raise CommandError(
                f"Нет пары конвертации {source['when']} {source['amount']} KGS курс {source['rate']}."
            )
        used.add(found[0]["number"])
        pairs.append(
            {
                "when": source["when"],
                "number": source["number"],
                "kgs": source["amount"],
                "dest": found[0]["amount"],
                "dest_currency": dest_currency,
                "rate": source["rate"],
            }
        )
    return pairs


def _account(currency, name):
    account = MoneyAccount.objects.filter(name=name, currency=currency, kind=MoneyAccount.Kind.BANK).first()
    if account is None:
        account = MoneyAccount.objects.create(name=name, kind=MoneyAccount.Kind.BANK, currency=currency)
    return account


def _wipe_money():
    kinds = [Document.Kind.MONEY, Document.Kind.OPENING, Document.Kind.SETTLEMENT]
    documents = list(Document.objects.filter(Q(kind__in=kinds) | Q(kind=Document.Kind.REVERSAL, reverses__kind__in=kinds)))
    ids = [document.pk for document in documents]
    allocations = Allocation.objects.filter(
        Q(document_id__in=ids) | Q(we_owe__document_id__in=ids) | Q(they_owe__document_id__in=ids)
    )
    Allocation.objects.filter(reversal_of__in=allocations).delete()
    allocations.delete()
    OpenItem.objects.filter(document_id__in=ids).delete()
    MoneyMove.objects.filter(document_id__in=ids).delete()
    MoneyDocument.objects.filter(document_id__in=ids).delete()
    OpeningMoneyLine.objects.filter(opening__document_id__in=ids).delete()
    OpeningPartyLine.objects.filter(opening__document_id__in=ids).delete()
    OpeningStockLine.objects.filter(opening__document_id__in=ids).delete()
    OpeningBalance.objects.filter(document_id__in=ids).delete()
    Document.objects.filter(pk__in=ids, kind=Document.Kind.REVERSAL).delete()
    Document.objects.filter(pk__in=ids).delete()


def _statements(root):
    rows = []
    for path in sorted(root.glob("1031520000048321*")):
        text = path.read_bytes().decode("cp1251")
        currency = _currency(path.name)
        for part in text.split("СекцияДокумент=")[1:]:
            body = {}
            for line in part.splitlines()[1:]:
                if line.startswith("КонецДокумента"):
                    break
                if "=" in line:
                    key, value = line.split("=", 1)
                    body[key] = value
            amount = Decimal(body.get("Сумма") or "0")
            if amount == 0:
                continue
            when = datetime.strptime(body["Дата"], "%d.%m.%Y").date()
            if when > JUNE:
                continue
            purpose = body.get("НазначениеПлатежа", "")
            lowered = purpose.lower()
            payer = body.get("ПлательщикСчет")
            direction = "out" if payer == OUR else "in" if body.get("ПолучательСчет") == OUR else ""
            if not direction:
                continue
            rate = None
            match = re.search(r"курсу ([0-9]+(?:\.[0-9]+)?)", purpose)
            if match:
                rate = Decimal(match.group(1))
            if "конверт" in lowered and rate is not None:
                kind = "conversion"
            elif direction == "in" and "пополнение счета" in lowered:
                kind = "deposit"
            elif direction == "out" and currency == "RUB" and ("pqen" in lowered or "пшениц" in lowered):
                kind = "supplier"
            elif direction == "out" and currency == "KZT" and "oplata" in lowered and "комисс" not in lowered:
                kind = "supplier"
            else:
                continue
            rows.append(
                {
                    "currency": currency,
                    "direction": direction,
                    "when": when,
                    "amount": amount,
                    "number": body.get("Номер", ""),
                    "purpose": purpose,
                    "payer": body.get("Плательщик", ""),
                    "rate": rate,
                    "kind": kind,
                }
            )
    return rows


def _currency(name):
    lowered = name.lower()
    if "руб" in lowered:
        return "RUB"
    if "сом" in lowered:
        return "KGS"
    if "тенге" in lowered:
        return "KZT"
    return FILE_CURRENCY.get(name, "?")
