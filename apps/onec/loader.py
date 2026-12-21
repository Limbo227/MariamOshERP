"""A year of 1C into a clean company base: the plan, the posting and the check against 1C.

The plan is built from the files only (no database), so it can be looked at before anything is
posted. Posting goes month by month:

    1st of the month   goods that came in without a receipt (returns, corrections), from
                       «Движение запасов»: what came in minus what was produced and the receipts
    goods coming in    every «Приходная накладная» of 1C on its day, as приходы-1с.csv says for its
                       supplier: a purchase and its receipt (a debt to the supplier) with the 1C prices
                       or the prices of «Отчёт по мешкам», goods only, or nothing; goods named in
                       свод-1с.csv come from the wagons of the summary of contracts instead, on the
                       day they arrived and at the summary's price
    every production   the day's output; the wheat milled that month is spread over the days
    every day          sales with their goods, then the money: customers, other money in, money out
    end of the month   goods that left other than by sale (Движение запасов minus Продажи)

Every sale is a 1C «Расходная накладная» with its own goods, quantities and sums from «Продажи»;
the invoice list and the report must agree on number, date, customer and sum, or nothing is loaded.
The price of a line is its sum divided by its quantity. Where that does not divide (apps/onec/allocation),
the line is split, the sale's comment says so, and the summary lists it.

A sale's goods leave the warehouse on the sale's day when they are there, otherwise at the end of
the month.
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
from apps.onec.allocation import CENT, AllocationError, priced
from apps.onec.rules import (
    ARTICLE_OPERATIONS,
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
SALES_WITH_PRICES = "ценами"  # «Продажи … сЦенами»: the same report with a price column and no month sheets
RECEIPT_RULES_FILE = "приходы-1с"  # how the receipts of each 1C supplier are loaded
SUMMARY_TABLES_FILE = "свод-1с"  # which tables of the summary of contracts bring which goods
SUMMARY_FIXES_FILE = "поправки-свода"  # wagon lines of the summary loaded with other kilograms
MANUAL_FILE = "приходы-вручную"  # goods that came in and are in no report, written by hand

AS_1C = "как в 1С"
BY_SUMMARY = "по своду"
NO_PRICE = "без цены"
SKIP = "не грузить"
BY_BAGS = "по отчёту по мешкам"
RECEIPT_MODES = (AS_1C, BY_SUMMARY, NO_PRICE, SKIP, BY_BAGS)


def month_end(year, month, until):
    last = date(year, month, calendar.monthrange(year, month)[1])
    return min(last, until)


def product_category(name):
    """The type of a 1C product by its name: sacks and threads are packaging, «1/C …» flour, wheat,
    bran and the rest sold by the kilogram a by-product, anything else (oil, soap) other goods."""
    lowered = name.lower()
    if "мешок" in lowered or "нитк" in lowered:
        return "PACKAGING"
    if name.startswith(FLOUR_PREFIXES):
        return "FLOUR"
    if "шениц" in lowered or "щениц" in lowered:
        return "WHEAT"
    if "отруб" in lowered or lowered.endswith("кг"):
        return "BYPRODUCT"
    return "OTHER"


def product_unit(name):
    """«1/C Меркурий 50 кг» → sacks of 50 kg; «Отруби кг» → kilograms; empty sacks, oil, soap → pieces."""
    if product_category(name) in ("PACKAGING", "OTHER"):
        return "PCS", None
    match = re.search(r"(\d+(?:[.,]\d+)?)\s*кг\s*$", name)
    if match:
        return "BAG", Decimal(match.group(1).replace(",", "."))
    return "KG", None


def figure(value):
    """1090 → «1 090», 13.60 → «13,6»: a number for a comment."""
    text = f"{Decimal(value).normalize():,f}"
    return text.replace(",", " ").replace(".", ",")


def _sum_text(value):
    """78069137.4 → «78 069 137,40», 13019244 → «13 019 244»: a sum of money for the summary."""
    text = f"{Decimal(value).quantize(CENT):,.2f}".replace(",", " ").replace(".", ",")
    return text[:-3] if text.endswith(",00") else text


@dataclass
class Purchase:
    """Goods that came in: a purchase with its receipt (a debt to the supplier) or, without a price, goods only."""

    date: date
    supplier: str  # our name
    currency: str
    lines: list  # [(product, quantity, price or None)]
    note: str
    source: str  # where it comes from, for the summary: «1С», «свод»
    priced: bool = True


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
    counterparty: str = ""  # «Кому / от кого» of an expense or other income: written, no debt
    method: str = ""
    sale_link: bool = False
    sale_line: int | None = None  # the invoice (line of «Расходные накладные») this money was taken with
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
    debtors: dict  # customers for the year: {1C name: (opening, increase, decrease, closing)}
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
    others: dict = field(default_factory=dict)  # other settlements for the year: {1C name: readers.Debt}
    debt_months: dict = field(default_factory=dict)  # (readers.CUSTOMERS or OTHERS, month) → {1C name: Debt}
    flow: list = field(default_factory=list)  # [readers.FlowSheet] of «Денежный поток»
    uneven: dict = field(default_factory=dict)  # invoice line → [(product, quantity, amount)] whose price does not divide
    averaged: dict = field(default_factory=dict)  # invoice line → [(product, quantity, amount, price)]: price is an average
    paid_at_sale: dict = field(default_factory=dict)  # invoice line → money taken with it
    paid_later: dict = field(default_factory=dict)  # invoice line → Money that probably paid it later («проверить»)
    copied: dict = field(default_factory=dict)  # invoice number → its lines copied from 1C by hand
    copied_file: str = ""
    repeated: list = field(default_factory=list)  # invoices pasted twice the same into that file
    receipts: list = field(default_factory=list)  # readers.Receipt of «Приходные накладные»
    purchases: list = field(default_factory=list)  # Purchase: what is posted as goods coming in
    received_1c: dict = field(default_factory=dict)  # (month, product) → quantity of the 1C receipts, all of them
    from_summary: set = field(default_factory=set)  # products whose goods in come from the summary of contracts only
    shift: dict = field(default_factory=dict)  # product → {month: goods in posted minus goods in of 1C}
    receipt_notes: list = field(default_factory=list)  # what the summary of the load says about goods coming in

    def party_roles(self):
        roles = defaultdict(set)
        for name, (our, flags) in self.names.items():
            roles[our] |= flags
        for invoice in self.invoices:
            roles[our_name(self.names, invoice.customer)].add("is_customer")
        for name in [*self.debtors, *self.others]:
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
        for purchase in self.purchases:
            if purchase.priced:
                roles[purchase.supplier].add("is_supplier")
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
    flow = readers.cash_flow(find(folder, "Денежный", suffix=".xlsx"))
    year_cash = readers.flow_sheet(flow, bank=False)
    if year_cash is None or not year_cash.accounts:
        raise readers.ReportError("В «Денежном потоке» нет листа наличных за год.")
    balances = [point for point in (year_cash.accounts[0].opening, year_cash.accounts[0].closing) if point]
    invoices = [row for row in readers.invoices(find(folder, "Расходные накладные")) if row.date <= until]
    outputs = [row for row in readers.production(find(folder, "Производство")) if row.date <= until]
    all_sales = readers.sales_by_invoice(find(folder, "Продажи", suffix=".xlsx", without=(COPIED_FILE, SALES_WITH_PRICES)))
    sales = _match_sales(invoices, all_sales, until)
    copied_path = find(folder, COPIED_FILE, suffix=".xlsx", optional=True)
    copied, repeated = _copied(copied_path, all_sales) if copied_path else ({}, [])
    stock_months, stock_year = readers.stock_movement(find(folder, "Движение", suffix=".xlsx"))
    debts = readers.debt_sheets(find(folder, "Дебитор", suffix=".xlsx"))
    debtors = {
        name: (row.opening, row.increase, row.decrease, row.closing)
        for name, row in debts[(readers.CUSTOMERS, None)].items()
    }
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
        others=debts.get((readers.OTHERS, None), {}),
        debt_months={key: rows for key, rows in debts.items() if key[1] is not None},
        flow=flow,
        copied=copied,
        copied_file=copied_path.name if copied_path else "",
        repeated=repeated,
    )
    _money(plan)
    _link_payments(plan)
    _mark_paid_later(plan)
    _purchases(plan)
    _goods(plan, sales, outputs)
    return plan


def paid_in_1c(invoice):
    """What 1C counts paid on the invoice: its «% оплаты» of the sum; no percent is nothing paid."""
    return invoice.amount * (invoice.paid_percent or ZERO) / 100


def _slack(invoice):
    """1C shows the percent to two decimals: the paid sum is known to half of 0.01% of the invoice."""
    return max(invoice.amount * Decimal("0.00005"), CENT)


def _link_payments(plan):
    """Money 1C took «при продаже» goes with a sale only as far as the 1C invoice counts it paid.

    The candidates are the same customer's invoices of that day with a «% оплаты». A payment goes to
    the one it brings up to its paid sum, else to the first that still has room for it. A payment no
    invoice has room for is kept apart from the sales, as in 1C: it pays the customer's debt.
    """
    by_day = defaultdict(list)
    for invoice in sorted(plan.invoices, key=lambda invoice: invoice.number):
        if invoice.paid_percent:
            by_day[(our_name(plan.names, invoice.customer), invoice.date)].append(invoice)
    for item in plan.money:
        if not item.sale_link:
            continue
        invoices = by_day.get((item.party, item.date), [])
        room = {i.line: paid_in_1c(i) - plan.paid_at_sale.get(i.line, ZERO) for i in invoices}
        chosen = next((i for i in invoices if abs(room[i.line] - item.amount) <= _slack(i)), None) or next(
            (i for i in invoices if item.amount <= room[i.line] + _slack(i)), None
        )
        if chosen is None:
            continue
        item.sale_line = chosen.line
        plan.paid_at_sale[chosen.line] = plan.paid_at_sale.get(chosen.line, ZERO) + item.amount


def paid_unlike_1c(plan):
    """[(invoice, paid with the sale)]: invoices whose money taken with the sale is not what 1C counts paid."""
    return [
        (invoice, plan.paid_at_sale.get(invoice.line, ZERO))
        for invoice in sorted(plan.invoices, key=lambda invoice: (invoice.date, invoice.number))
        if abs(paid_in_1c(invoice) - plan.paid_at_sale.get(invoice.line, ZERO)) > _slack(invoice)
    ]


def _mark_paid_later(plan):
    """An invoice 1C counts paid, without that money on the day of the sale, stays a debt of the customer.

    The first later payment of the same customer for exactly what is missing is probably its payment:
    it keeps paying the debt as any payment does, and its comment names the invoice, «проверить».
    """
    taken = set()
    payments = sorted(
        (item for item in plan.money if item.operation == "receive-customer" and item.sale_line is None),
        key=lambda item: item.date,
    )
    for invoice, got in paid_unlike_1c(plan):
        missing = paid_in_1c(invoice) - got
        party = our_name(plan.names, invoice.customer)
        later = next(
            (
                item
                for item in payments
                if id(item) not in taken
                and item.party == party
                and item.date > invoice.date
                and abs(item.amount - missing) <= _slack(invoice)
            ),
            None,
        )
        if later is None:
            continue
        taken.add(id(later))
        plan.paid_later[invoice.line] = later
        money_at_sale = "денег не было" if not got else f"денег было только {got:.2f}"
        later.note += (
            f". Проверить: видимо, оплата накладной {invoice.number_text or invoice.number} от {invoice.date:%d.%m.%Y} — "
            f"в 1С она оплачена {(invoice.paid_percent or ZERO).normalize():f}%, а в день продажи {money_at_sale}; "
            "у нас этот платёж гасит долг покупателя"
        )


def sale_note(invoice, uneven=(), averaged=(), paid=ZERO, later=None):
    """The sale's comment: the 1C invoice, what 1C says was paid, and a line whose price is not 1C's own.

    `paid` is the money taken with the sale; when 1C counts more paid, the comment says the rest is a
    debt here, and names the later payment that probably paid it (`later`, a Money), «проверить».
    """
    text = f"1С: расходная накладная {invoice.number_text or invoice.number}"
    if invoice.paid_percent is not None:
        text += f", оплачено {invoice.paid_percent}%"
    if abs(paid_in_1c(invoice) - paid) > _slack(invoice):
        money_at_sale = "денег не было" if not paid else f"денег было только {paid:.2f}"
        text += f". Проверить: в 1С накладная оплачена, а в день продажи {money_at_sale} — у нас записана в долг"
        if later is not None:
            text += f"; видимо, её оплата — {later.date:%d.%m.%Y} на {later.amount:.2f}, у нас как погашение долга"
    for product, quantity, amount, price in averaged:
        text += (
            f". «{product}»: в 1С {quantity.normalize():f} на {amount:.2f}, цена {price.normalize():f} — средняя "
            "(в накладной 1С, видимо, несколько цен), количество и сумма как в 1С"
        )
    for product, quantity, amount in uneven:
        text += (
            f". «{product}»: в 1С {quantity.normalize():f} на {amount:.2f}, цена не делится ровно — "
            "последняя единица несёт остаток, количество и сумма как в 1С"
        )
    return text


# The file of invoices copied line by line from 1C: «Не распределенные Клиенты Продажи».
COPIED_FILE = "распредел"


def _copied(path, sales):
    """The invoices copied by hand from 1C, checked against «Продажи»: every product of an invoice
    must come to the same quantity and the same sum. Any difference stops the load."""
    lines, repeated = readers.copied_invoices(path)
    problems = []
    for number, rows in sorted(lines.items()):
        sale = sales.get(number)
        if sale is None:
            problems.append(f"накладной {number} нет в «Продажах»")
            continue
        want, got = defaultdict(lambda: [ZERO, ZERO]), defaultdict(lambda: [ZERO, ZERO])
        for product, quantity, revenue in sale.lines:
            want[product][0] += quantity
            want[product][1] += revenue
        for product, quantity, _price, amount in rows:
            got[product][0] += quantity
            got[product][1] += amount
        for product in sorted(set(want) | set(got)):
            if want[product] != got[product]:
                problems.append(
                    f"накладная {number} от {sale.date:%d.%m.%Y}, «{product}»: в «Продажах» {want[product][0]:f} "
                    f"на {want[product][1]:.2f}, в «{path.name}» {got[product][0]:f} на {got[product][1]:.2f}"
                )
    if problems:
        raise readers.ReportError(f"«{path.name}» не сходится с «Продажами»: " + "; ".join(problems))
    return lines, repeated


def _match_sales(invoices, sales, until):
    """{invoice line: SaleInvoice}: each invoice of the list with its goods from «Продажи».

    The two files must agree on every invoice up to `until`: number, date, customer and sum.
    """
    problems = []
    result = {}
    listed = set()
    for invoice in invoices:
        listed.add(invoice.number)
        sale = sales.get(invoice.number)
        name = invoice.number_text or str(invoice.number)
        if sale is None:
            problems.append(f"{name} от {invoice.date:%d.%m.%Y} нет в «Продажах»")
            continue
        if (sale.date, sale.customer, sale.amount) != (invoice.date, invoice.customer, invoice.amount):
            problems.append(
                f"{name}: в «Расходных накладных» {invoice.date:%d.%m.%Y}, {invoice.customer}, {invoice.amount}; "
                f"в «Продажах» {sale.date:%d.%m.%Y}, {sale.customer}, {sale.amount}"
            )
            continue
        result[invoice.line] = sale
    for number, sale in sorted(sales.items()):
        if number not in listed and sale.date <= until:
            problems.append(f"накладная {number} от {sale.date:%d.%m.%Y} ({sale.customer}) есть в «Продажах», но нет в «Расходных накладных»")
    if problems:
        shown = "; ".join(problems[:10]) + (f" и ещё {len(problems) - 10}" if len(problems) > 10 else "")
        raise readers.ReportError(f"Продажи и расходные накладные не сходятся: {shown}.")
    return result


# ---------- money ----------


def _money(plan):
    receipts = []
    for decision in plan.decisions:
        row = decision.row
        if decision.operation in ("skip", "qr-via-cash"):
            continue
        account = BANK if row.source == "банк" else CASH
        by_article = decision.operation in ARTICLE_OPERATIONS
        item = Money(
            date=row.date,
            operation=decision.operation,
            amount=row.amount,
            account=account,
            decision=decision,
            party="" if by_article else decision.party,
            article=decision.article,
            counterparty=(decision.party or row.party) if by_article else "",
            method="QR" if account == BANK else "",
            sale_link=decision.operation == "receive-customer" and row.article in PAID_AT_SALE,
            note=_note(row, decision),
        )
        plan.money.append(item)
        if account == CASH and item.order < 2:
            receipts.append(item)
    for decision in plan.decisions:
        if decision.operation == "qr-via-cash":
            _qr_via_cash(plan, decision, receipts)


def _note(row, decision=None):
    parts = [f"1С: {row.operation}"]
    if row.article:
        parts.append(row.article)
    text = " / ".join(parts)
    if row.comment:
        text += f". {row.comment}"
    if decision is not None and decision.document_note:
        text += f". {decision.document_note}"
    return text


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
            Money(row.date, "deposit-to-bank", row.amount, CASH, decision, note=_note(row, decision))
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


# ---------- goods coming in ----------

CURRENCY_SIGN = {"KGS": "сом", "RUB": "₽", "USD": "$", "KZT": "₸"}


def load_receipt_rules(path):
    """{1C supplier: (mode, why)} from приходы-1с.csv «Поставщик 1С;Как грузить;Пояснение».

    как в 1С            a purchase and its receipt with the goods and prices of the 1C invoice (the default)
    по отчёту по мешкам the same, the price of the sacks from «Отчёт по мешкам»
    по своду            not loaded: the goods come from the summary of contracts, with its dates and prices
    без цены            goods only, on the day of the 1C invoice: no purchase and no debt
    не грузить          not loaded at all
    """
    rules = {}
    for row in readers.read_csv(path):
        name = readers.clean_name(row.get("Поставщик 1С", ""))
        mode = (row.get("Как грузить") or "").strip()
        if not name:
            continue
        if mode not in RECEIPT_MODES:
            raise readers.ReportError(
                f"{Path(path).name}, строка {row['_line']}: «{mode}» — можно: {', '.join(RECEIPT_MODES)}."
            )
        rules[name] = (mode, (row.get("Пояснение") or "").strip())
    return rules


@dataclass
class SummaryTable:
    """A table of a sheet of the summary of contracts and the product it brings."""

    sheet: str
    table: str
    product: str
    currency: str


def load_summary_tables(path):
    """[SummaryTable] from свод-1с.csv «Лист свода;Таблица;Товар;Валюта»."""
    result = []
    for row in readers.read_csv(path):
        sheet = (row.get("Лист свода") or "").strip()
        table = (row.get("Таблица") or "").strip().upper()
        product = readers.clean_name(row.get("Товар", ""))
        if not (sheet and table and product):
            raise readers.ReportError(f"{Path(path).name}, строка {row['_line']}: нужны лист, таблица и товар.")
        currency = (row.get("Валюта") or "").strip().upper()
        if currency not in CURRENCY_SIGN:
            currency = readers.currency_code(currency)
        result.append(SummaryTable(sheet, table, product, currency))
    return result


@dataclass
class SummaryFix:
    """A wagon line of the summary loaded with other kilograms, at the summary's price."""

    sheet: str
    lot: str
    quantity: Decimal  # as the summary has it
    corrected: Decimal
    why: str
    used: int = 0


def load_summary_fixes(path):
    """[SummaryFix] from поправки-свода.csv «Лист свода;Партия;Кг в своде;Кг;Пояснение»: the line of the lot
    with those kilograms is loaded with the other kilograms. A fix that finds no such line stops the load."""
    result = []
    for row in readers.read_csv(path):
        sheet = (row.get("Лист свода") or "").strip()
        lot = readers.clean_name(row.get("Партия", ""))
        quantity, corrected = readers.number(row.get("Кг в своде")), readers.number(row.get("Кг"))
        if not (sheet and lot) or quantity <= 0 or corrected <= 0:
            raise readers.ReportError(f"{Path(path).name}, строка {row['_line']}: нужны лист, партия и килограммы.")
        result.append(SummaryFix(sheet, lot, quantity, corrected, (row.get("Пояснение") or "").strip()))
    return result


def load_manual_arrivals(path, names):
    """[Purchase] from приходы-вручную.csv «Дата;Поставщик;Товар;Количество;Цена;Валюта;Пояснение»: goods that
    came in and are in no report. With a price — a purchase and its receipt (a debt), without — goods only."""
    result = []
    for row in readers.read_csv(path):
        where = f"{Path(path).name}, строка {row['_line']}"
        try:
            when = readers.day(row.get("Дата", ""))
        except (ValueError, readers.ReportError) as error:
            raise readers.ReportError(f"{where}: нет даты.") from error
        supplier = readers.clean_name(row.get("Поставщик", ""))
        product = readers.clean_name(row.get("Товар", ""))
        quantity = readers.number(row.get("Количество"))
        price = readers.number(row.get("Цена")) if (row.get("Цена") or "").strip() else None
        currency = (row.get("Валюта") or "").strip().upper() or "KGS"
        if currency not in CURRENCY_SIGN:
            currency = readers.currency_code(currency)
        if not (supplier and product) or quantity <= 0 or (price is not None and price <= 0):
            raise readers.ReportError(f"{where}: нужны поставщик, товар и количество; цена — больше нуля или пусто.")
        why = (row.get("Пояснение") or "").strip()
        what = f"«{product}» {figure(quantity)}"
        what += f" по {figure(price)} {CURRENCY_SIGN[currency]}" if price is not None else " — только товар, без цены и долга"
        note = f"Приход не по приходной 1С и не по своду: {supplier}, {what}" + (f". {why}" if why else "")
        result.append(
            Purchase(when, our_name(names, supplier), currency, [(product, quantity, price)], note, "вручную", priced=price is not None)
        )
    return result


def _brand(product):
    """«2/C Мешок Мариям 50кг» → «мариям»: the name of a sack without its grade, «Мешок» and weight."""
    words = [
        word
        for word in product.lower().split()
        if not re.match(r"^(\d|высший)/[cс]$", word) and word not in ("мешок", "кг") and not re.match(r"^\d+(?:[.,]\d+)?кг$", word)
    ]
    return words[0] if words else ""


def _bag_lines(bags, receipt, product, quantity, amount):
    """([(quantity, price)], remark, unlike 1C) for a line of sacks from «Отчёт по мешкам»: the line of the same
    day and quantity, or the lines of the same day and sack that add up to it. A day with no line there is
    looked for with another year (a slip of the pen). Not found: (None, remark, True), and the 1C price stays."""
    brand = _brand(product)
    same_day = [line for line in bags if line.date == receipt.date]
    other_year = [
        line
        for line in bags
        if line.date and line.date != receipt.date and (line.date.day, line.date.month) == (receipt.date.day, receipt.date.month)
    ]
    chosen = []
    for rows in (same_day, other_year):
        chosen = [line for line in rows if line.quantity == quantity]
        if len(chosen) > 1:
            chosen = [line for line in chosen if brand and brand in line.name.lower()]
        if len(chosen) != 1:
            chosen = [line for line in rows if brand and brand in line.name.lower()]
            if sum((line.quantity for line in chosen), ZERO) != quantity:
                chosen = []
        if chosen:
            break
    price_1c = (amount / quantity).quantize(CENT)
    if not chosen:
        return None, f"«{product}» {figure(quantity)}: в «Отчёте по мешкам» строки нет — цена как в 1С", True
    told = "; ".join(
        f"«{line.name}» {figure(line.quantity)} по {figure(line.price)}" + (f" от {line.date:%d.%m.%Y}" if line.date != receipt.date else "")
        for line in chosen
    )
    same = len(chosen) == 1 and chosen[0].price == price_1c
    remark = f"«{product}»: цена по «Отчёту по мешкам» — {told}" + ("" if same else f" (в 1С {figure(price_1c)})")
    return [(line.quantity, line.price) for line in chosen], remark, not same


def _purchases(plan):
    """Goods coming in: the 1C receipts, each the way приходы-1с.csv says, and the wagons of the summary of contracts.

    Every 1C receipt comes off the goods in of «Движение запасов»: the rest of it is goods that came without
    a receipt. What is not loaded as 1C has it (по своду, не грузить) is counted in `plan.shift`, so the
    check can tell why the stock differs from 1C."""
    find = readers.find
    path = find(plan.folder, "Приходные", suffix=".xlsx", optional=True)
    if path is None:
        return
    plan.receipts = [receipt for receipt in readers.receipts(path) if receipt.date <= plan.until]
    rules_path = find(plan.folder, RECEIPT_RULES_FILE, optional=True)
    rules = load_receipt_rules(rules_path) if rules_path else {}
    bags_path = find(plan.folder, "мешкам", suffix=".xlsx", optional=True)
    bags = readers.bag_report(bags_path) if bags_path else []
    tables_path = find(plan.folder, SUMMARY_TABLES_FILE, optional=True)
    tables = load_summary_tables(tables_path) if tables_path else []
    fixes_path = find(plan.folder, SUMMARY_FIXES_FILE, optional=True)
    fixes = load_summary_fixes(fixes_path) if fixes_path else []
    not_loaded = defaultdict(lambda: defaultdict(lambda: ZERO))  # product → month → quantity of 1C left out
    for receipt in plan.receipts:
        mode, why = rules.get(receipt.supplier, (AS_1C, ""))
        if mode == BY_BAGS and not bags:
            raise readers.ReportError(f"Приходные {receipt.supplier} — «{BY_BAGS}», а «Отчёта по мешкам» в папке нет.")
        if mode == BY_SUMMARY and not tables:
            raise readers.ReportError(f"Приходные {receipt.supplier} — «{BY_SUMMARY}», а файла {SUMMARY_TABLES_FILE}.csv в папке нет.")
        month = receipt.date.month
        for product, quantity, _amount in receipt.lines:
            plan.received_1c[(month, product)] = plan.received_1c.get((month, product), ZERO) + quantity
        sign = CURRENCY_SIGN[receipt.currency]
        head = f"1С: приходная {receipt.number_text} от {receipt.date:%d.%m.%Y}, {receipt.supplier}, {figure(receipt.amount)} {sign}"
        goods = ", ".join(f"«{product}» {figure(quantity)}" for product, quantity, _amount in receipt.lines)
        if mode in (SKIP, BY_SUMMARY):
            for product, quantity, _amount in receipt.lines:
                not_loaded[product][month] += quantity
            if mode == SKIP:
                plan.receipt_notes.append(
                    f"не грузится {receipt.number_text} от {receipt.date:%d.%m.%Y} {receipt.supplier}: {goods}" + (f" — {why}" if why else "")
                )
            continue
        supplier = our_name(plan.names, receipt.supplier)
        if mode == NO_PRICE:
            note = f"{head}. Только товар, без цены и долга" + (f": {why}" if why else "")
            lines = [(product, quantity, None) for product, quantity, _amount in receipt.lines]
            plan.purchases.append(Purchase(receipt.date, supplier, receipt.currency, lines, note, "1С", priced=False))
            continue
        lines, remarks = [], []
        for product, quantity, amount in receipt.lines:
            if mode == BY_BAGS:
                found, remark, unlike = _bag_lines(bags, receipt, product, quantity, amount)
                remarks.append(remark)
                if unlike:
                    plan.receipt_notes.append(f"{receipt.number_text} от {receipt.date:%d.%m.%Y}: {remark}")
                if found:
                    lines += [(product, count, price) for count, price in found]
                    continue
            try:
                lines += [(product, count, price) for count, price, _sum in priced(quantity, amount)]
            except AllocationError as error:
                raise readers.ReportError(f"Приходная {receipt.number_text}, «{product}»: {error}") from error
        note = head + "".join(f". {remark}" for remark in remarks) + (f". {why}" if why else "")
        plan.purchases.append(Purchase(receipt.date, supplier, receipt.currency, lines, note, "1С"))
    loaded = defaultdict(lambda: defaultdict(lambda: ZERO))
    if tables:
        summary_path = find(plan.folder, "СВОД", suffix=".xlsx")
        sheets = defaultdict(list)
        for table in tables:
            sheets[table.sheet].append(table)
            plan.from_summary.add(table.product)
        for sheet, sheet_tables in sheets.items():
            rows = readers.arrivals(summary_path, sheet, [table.table for table in sheet_tables])
            for table in sheet_tables:
                sign = CURRENCY_SIGN[table.currency]
                for arrival in rows:
                    if arrival.product != table.table:
                        continue
                    if arrival.arrived is None:
                        if arrival.sent is None or arrival.sent.year == plan.year:
                            sent = f", отправлено {arrival.sent:%d.%m.%Y}" if arrival.sent else ""
                            plan.receipt_notes.append(
                                f"свод, партия {arrival.lot} ({arrival.shipper}): {figure(arrival.quantity)} кг{sent} — "
                                "даты прибытия нет, не грузится"
                            )
                        continue
                    if arrival.arrived.year != plan.year or arrival.arrived > plan.until:
                        continue
                    sent = f"отправлено {arrival.sent:%d.%m.%Y}, " if arrival.sent else ""
                    quantity, weight = arrival.quantity, f"{figure(arrival.quantity)} кг по {figure(arrival.price)} {sign} = {figure(arrival.amount)} {sign}"
                    fix = next((f for f in fixes if (f.sheet, f.lot, f.quantity) == (sheet, arrival.lot, arrival.quantity)), None)
                    if fix is not None:
                        fix.used += 1
                        quantity = fix.corrected
                        weight = (
                            f"{figure(quantity)} кг по {figure(arrival.price)} {sign} = {figure(quantity * arrival.price)} {sign}; "
                            f"в своде {figure(arrival.quantity)} кг" + (f" — {fix.why}" if fix.why else "")
                        )
                        plan.receipt_notes.append(f"свод, партия {arrival.lot}, прибыло {arrival.arrived_text}: {weight}")
                    note = (
                        f"Свод, лист «{sheet}», партия {arrival.lot}: {arrival.shipper}, контракт {arrival.contract}; "
                        f"{sent}прибыло {arrival.arrived_text}, вагонов {figure(arrival.wagons)}; {weight}. "
                        "Приход по своду: в приходных 1С цена условная, даты позже"
                    )
                    plan.purchases.append(
                        Purchase(
                            arrival.arrived,
                            our_name(plan.names, arrival.shipper),
                            table.currency,
                            [(table.product, quantity, arrival.price)],
                            note,
                            "свод",
                        )
                    )
                    loaded[table.product][arrival.arrived.month] += quantity
    manual_path = find(plan.folder, MANUAL_FILE, optional=True)
    for purchase in load_manual_arrivals(manual_path, plan.names) if manual_path else []:
        if purchase.date.year != plan.year or purchase.date > plan.until:
            continue
        plan.purchases.append(purchase)
        plan.receipt_notes.append(f"{purchase.date:%d.%m.%Y}: {purchase.note}")
        for product, quantity, _price in purchase.lines:
            loaded[product][purchase.date.month] += quantity
    for fix in fixes:
        if fix.used != 1:
            raise readers.ReportError(
                f"{SUMMARY_FIXES_FILE}.csv: в своде, лист «{fix.sheet}», партия {fix.lot}, строк с {figure(fix.quantity)} кг "
                f"{fix.used}, а нужна одна (с датой прибытия в году загрузки)."
            )
    for product in set(not_loaded) | set(loaded):
        months = set(not_loaded[product]) | set(loaded[product])
        plan.shift[product] = {month: loaded[product][month] - not_loaded[product][month] for month in months}
    plan.purchases.sort(key=lambda purchase: (purchase.date, purchase.source, purchase.supplier))


# ---------- goods ----------


def _goods(plan, sales, outputs):
    sold_products = {product for sale in sales.values() for product, _q, _r in sale.lines}
    produced = {name for output in outputs for name, _q, _u in output.items}
    for row in plan.stock_year:
        plan.scope.setdefault(row.product, row.warehouse)
    for product in sold_products | produced:
        if product not in plan.scope:
            plan.problems.append(f"«{product}» нет в «Движении запасов»: товар не загружается.")
    for purchase in plan.purchases:
        for product, _quantity, _price in purchase.lines:
            if product not in plan.scope:
                raise readers.ReportError(f"«{product}» ({purchase.note[:60]}…) нет в «Движении запасов».")
    for output in outputs:
        items = [item for item in output.items if item[0] in plan.scope and product_category(item[0]) != "WHEAT"]
        if len(items) != len(output.items):
            # A «Сборка» of wheat into the raw store is goods that came in without a receipt: it is counted
            # with the other goods in of «Движение запасов» (or left out when wheat comes from the summary).
            continue
        plan.outputs.append(output)
    produced_month = defaultdict(lambda: defaultdict(lambda: ZERO))
    for output in plan.outputs:
        for name, quantity, _unit in output.items:
            produced_month[output.date.month][name] += quantity
    sold_month = defaultdict(lambda: defaultdict(lambda: ZERO))
    for sale in sales.values():
        for product, quantity, _revenue in sale.lines:
            sold_month[sale.date.month][product] += quantity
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
            received = plan.received_1c.get((month, product), ZERO)
            extra_in = incoming - produced_month[month][product] - received
            extra_out = outgoing - sold_month[month][product]
            if extra_in < 0:
                plan.problems.append(
                    f"{readers.MONTHS[month - 1]}: «{product}» выпущено {produced_month[month][product]}, "
                    f"по приходным {received}, а приход по складу {incoming}."
                )
                extra_in = ZERO
            if extra_in and product in plan.from_summary:
                plan.receipt_notes.append(
                    f"{readers.MONTHS[month - 1].lower()}: «{product}» пришло в 1С без приходной (например, «Сборкой») "
                    f"{figure(extra_in)} — не грузится: приход этого товара только по своду"
                )
                shift = plan.shift.setdefault(product, {})
                shift[month] = shift.get(month, ZERO) - extra_in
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
    for line, sale in sales.items():
        if sale.number in plan.copied:
            # Lines and prices as in the 1C invoice itself: one product may go at two prices.
            plan.sale_lines[line] = list(plan.copied[sale.number])
            continue
        plan.sale_lines[line] = []
        for product, quantity, revenue in sale.lines:
            try:
                priced_lines = priced(quantity, revenue)
            except AllocationError as error:
                raise readers.ReportError(f"Накладная {sale.number}, «{product}»: {error}") from error
            if len(priced_lines) > 1:
                plan.uneven.setdefault(line, []).append((product, quantity, revenue))
            elif priced_lines[0][1] != priced_lines[0][1].quantize(CENT):
                plan.averaged.setdefault(line, []).append((product, quantity, revenue, priced_lines[0][1]))
            plan.sale_lines[line] += [(product, qty, price, amount) for qty, price, amount in priced_lines]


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


def cash_by_day(plan):
    """{day: cash at the end of the day} by the plan, from the opening balance."""
    moves = defaultdict(lambda: ZERO)
    for item in plan.money:
        if item.operation == "deposit-to-bank":
            moves[item.date] -= item.amount
        elif item.operation == "withdraw-from-bank":
            moves[item.date] += item.amount
        elif item.account == CASH:
            moves[item.date] += item.amount if item.order < 2 else -item.amount
    balance = plan.cash_opening
    result = {}
    for day in sorted(moves):
        balance += moves[day]
        result[day] = balance
    return result


def cash_by_day_1c(plan):
    """{day: cash at the end of the day} by the 1C lines of the cash desk, as they are."""
    moves = defaultdict(lambda: ZERO)
    for decision in plan.decisions:
        row = decision.row
        if row.source == "приход":
            moves[row.date] += row.amount
        elif row.source == "расход":
            moves[row.date] -= row.amount
    balance = plan.cash_opening
    result = {}
    for day in sorted(moves):
        balance += moves[day]
        result[day] = balance
    return result


def _receipts_summary(plan):
    if not plan.receipts:
        return ["Приход товара: приходных накладных нет — приход по «Движению запасов» за месяц"]
    groups = defaultdict(lambda: [0, defaultdict(lambda: ZERO)])
    for purchase in plan.purchases:
        group = groups[(purchase.source, purchase.priced)]
        group[0] += 1
        for product, quantity, price in purchase.lines:
            if price is not None:
                group[1][purchase.currency] += quantity * price
    lines = [f"Приход товара: приходных накладных 1С {len(plan.receipts)}"]
    titles = {
        ("1С", True): "закупка и приёмка по приходным 1С",
        ("свод", True): "закупка и приёмка по своду (вагоны, даты прибытия и цены свода)",
        ("1С", False): "только товар, без цены и долга (приходные 1С с условной ценой)",
        ("вручную", True): f"закупка и приёмка из {MANUAL_FILE}.csv",
        ("вручную", False): f"только товар, без цены и долга, из {MANUAL_FILE}.csv",
    }
    for key, title in titles.items():
        if key in groups:
            count, sums = groups[key]
            money_text = ", ".join(f"{_sum_text(total)} {CURRENCY_SIGN[currency]}" for currency, total in sorted(sums.items()))
            lines.append(f"  {title}: {count}" + (f" на {money_text}" if money_text else ""))
    for product, months in sorted(plan.shift.items()):
        total = sum(months.values(), ZERO)
        changes = ", ".join(
            f"{readers.MONTHS[month - 1].lower()} {'+' if value > 0 else '−'}{figure(abs(value))}"
            for month, value in sorted(months.items())
            if value
        )
        if total:
            lines.append(f"  «{product}»: приход у нас против 1С {'+' if total > 0 else '−'}{figure(abs(total))} ({changes})")
        elif changes:
            lines.append(f"  «{product}»: приход за год как в 1С, по месяцам иначе ({changes})")
    lines.extend(f"  - {text}" for text in plan.receipt_notes)
    return lines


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
    days = cash_by_day(plan)
    if days:
        low = min(days, key=lambda day: days[day])
        lines.append(f"  наименьший остаток кассы на конец дня: {days[low]:,.2f} ({low:%d.%m})")
        if days[low] < 0:
            theirs = cash_by_day_1c(plan)
            minus = sorted(day for day, value in theirs.items() if value < 0)
            if minus and days[low] == theirs.get(low):
                lines.append(f"    в 1С касса в минусе на конец дня так же: {', '.join(f'{d:%d.%m}' for d in minus)}")
            else:
                lines.append("    В 1С ТАКОГО МИНУСА НЕТ: проверьте перенос QR и правила")
    lines.append(f"Продажи: {len(plan.invoices)} накладных на {sum((i.amount for i in plan.invoices), ZERO):,.2f}; товары каждой — из «Продаж», как в 1С")
    if plan.copied:
        used = sum(1 for invoice in plan.invoices if invoice.number in plan.copied)
        lines.append(
            f"  строки и цены {used} накладных — из «{plan.copied_file}», как в самих накладных 1С "
            "(один товар может идти по двум ценам); по каждому товару количество и сумма сверены с «Продажами»"
        )
        for text in plan.repeated:
            lines.append(f"  {text} вставлена в «{plan.copied_file}» дважды одинаково — взята один раз")
    if plan.averaged:
        by_line = {invoice.line: invoice for invoice in plan.invoices}
        averaged = [(by_line[line], row) for line, rows in plan.averaged.items() for row in rows]
        lines.append(
            f"  ВНИМАНИЕ: в {len(averaged)} строках ({len(plan.averaged)} накладных) цена средняя — больше двух знаков "
            "после запятой: в накладной 1С, видимо, несколько цен. Количество и сумма как в 1С, цена вычислена:"
        )
        for invoice, (product, quantity, amount, price) in sorted(averaged, key=lambda pair: (pair[0].date, pair[0].number)):
            lines.append(
                f"    {invoice.number_text} {invoice.date:%d.%m.%Y} {invoice.customer}: «{product}» "
                f"{quantity.normalize():f} на {amount:,.2f}, цена {price}"
            )
    if plan.uneven:
        by_line = {invoice.line: invoice for invoice in plan.invoices}
        uneven = [(by_line[line], row) for line, rows in plan.uneven.items() for row in rows]
        lines.append(
            f"  ВНИМАНИЕ: в {len(uneven)} строках цена не делится ровно (сумма ÷ количество); "
            "строка разбита на две, последняя единица несёт остаток:"
        )
        for invoice, (product, quantity, amount) in sorted(uneven, key=lambda pair: (pair[0].date, pair[0].number)):
            lines.append(
                f"    {invoice.number_text} {invoice.date:%d.%m.%Y} {invoice.customer}: «{product}» "
                f"{quantity.normalize():f} на {amount:,.2f} = {amount / quantity:.6f} за единицу"
            )
    lines.append(
        f"  оплачено при продаже — по «% оплаты» накладных 1С: {len(plan.paid_at_sale)} накладных "
        f"на {sum(plan.paid_at_sale.values(), ZERO):,.2f}; остальные деньги покупателей гасят их долг"
    )
    unlike = paid_unlike_1c(plan)
    if unlike:
        lines.append(
            f"  ВНИМАНИЕ: в {len(unlike)} накладных денег в день продажи не столько, сколько 1С считает оплаченным; "
            "у нас остаток накладной — долг покупателя:"
        )
        for invoice, got in unlike:
            later = plan.paid_later.get(invoice.line)
            lines.append(
                f"    {invoice.number_text} {invoice.date:%d.%m.%Y} {invoice.customer}: {invoice.amount:,.2f}, "
                f"в 1С оплачено {invoice.paid_percent or 0}%, деньгами при продаже {got:,.2f}"
                + (f"; видимо, оплачена {later.date:%d.%m.%Y} на {later.amount:,.2f}" if later is not None else "")
                + " — в комментариях «Проверить»"
            )
    lines.append(f"Выпуск: {len(plan.outputs)} дней")
    lines.append(f"Товары: {len(plan.scope)}")
    if plan.problems:
        problems = ["Замечания:", *(f"  - {text}" for text in plan.problems)]
    else:
        problems = []
    # The goods coming in write their numbers themselves («1 090», «24,84»): their commas stay.
    return "\n".join(
        ["\n".join(lines).replace(",", " "), *_receipts_summary(plan), *(line.replace(",", " ") for line in problems)]
    )
