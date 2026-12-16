"""A year of 1C into a clean company base: the plan, the posting and the check against 1C.

The plan is built from the files only (no database), so it can be looked at before anything is
posted. Posting goes month by month:

    1st of the month   goods that came in without our documents (purchases, returns), from
                       «Движение запасов»: what came in minus what was produced
    every production   the day's output; the wheat milled that month is spread over the days
    every day          sales with their goods, then the money: customers, other money in, money out
    end of the month   goods that left other than by sale (Движение запасов minus Продажи)

A sale's goods leave the warehouse on the sale's day when they are there, otherwise at the end of
the month: 1C knows the goods per month, not per invoice.
"""

import calendar
import csv
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

from apps.onec import readers
from apps.onec.allocation import allocate, priced
from apps.onec.rules import (
    OPERATION_ROLE,
    OPERATIONS,
    Decision,
    classify,
    load_names,
    load_rules,
    our_name,
)

ZERO = Decimal("0")
PAID_AT_SALE = ("Оплата от покупателей(НАЛ)", "Оплата от покупателя(QR)")
CASH = "cash"
BANK = "bank"
OTHER_OUT_PARTY = "Прочий расход товара (по 1С)"
FLOUR_PREFIXES = ("1/", "2/", "Высший/")


def month_end(year, month, until):
    last = date(year, month, calendar.monthrange(year, month)[1])
    return min(last, until)


def product_unit(name):
    """«1/C Меркурий 50 кг» → sacks of 50 kg; «Отруби кг» → kilograms."""
    match = re.search(r"(\d+(?:[.,]\d+)?)\s*кг\s*$", name)
    if match:
        return "BAG", Decimal(match.group(1).replace(",", "."))
    return "KG", None


def product_category(name):
    if name.startswith(FLOUR_PREFIXES):
        return "FLOUR"
    if "шениц" in name.lower() or "щениц" in name.lower():
        return "WHEAT"
    return "BYPRODUCT"


@dataclass
class Money:
    """One money document to post."""

    date: date
    operation: str
    amount: Decimal
    account: str  # CASH or BANK
    decision: Decision
    party: str = ""
    article: str = ""
    method: str = ""
    sale_link: bool = False
    note: str = ""

    @property
    def order(self):
        if self.operation == "receive-customer":
            return 0
        if self.operation in ("group-in", "income", "loan-return", "withdraw-from-bank"):
            return 1
        return 2


@dataclass
class Plan:
    folder: Path
    until: date
    year: int
    names: dict
    cash_opening: Decimal
    cash_closing: Decimal | None
    debtors: dict
    decisions: list
    money: list
    invoices: list
    sale_lines: dict  # invoice line → [(product, quantity, price, amount)]
    outputs: list  # readers.Output in scope
    wheat_use: dict  # output line → kilograms of wheat
    stock_year: list
    stock_months: dict
    scope: dict  # product → warehouse
    other_in: dict  # month → {product: quantity}
    other_out: dict  # month → {product: quantity}
    problems: list = field(default_factory=list)
    skipped_goods: list = field(default_factory=list)

    def party_roles(self):
        roles = defaultdict(set)
        for name, (our, flags) in self.names.items():
            roles[our] |= flags
        for invoice in self.invoices:
            roles[our_name(self.names, invoice.customer)].add("is_customer")
        for name in self.debtors:
            roles[our_name(self.names, name)].add("is_customer")
        for item in self.money:
            if item.party:
                flag = OPERATION_ROLE.get(item.operation)
                if flag:
                    roles[item.party].add(flag)
                elif not roles[item.party]:
                    roles[item.party].add("is_employee")
        if any(self.other_out.values()):
            roles[OTHER_OUT_PARTY].add("is_customer")
        return roles


def read(folder, until):
    folder = Path(folder)
    find = readers.find
    names = load_names(find(folder, "контрагенты"))
    rules = load_rules(find(folder, "правила"))
    rows = [
        *readers.cash_receipts(find(folder, "Поступление", "касс")),
        *readers.cash_payments(find(folder, "Расходы", "касс")),
        *readers.bank_receipts(find(folder, "QR")),
    ]
    rows = [row for row in rows if row.date <= until]
    decisions = classify(rows, rules, names)
    balances = readers.cash_balances(find(folder, "Денежный", suffix=".xlsx"))
    invoices = [row for row in readers.invoices(find(folder, "Расходные накладные")) if row.date <= until]
    outputs = [row for row in readers.production(find(folder, "Производство")) if row.date <= until]
    sales = readers.sales_by_month(find(folder, "Продажи", suffix=".xlsx"))
    stock_months, stock_year = readers.stock_movement(find(folder, "Движение", suffix=".xlsx"))
    debtors = readers.debtors(find(folder, "Дебитор", suffix=".xlsx"))
    year = min(row.date for row in rows).year
    plan = Plan(
        folder=folder,
        until=until,
        year=year,
        names=names,
        cash_opening=balances[0][1] if balances else ZERO,
        cash_closing=balances[-1][1] if len(balances) > 1 else None,
        debtors=debtors,
        decisions=decisions,
        money=[],
        invoices=invoices,
        sale_lines={},
        outputs=[],
        wheat_use={},
        stock_year=stock_year,
        stock_months=stock_months,
        scope={},
        other_in={},
        other_out={},
    )
    _money(plan)
    _goods(plan, sales, outputs)
    return plan


# ---------- money ----------


def _money(plan):
    receipts = []
    for decision in plan.decisions:
        row = decision.row
        if decision.operation in ("skip", "qr-via-cash"):
            continue
        account = BANK if row.source == "банк" else CASH
        item = Money(
            date=row.date,
            operation=decision.operation,
            amount=row.amount,
            account=account,
            decision=decision,
            party=decision.party,
            article=decision.article,
            method="QR" if account == BANK else "",
            sale_link=decision.operation == "receive-customer" and row.article in PAID_AT_SALE,
            note=_note(row),
        )
        plan.money.append(item)
        if account == CASH and item.order < 2:
            receipts.append(item)
    for decision in plan.decisions:
        if decision.operation == "qr-via-cash":
            _qr_via_cash(plan, decision, receipts)


def _note(row):
    parts = [f"1С: {row.operation}"]
    if row.article:
        parts.append(row.article)
    text = " / ".join(parts)
    if row.comment:
        text += f". {row.comment}"
    return text[:250]


def _qr_via_cash(plan, decision, receipts):
    """A QR payment that 1C took into the cash desk and then «deposited». In the program it goes
    straight to the bank account: the cash receipt shrinks (or moves) and the deposit disappears."""
    row = decision.row
    same_day = [item for item in receipts if item.date == row.date and item.account == CASH and item.amount > 0]
    exact = next((item for item in same_day if item.amount == row.amount), None)
    if exact is not None:
        exact.account = BANK
        exact.method = "QR"
        exact.note = f"{exact.note} [QR: в 1С прошёл через кассу и взнос {row.key}]"[:250]
        decision.note = f"Приход {exact.decision.row.key} перенесён на счёт как QR"
        return
    left = row.amount
    retail = [item for item in same_day if item.operation == "receive-customer" and item.party == _retail(plan)]
    if sum((item.amount for item in retail), ZERO) < left:
        decision.operation = "deposit-to-bank"
        decision.check = True
        decision.note = "QR через кассу, но приход за день меньше суммы: оставлен взносом"
        plan.money.append(
            Money(row.date, "deposit-to-bank", row.amount, CASH, decision, note=_note(row))
        )
        return
    for item in sorted(retail, key=lambda item: item.amount, reverse=True):
        if left <= 0:
            break
        take = min(item.amount, left)
        item.amount -= take
        left -= take
        moved = Money(
            date=row.date,
            operation="receive-customer",
            amount=take,
            account=BANK,
            decision=item.decision,
            party=item.party,
            method="QR",
            sale_link=item.sale_link,
            note=f"{item.note} [QR из прихода в кассу; взнос {row.key} в 1С]"[:250],
        )
        plan.money.append(moved)
    plan.money[:] = [item for item in plan.money if item.amount > 0]
    decision.note = "QR розницы: часть прихода в кассу перенесена на счёт"


def _retail(plan):
    return our_name(plan.names, "Клиент")


# ---------- goods ----------


def _goods(plan, sales, outputs):
    year_rows = {row.product: row for row in plan.stock_year}
    sold_products = {product for month in sales.values() for (_c, product) in month}
    produced = {name for output in outputs for name, _q, _u in output.items}
    for row in plan.stock_year:
        wanted = row.product in sold_products or row.product in produced or product_category(row.product) == "WHEAT"
        if wanted and row.product not in plan.scope:
            plan.scope[row.product] = row.warehouse
        elif not wanted:
            plan.skipped_goods.append(row)
    for product in sold_products | produced:
        if product not in plan.scope:
            plan.problems.append(f"«{product}» нет в «Движении запасов»: товар не загружается.")
    finished = {output.warehouse for output in outputs}
    for output in outputs:
        items = [item for item in output.items if item[0] in plan.scope and product_category(item[0]) != "WHEAT"]
        if len(items) != len(output.items):
            # A «Сборка» of wheat into the raw store is a stock correction: it is counted with the
            # goods that came in from «Движение запасов».
            continue
        plan.outputs.append(output)
    produced_month = defaultdict(lambda: defaultdict(lambda: ZERO))
    for output in plan.outputs:
        for name, quantity, _unit in output.items:
            produced_month[output.date.month][name] += quantity
    sold_month = defaultdict(lambda: defaultdict(lambda: ZERO))
    for month, rows in sales.items():
        for (_customer, product), (quantity, _revenue) in rows.items():
            sold_month[month][product] += quantity
    wheat = [name for name in plan.scope if product_category(name) == "WHEAT"]
    last_month = plan.until.month
    for month in range(1, last_month + 1):
        rows = {row.product: row for row in plan.stock_months.get(month, [])}
        plan.other_in[month] = {}
        plan.other_out[month] = {}
        milled = ZERO
        for product in plan.scope:
            row = rows.get(product)
            incoming = row.incoming if row else ZERO
            outgoing = row.outgoing if row else ZERO
            extra_in = incoming - produced_month[month][product]
            extra_out = outgoing - sold_month[month][product]
            if extra_in < 0:
                plan.problems.append(
                    f"{readers.MONTHS[month - 1]}: «{product}» выпущено {produced_month[month][product]}, "
                    f"а приход по складу {incoming}."
                )
                extra_in = ZERO
            if product in wheat and extra_out > 0 and any(o.date.month == month for o in plan.outputs):
                milled += extra_out
                extra_out = ZERO
            if extra_out < 0:
                plan.problems.append(
                    f"{readers.MONTHS[month - 1]}: «{product}» продано {sold_month[month][product]}, "
                    f"а расход по складу {outgoing}."
                )
                extra_out = ZERO
            if extra_in:
                plan.other_in[month][product] = extra_in
            if extra_out:
                plan.other_out[month][product] = extra_out
        if milled and wheat:
            _spread_wheat(plan, month, milled)
    for invoice_month in sorted({invoice.date.month for invoice in plan.invoices}):
        _sales_month(plan, invoice_month, sales.get(invoice_month, {}))
    del year_rows, finished


def _output_kg(output):
    total = ZERO
    for name, quantity, _unit in output.items:
        unit, package = product_unit(name)
        total += quantity * package if unit == "BAG" else quantity
    return total


def _spread_wheat(plan, month, milled):
    days = [output for output in plan.outputs if output.date.month == month]
    weights = [_output_kg(output) for output in days]
    total = sum(weights, ZERO)
    left = milled
    for index, (output, weight) in enumerate(zip(days, weights, strict=True)):
        if index == len(days) - 1:
            share = left
        else:
            share = (milled * weight / total).quantize(Decimal("1")) if total else ZERO
        share = min(share, left)
        if share > 0:
            plan.wheat_use[output.line] = share
            left -= share


def _sales_month(plan, month, rows):
    by_customer = defaultdict(list)
    for invoice in plan.invoices:
        if invoice.date.month == month:
            by_customer[invoice.customer].append(invoice)
    goods = defaultdict(list)
    for (customer, product), (quantity, revenue) in rows.items():
        if quantity > 0 and revenue > 0:
            goods[customer].append((product, quantity, revenue))
        elif quantity > 0:
            plan.other_out[month][product] = plan.other_out[month].get(product, ZERO) + quantity
            plan.problems.append(f"{readers.MONTHS[month - 1]}: {customer} — «{product}» {quantity} без выручки.")
    for customer, invoices in by_customer.items():
        invoices.sort(key=lambda invoice: (invoice.date, invoice.line))
        products = sorted(goods.get(customer, []), key=lambda row: row[2], reverse=True)
        spread = allocate([(invoice.line, invoice.amount) for invoice in invoices], products)
        for invoice in invoices:
            lines = []
            for product, quantity, amount in spread[invoice.line]:
                for qty, price, line_amount in priced(Decimal(quantity), amount):
                    lines.append((product, qty, price, line_amount))
            plan.sale_lines[invoice.line] = lines


# ---------- review ----------


def write_review(plan, path):
    """The cash and bank lines with what each became, for the person who checks."""
    moved = defaultdict(list)
    for item in plan.money:
        moved[item.decision.row.key].append(item)
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(
            [
                "Где",
                "Строка",
                "Дата",
                "Сумма",
                "Операция 1С",
                "Статья 1С",
                "От кого 1С",
                "Комментарий",
                "Операция у нас",
                "Статья",
                "Контрагент",
                "Счёт",
                "Правило",
                "Проверить",
                "Пояснение",
            ]
        )
        for decision in plan.decisions:
            row = decision.row
            items = moved.get(row.key) or [None]
            for item in items:
                writer.writerow(
                    [
                        row.source,
                        row.line,
                        f"{row.date:%d.%m.%Y}",
                        f"{(item.amount if item else row.amount):.2f}".replace(".", ","),
                        row.operation,
                        row.article,
                        row.party,
                        row.comment,
                        OPERATIONS.get(item.operation if item else decision.operation, decision.operation),
                        decision.article,
                        decision.party,
                        ("" if item is None else ("банк" if item.account == BANK else "касса")),
                        decision.rule or "",
                        "да" if decision.check else "",
                        decision.note,
                    ]
                )


def summary(plan):
    count = defaultdict(int)
    total = defaultdict(lambda: ZERO)
    for item in plan.money:
        key = (item.operation, item.account)
        count[key] += 1
        total[key] += item.amount
    lines = ["Деньги:"]
    for key in sorted(count):
        lines.append(f"  {OPERATIONS[key[0]]:40} {'банк' if key[1] == BANK else 'касса':5} {count[key]:5}  {total[key]:>16,.2f}")
    skipped = [d for d in plan.decisions if d.operation == "skip"]
    lines.append(f"  не загружаются: {len(skipped)} строк на {sum((d.row.amount for d in skipped), ZERO):,.2f}")
    lines.append(f"  отмечено «проверить»: {sum(1 for d in plan.decisions if d.check)}")
    lines.append(f"Продажи: {len(plan.invoices)} накладных на {sum((i.amount for i in plan.invoices), ZERO):,.2f}")
    lines.append(f"Выпуск: {len(plan.outputs)} дней")
    lines.append(f"Товары: {len(plan.scope)}; не загружаются: {', '.join(row.product for row in plan.skipped_goods) or 'нет'}")
    if plan.problems:
        lines.append("Замечания:")
        lines.extend(f"  - {text}" for text in plan.problems)
    return "\n".join(lines).replace(",", " ")
