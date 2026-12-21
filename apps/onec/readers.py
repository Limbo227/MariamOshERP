"""Readers for the 1C reports a company exports for a year.

Every reader returns plain rows (dicts and tuples of str, Decimal, date) and knows nothing
about the database. The files are the ones 1C saves from its lists and reports:

    Поступление в кассу      CSV  Дата;Откуда;…;Статья;Сумма;…;Операция;Комментарий
    Расходы из кассы         CSV  Дата;Статья;Сумма;…;Комментарий;Операция;…;Корреспонденция
    Поступления на счёт (QR) CSV  Дата;Откуда;…;Сумма;Валюта;Операция;Статья;Комментарий
    Расходные накладные      CSV  …;Дата;Номер;Покупатель / Поставщик;Сумма;…;% оплаты;Структурная единица;…
    Производство             CSV  Дата;Номенклатура (строки «товар, 104 шт»);…;Получатель;…
    Продажи                  XLSX лист за год и на каждый месяц: покупатель, под ним его расходные
                             накладные, под накладной товары с количеством и выручкой
    Движение запасов         XLSX год и месяцы: склад, товар, начало, приход, расход, конец
    Дебиторская задолженность XLSX листы покупателей и прочих расчётов, за год и за месяц:
                             долг на начало, увеличение, уменьшение, на конец
    Денежный поток           XLSX листы наличных и безнала, за год и за месяц: остатки,
                             поступления и платежи по операциям и контрагентам
    Накладные по строкам     XLSX скопированы из самих накладных 1С вручную: номер «НФУК-000007»,
                             под ним шапка (Номенклатура, Количество, Цена, Сумма) и строки
    Приходные накладные      XLSX лист списка (Дата, Номер, Поставщик, Сумма, Валюта, Склад) и лист
                             разбивки: поставщик, под ним его накладные, под накладной товары
    Отчёт по мешкам          XLSX поставщик, под ним строки: мешок, количество, цена, сумма, дата, куда
    Свод по договорам        XLSX на листе таблицы по товарам («ПШЕНИЦА»): партия, отправитель, контракт,
                             отправлено, прибыло, вагонов, количество, цена, сумма
"""

import csv
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

MONTHS = (
    "Январь",
    "Февраль",
    "Март",
    "Апрель",
    "Май",
    "Июнь",
    "Июль",
    "Август",
    "Сентябрь",
    "Октябрь",
    "Ноябрь",
    "Декабрь",
)
ZERO = Decimal("0")


class ReportError(ValueError):
    """A file is missing or does not look like the 1C report it should be."""


def number(text):
    """«1 234 567,50» → Decimal. Empty → 0."""
    if text is None:
        return ZERO
    if isinstance(text, (int, float, Decimal)):
        return Decimal(str(text))
    cleaned = str(text).replace("\xa0", "").replace(" ", "").replace(",", ".").strip()
    if not cleaned:
        return ZERO
    try:
        return Decimal(cleaned)
    except ArithmeticError as exc:
        raise ReportError(f"Не число: «{text}».") from exc


def day(text):
    """«05.01.2026» → date."""
    match = re.match(r"^\s*(\d{2})\.(\d{2})\.(\d{4})", text or "")
    if not match:
        raise ReportError(f"Не дата: «{text}».")
    return date(int(match.group(3)), int(match.group(2)), int(match.group(1)))


def clean_name(text):
    """1C names come with stray spaces and the odd backslash: «1\\С Мариям 10кг»."""
    return re.sub(r"\s+", " ", (text or "").replace("\\", "/")).strip()


def read_csv(path):
    """Rows of a 1C CSV list (UTF-8 with BOM, «;»). Empty rows are dropped; each row keeps its line number."""
    rows = []
    with open(path, encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter=";")
        for row in reader:
            if not any((value or "").strip() for value in row.values() if isinstance(value, str)):
                continue
            row = {key: (value or "") for key, value in row.items() if key is not None}
            row["_line"] = reader.line_num
            rows.append(row)
    return rows


def _require(rows, path, columns):
    if not rows:
        return
    missing = [name for name in columns if name not in rows[0]]
    if missing:
        raise ReportError(f"В файле {Path(path).name} нет колонок: {', '.join(missing)}.")


@dataclass
class CashRow:
    """One line of the cash or bank lists, the way 1C shows it."""

    source: str  # "приход", "расход" or "банк"
    line: int
    date: date
    amount: Decimal
    operation: str
    article: str
    party: str = ""
    comment: str = ""
    correspondence: str = ""
    currency: str = ""

    @property
    def key(self):
        return f"{self.source}:{self.line}"


def cash_receipts(path):
    rows = read_csv(path)
    _require(rows, path, ("Дата", "Откуда", "Статья", "Сумма", "Операция", "Комментарий"))
    return [
        CashRow(
            source="приход",
            line=row["_line"],
            date=day(row["Дата"]),
            amount=number(row["Сумма"]),
            operation=row["Операция"].strip(),
            article=row["Статья"].strip(),
            party=clean_name(row["Откуда"]),
            comment=row["Комментарий"].strip(),
            correspondence=row.get("Корреспонденция", "").strip(),
        )
        for row in rows
        if row.get("Дата", "").strip()
    ]


def cash_payments(path):
    rows = read_csv(path)
    _require(rows, path, ("Дата", "Статья", "Сумма", "Комментарий", "Операция", "Корреспонденция"))
    return [
        CashRow(
            source="расход",
            line=row["_line"],
            date=day(row["Дата"]),
            amount=number(row["Сумма"]),
            operation=row["Операция"].strip(),
            article=row["Статья"].strip(),
            party=clean_name(row.get("Куда", "")),
            comment=row["Комментарий"].strip(),
            correspondence=row["Корреспонденция"].strip(),
        )
        for row in rows
        if row.get("Дата", "").strip()
    ]


def bank_receipts(path):
    rows = read_csv(path)
    _require(rows, path, ("Дата", "Откуда", "Сумма", "Валюта", "Операция", "Статья", "Комментарий"))
    return [
        CashRow(
            source="банк",
            line=row["_line"],
            date=day(row["Дата"]),
            amount=number(row["Сумма"]),
            operation=row["Операция"].strip(),
            article=row["Статья"].strip(),
            party=clean_name(row["Откуда"]),
            comment=row["Комментарий"].strip(),
            correspondence=row.get("Корреспонденция", "").strip(),
            currency=row["Валюта"].strip(),
        )
        for row in rows
        if row.get("Дата", "").strip()
    ]


@dataclass
class Invoice:
    line: int
    date: date
    customer: str
    amount: Decimal
    paid_percent: Decimal | None
    warehouse: str
    number: int = 0  # «НФУК-000927» → 927: the same number as «Расходная накладная 927» in «Продажи»
    number_text: str = ""


def invoices(path):
    """Расходные накладные. A row marked «-1» in the first column is not posted in 1C and is left out."""
    rows = read_csv(path)
    _require(rows, path, ("Дата", "Номер", "Покупатель / Поставщик", "Сумма", "% оплаты", "Структурная единица"))
    flag = next(iter(rows[0])) if rows else ""
    result = []
    for row in rows:
        if not row["Дата"].strip() or row.get(flag, "").strip() == "-1":
            continue
        amount = number(row["Сумма"])
        if amount <= 0:
            continue
        percent = row["% оплаты"].strip()
        text = row["Номер"].strip()
        digits = re.search(r"(\d+)\s*$", text)
        if not digits:
            raise ReportError(f"Расходные накладные, строка {row['_line']}: нет номера накладной.")
        result.append(
            Invoice(
                line=row["_line"],
                date=day(row["Дата"]),
                customer=clean_name(row["Покупатель / Поставщик"]),
                amount=amount,
                paid_percent=number(percent) if percent else None,
                warehouse=clean_name(row["Структурная единица"]),
                number=int(digits.group(1)),
                number_text=text,
            )
        )
    return result


@dataclass
class Output:
    line: int
    date: date
    warehouse: str
    items: list = field(default_factory=list)  # (product name, quantity, unit)


def production(path):
    rows = read_csv(path)
    _require(rows, path, ("Дата", "Номенклатура", "Получатель"))
    result = []
    for row in rows:
        if not row["Дата"].strip():
            continue
        items = []
        for text in row["Номенклатура"].split("\n"):
            text = text.strip()
            if not text:
                continue
            match = re.match(r"^(.*),\s*([\d\s\xa0]+(?:,\d+)?)\s*(\S+)$", text)
            if not match:
                raise ReportError(f"Производство, строка {row['_line']}: не понял «{text}».")
            items.append((clean_name(match.group(1)), number(match.group(2)), match.group(3)))
        result.append(Output(line=row["_line"], date=day(row["Дата"]), warehouse=clean_name(row["Получатель"]), items=items))
    return result


def _workbook(path):
    import openpyxl

    return openpyxl.load_workbook(path, data_only=True, read_only=True)


def _sheet_rows(sheet):
    return [row for row in sheet.iter_rows(values_only=True) if any(value not in (None, "") for value in row)]


def _month_sheets(book, path):
    sheets = {}
    for title in book.sheetnames:
        name = title.strip().capitalize()
        if name in MONTHS:
            sheets[MONTHS.index(name) + 1] = book[title]
    if not sheets:
        raise ReportError(f"В файле {Path(path).name} нет листов с названиями месяцев.")
    return sheets


@dataclass
class SaleInvoice:
    """One «Расходная накладная» of the «Продажи» report with its goods exactly as 1C has them."""

    number: int
    date: date
    customer: str
    lines: list = field(default_factory=list)  # [(product, quantity, revenue)]

    @property
    def amount(self):
        return sum((revenue for _product, _quantity, revenue in self.lines), ZERO)


SALE_INVOICE = re.compile(r"^Расходная накладная (\d+) от (\d{2}\.\d{2}\.\d{4})")
SALE_HEADINGS = ("Покупатель", "Документ движения", "Номенклатура", "Итого")


def _sale_sheet(sheet, title):
    """{number: SaleInvoice} of one sheet: a customer, under it its invoices, under each invoice its goods.

    The invoice row carries the invoice's totals; its goods must add up to them.
    """
    result = {}
    customer = None
    invoice = None
    totals = {}
    for row in _sheet_rows(sheet):
        name = clean_name(str(row[0])) if row[0] is not None else ""
        if not name or name in SALE_HEADINGS:
            continue
        unit = row[1] if len(row) > 1 else None
        quantity = number(next((value for value in row[2:5] if value not in (None, "")), None))
        revenue = number(row[5] if len(row) > 5 else None)
        match = SALE_INVOICE.match(name)
        if unit in (None, "") and match:
            key = int(match.group(1))
            if key in result:
                raise ReportError(f"«Продажи», лист «{title}»: накладная {key} записана дважды.")
            invoice = result[key] = SaleInvoice(number=key, date=day(match.group(2)), customer=customer)
            totals[key] = (quantity, revenue)
            continue
        if unit in (None, ""):
            customer = name
            invoice = None
            continue
        if invoice is None:
            raise ReportError(f"«Продажи», лист «{title}»: товар «{name}» не под расходной накладной. Нужен отчёт с документами.")
        invoice.lines.append((name, quantity, revenue))
    for key, invoice in result.items():
        quantity = sum((line[1] for line in invoice.lines), ZERO)
        if (quantity, invoice.amount) != totals[key]:
            raise ReportError(
                f"«Продажи», лист «{title}»: в накладной {key} товары дают {quantity} шт. на {invoice.amount}, "
                f"а итог накладной {totals[key][0]} на {totals[key][1]}."
            )
    return result


def sales_by_invoice(path):
    """{number: SaleInvoice} from the «Продажи» report: every invoice with its goods.

    The year sheet («2026») is read; every month sheet must hold exactly the year's invoices of
    that month with the same goods, otherwise the file was copied wrong and nothing is loaded.
    Without a year sheet the month sheets are read together.
    """
    book = _workbook(path)
    months = {month: _sale_sheet(sheet, MONTHS[month - 1]) for month, sheet in _month_sheets(book, path).items()}
    year_titles = [title for title in book.sheetnames if title.strip().isdigit()]
    year = _sale_sheet(book[year_titles[0]], year_titles[0]) if year_titles else None
    book.close()
    joined = {}
    problems = []
    for month, invoices in sorted(months.items()):
        for key, invoice in invoices.items():
            if invoice.date.month != month:
                problems.append(f"лист «{MONTHS[month - 1]}»: накладная {key} от {invoice.date:%d.%m.%Y} другого месяца")
            if key in joined:
                problems.append(f"накладная {key} есть в двух месячных листах")
            joined[key] = invoice
    if year is not None:
        for key in sorted(set(year) ^ set(joined)):
            where = "в листе года" if key in year else "в месячном листе"
            problems.append(f"накладная {key} есть только {where}")
        for key in sorted(set(year) & set(joined)):
            mine, theirs = year[key], joined[key]
            if (mine.date, mine.customer, sorted(mine.lines)) != (theirs.date, theirs.customer, sorted(theirs.lines)):
                problems.append(f"накладная {key}: в листе года и в листе «{MONTHS[theirs.date.month - 1]}» разные товары")
    if problems:
        shown = "; ".join(problems[:10]) + (f" и ещё {len(problems) - 10}" if len(problems) > 10 else "")
        raise ReportError(f"«Продажи»: листы не сходятся: {shown}.")
    return year if year is not None else joined


COPIED_NUMBER = re.compile(r"^[A-ZА-ЯЁ]{2,}-0*(\d+)$")
COPIED_COLUMNS = ("Номенклатура", "Количество", "Цена", "Сумма")


def copied_invoices(path):
    """Invoices copied by hand from 1C, line by line: ({number: [(product, quantity, price, amount)]}, [repeated]).

    «Продажи» adds up one product of an invoice even when it went at two prices; these are the lines
    themselves. Every line must be quantity × price = amount. An invoice pasted twice the same is taken
    once (its number is in `repeated`); twice with other lines is an error.
    """
    name = Path(path).name
    found = {}
    repeated = []

    def close(key, text, lines, where):
        if key is None:
            return
        if not lines:
            raise ReportError(f"«{name}», {where}: у накладной {text} нет строк.")
        if key in found:
            if found[key] != lines:
                raise ReportError(f"«{name}»: накладная {text} вставлена дважды, и строки разные.")
            repeated.append(text)
            return
        found[key] = lines

    for sheet in _workbook(path).worksheets:
        key, text, columns, lines = None, "", None, []
        for index, row in enumerate(sheet.iter_rows(values_only=True), 1):
            cells = [value.strip() if isinstance(value, str) else value for value in row]
            filled = [value for value in cells if value not in (None, "")]
            where = f"лист «{sheet.title}», строка {index}"
            if not filled:
                continue
            if len(filled) == 1 and isinstance(filled[0], str) and COPIED_NUMBER.match(filled[0]):
                close(key, text, lines, where)
                text = filled[0]
                key, columns, lines = int(COPIED_NUMBER.match(text).group(1)), None, []
                continue
            if "Номенклатура" in cells:
                missing = [column for column in COPIED_COLUMNS if column not in cells]
                if missing:
                    raise ReportError(f"«{name}», {where}: в шапке нет колонок {', '.join(missing)}.")
                columns = {column: cells.index(column) for column in COPIED_COLUMNS}
                continue
            if key is None or columns is None:
                raise ReportError(f"«{name}», {where}: строка не под номером накладной и шапкой: {filled}.")
            product = clean_name(str(cells[columns["Номенклатура"]] or ""))
            quantity, price, amount = (number(cells[columns[column]]) for column in ("Количество", "Цена", "Сумма"))
            if not product or quantity <= 0:
                raise ReportError(f"«{name}», {where}: нет товара или количества.")
            if price != price.quantize(Decimal("0.0001")) or (quantity * price).quantize(Decimal("0.01")) != amount:
                raise ReportError(f"«{name}», {where}, накладная {text}: {quantity} × {price} не равно {amount}.")
            lines.append((product, quantity, price, amount))
        close(key, text, lines, f"лист «{sheet.title}», конец")
    if not found:
        raise ReportError(f"В «{name}» нет ни одной накладной.")
    return found, repeated


@dataclass
class StockRow:
    warehouse: str
    product: str
    opening: Decimal
    incoming: Decimal
    outgoing: Decimal
    closing: Decimal


def _stock_sheet(sheet):
    """Rows of one sheet of «Движение запасов».

    The report has three levels: the warehouse, then the goods' home warehouse, then the goods.
    A warehouse line is followed at once by its first home line; a home line by goods. Goods kept
    away from their home (empty sacks lying in the finished goods store) are left out.
    """
    lines = []
    for row in _sheet_rows(sheet)[3:]:
        name = clean_name(str(row[0])) if row[0] is not None else ""
        if name and name != "Итого":
            lines.append((name, row))
    rows = []
    warehouse = home = None
    for index, (name, row) in enumerate(lines):
        header = name.startswith("Склад")
        if header:
            following = lines[index + 1][0] if index + 1 < len(lines) else ""
            if following.startswith("Склад"):
                warehouse = name
            else:
                home = name
            continue
        if home != warehouse:
            continue
        values = [number(value) for value in (list(row[1:6]) + [None] * 5)[:5]]
        rows.append(StockRow(warehouse, name, values[0], values[1], values[3], values[4]))
    return rows


def stock_movement(path):
    """({month: [StockRow]}, [StockRow] of the year). A month sheet that repeats the year is rebuilt:
    1C sometimes saves the year into «Январь»; then January = year − February…December."""
    book = _workbook(path)
    titles = [title for title in book.sheetnames if title.strip().capitalize() not in MONTHS]
    if not titles:
        raise ReportError(f"В файле {Path(path).name} нет листа за год.")
    year = _stock_sheet(book[titles[0]])
    months = {month: _stock_sheet(sheet) for month, sheet in _month_sheets(book, path).items()}
    book.close()
    as_key = lambda rows: {(r.warehouse, r.product): r for r in rows}  # noqa: E731
    year_rows = as_key(year)
    first = min(months)
    if as_key(months[first]) == year_rows and len(months) > 1:
        rebuilt = []
        for key, total in year_rows.items():
            later = [as_key(months[m]).get(key) for m in months if m != first]
            incoming = total.incoming - sum((r.incoming for r in later if r), ZERO)
            outgoing = total.outgoing - sum((r.outgoing for r in later if r), ZERO)
            rebuilt.append(
                StockRow(key[0], key[1], total.opening, incoming, outgoing, total.opening + incoming - outgoing)
            )
        months[first] = rebuilt
    return months, year


CUSTOMERS = "клиенты"
OTHERS = "прочее"


def _sheet_month(title):
    """The month a sheet's title names («Дебитор-Клиенты-Декабрь» → 12), or None for the year."""
    lowered = title.lower()
    for index, month in enumerate(MONTHS, start=1):
        if month.lower() in lowered:
            return index
    return None


def _debt_columns(header, subheader):
    """Positions of the receivables report columns, found by their headings.

    The first column after the name is the debt at the start: 1C leaves its heading empty. The increase and
    the decrease are the first «Сумма» under their group; the debt at the end is the column «Итого».
    """

    def under(group):
        start = next((i for i, value in enumerate(header) if str(value or "").strip() == group), None)
        if start is None:
            return None
        return next((i for i in range(start, len(subheader)) if str(subheader[i] or "").strip() == "Сумма"), start)

    closing = next((i for i, value in enumerate(subheader) if str(value or "").strip() == "Итого"), None)
    if closing is None:
        raise ReportError("В «Дебиторской задолженности» нет колонки «Итого».")
    return {"opening": 1, "increase": under("Увеличение долга"), "decrease": under("Уменьшение долга"), "closing": closing}


@dataclass
class Debt:
    opening: Decimal
    increase: Decimal
    decrease: Decimal
    closing: Decimal


def _debt_sheet(sheet):
    rows = _sheet_rows(sheet)
    head = next((i for i, row in enumerate(rows) if str(row[0] or "").strip() == "Контрагент"), None)
    if head is None or head + 1 >= len(rows):
        raise ReportError(f"Лист «{sheet.title}»: нет заголовка «Контрагент».")
    columns = _debt_columns(rows[head], rows[head + 1])
    result = {}
    for row in rows[head + 2 :]:
        name = clean_name(str(row[0])) if row[0] is not None else ""
        if not name or name == "Итого":
            continue
        cells = list(row) + [None] * (max(i for i in columns.values() if i is not None) + 1)
        value = {key: number(cells[index]) if index is not None else ZERO for key, index in columns.items()}
        result[name] = Debt(value["opening"], value["increase"], value["decrease"], value["closing"])
    return result


def debt_sheets(path):
    """{(kind, month or None): {name: Debt}} from the receivables report.

    A sheet with «Прочее» in its title holds other settlements, any other sheet customers; a month in the
    title makes it that month's sheet, without one it is the year. Minus means we owe.
    """
    book = _workbook(path)
    result = {}
    for sheet in book.worksheets:
        kind = OTHERS if "прочее" in sheet.title.lower() else CUSTOMERS
        key = (kind, _sheet_month(sheet.title))
        if key in result:
            raise ReportError(f"В файле {Path(path).name} два листа {kind} за один период.")
        result[key] = _debt_sheet(sheet)
    book.close()
    if (CUSTOMERS, None) not in result:
        raise ReportError(f"В файле {Path(path).name} нет листа покупателей за год.")
    return result


def debtors(path):
    """{customer: (opening, increase, decrease, closing)} of the year sheet of customers."""
    return {
        name: (row.opening, row.increase, row.decrease, row.closing)
        for name, row in debt_sheets(path)[(CUSTOMERS, None)].items()
    }


@dataclass
class FlowAccount:
    """One account of a «Денежный поток» sheet: balances and the lines under «Поступления» and «Платежи»."""

    name: str
    opening: tuple | None = None  # (date, amount)
    closing: tuple | None = None
    totals: dict = field(default_factory=dict)  # «Поступления» / «Платежи» → amount
    operations: dict = field(default_factory=dict)  # (direction, operation) → amount
    lines: list = field(default_factory=list)  # (direction, operation, name, amount)


@dataclass
class FlowSheet:
    title: str
    bank: bool
    month: int | None
    accounts: list = field(default_factory=list)

    def account(self, name):
        return next((account for account in self.accounts if account.name == name), None)


FLOW_HEADINGS = ("Хоз. операция", "Аналитика", "Чистый денежный поток")
FLOW_DIRECTIONS = ("Поступления", "Платежи")


def _flow_sheet(sheet):
    """1C shows the levels of the report by indent: 0 an account, its balances and «Поступления» / «Платежи»,
    2 the operation, 4 who paid or the group of the article."""
    title = sheet.title.strip()
    result = FlowSheet(title=title, bank="безнал" in title.lower(), month=_sheet_month(title))
    account = direction = operation = None
    for row in sheet.iter_rows():
        cell = row[0]
        label = clean_name(str(cell.value)) if cell.value is not None else ""
        if not label or label in FLOW_HEADINGS:
            continue
        amount = number(row[1].value) if len(row) > 1 else ZERO
        indent = int((cell.alignment.indent if cell.alignment else 0) or 0)
        balance = re.match(r"^Остаток на (\d{2}\.\d{2}\.\d{4})", label)
        if indent == 0 and balance:
            if account is None:
                raise ReportError(f"Лист «{title}»: остаток до названия счёта.")
            point = (day(balance.group(1)), amount)
            if account.opening is None and not account.totals:
                account.opening = point
            else:
                account.closing = point
        elif indent == 0 and label in FLOW_DIRECTIONS:
            direction = label
            operation = None
            account.totals[direction] = amount
        elif indent == 0:
            account = FlowAccount(name=label)
            result.accounts.append(account)
            direction = operation = None
        elif indent <= 2:
            operation = label
            account.operations[(direction, operation)] = amount
        else:
            account.lines.append((direction, operation, label, amount))
    if result.month is None:
        opening = next((a.opening[0] for a in result.accounts if a.opening), None)
        if opening is not None and (opening.month, opening.day) != (1, 1):
            result.month = opening.month
    return result


def cash_flow(path):
    """[FlowSheet] of «Денежный поток»: the cash and the bank, for the year and for a month."""
    import openpyxl

    book = openpyxl.load_workbook(path, data_only=True)
    sheets = [_flow_sheet(sheet) for sheet in book.worksheets]
    book.close()
    return sheets


def flow_sheet(sheets, *, bank, month=None):
    return next((sheet for sheet in sheets if sheet.bank == bank and sheet.month == month), None)


def cash_balances(path):
    """[(date, balance)] of the cash desk for the year: the first sheet that is not the bank."""
    sheet = next((sheet for sheet in cash_flow(path) if not sheet.bank and sheet.month is None), None)
    if sheet is None or not sheet.accounts:
        raise ReportError(f"В файле {Path(path).name} нет листа наличных за год.")
    account = sheet.accounts[0]
    return [point for point in (account.opening, account.closing) if point is not None]


@dataclass
class Receipt:
    """One «Приходная накладная» of 1C with its goods."""

    number: int  # «НФУК-000016» → 16, as «Приходная накладная 16» of the breakdown
    number_text: str
    date: date
    supplier: str
    amount: Decimal
    currency: str  # KGS, RUB, USD, KZT
    warehouse: str
    lines: list = field(default_factory=list)  # [(product, quantity, amount)]


RECEIPT = re.compile(r"^Приходная накладная (\d+) от (\d{2}\.\d{2}\.\d{4})")
RECEIPT_HEADINGS = ("Контрагент", "Документ движения", "Номенклатура")
RECEIPT_COLUMNS = ("Дата", "Номер", "Поставщик / Покупатель", "Сумма", "Валюта", "Склад")


def currency_code(sign):
    """The currency of a 1C list by its sign: «₽» roubles, «$» dollars, «₸» tenge, anything else som."""
    text = str(sign or "")
    if "₽" in text or "руб" in text.lower():
        return "RUB"
    if "$" in text:
        return "USD"
    if "₸" in text:
        return "KZT"
    return "KGS"


def receipts(path):
    """[Receipt] from «Приходные накладные»: the list of invoices (first sheet) and the report
    «Контрагент → Документ движения → Номенклатура» with quantity and sum (second sheet).

    Every invoice must be on both sheets with the same date, supplier and sum, or nothing is loaded.
    A row of the list marked «-1» in the first column is not posted in 1C and is left out.
    """
    book = _workbook(path)
    if len(book.sheetnames) < 2:
        raise ReportError(f"В файле {Path(path).name} нужны два листа: список накладных и разбивка по товарам.")
    listed = _sheet_rows(book[book.sheetnames[0]])
    report = _sheet_rows(book[book.sheetnames[1]])
    book.close()
    head = [clean_name(str(value)) if value is not None else "" for value in listed[0]]
    missing = [name for name in RECEIPT_COLUMNS if name not in head]
    if missing:
        raise ReportError(f"В списке приходных накладных нет колонок: {', '.join(missing)}.")
    at = {name: head.index(name) for name in RECEIPT_COLUMNS}
    found = {}
    for row in listed[1:]:
        if str(row[0] if row[0] is not None else "").strip() == "-1" or row[at["Номер"]] in (None, ""):
            continue
        text = clean_name(str(row[at["Номер"]]))
        digits = re.search(r"(\d+)\s*$", text)
        if not digits:
            raise ReportError(f"Приходные накладные: нет номера в строке «{text}».")
        when = row[at["Дата"]]
        receipt = Receipt(
            number=int(digits.group(1)),
            number_text=text,
            date=when.date() if hasattr(when, "date") else day(str(when)),
            supplier=clean_name(str(row[at["Поставщик / Покупатель"]])),
            amount=number(row[at["Сумма"]]),
            currency=currency_code(row[at["Валюта"]]),
            warehouse=clean_name(str(row[at["Склад"]] or "")),
        )
        if receipt.number in found:
            raise ReportError(f"Приходные накладные: номер {text} в списке дважды.")
        found[receipt.number] = receipt
    suppliers = {receipt.supplier for receipt in found.values()}
    names = [clean_name(str(row[0])) if row[0] is not None else "" for row in report]
    supplier = None
    current = None
    dates = {}
    for index, (name, row) in enumerate(zip(names, report, strict=True)):
        if not name or name in RECEIPT_HEADINGS:
            continue
        if name.startswith("Итого"):
            break
        match = RECEIPT.match(name)
        if match:
            key = int(match.group(1))
            if key not in found:
                raise ReportError(f"Приходная накладная {key} есть в разбивке, а в списке её нет.")
            current = found[key]
            dates[key] = (day(match.group(2)), supplier)
            continue
        following = names[index + 1] if index + 1 < len(names) else ""
        if name in suppliers and (RECEIPT.match(following) or current is None):
            supplier = name
            current = None
            continue
        if current is None:
            raise ReportError(f"Приходные накладные: товар «{name}» не под накладной. Нужна разбивка с документами.")
        current.lines.append((name, number(row[1]), number(row[2])))
    problems = []
    for key, receipt in sorted(found.items()):
        total = sum((line[2] for line in receipt.lines), ZERO)
        when, under = dates.get(key, (None, None))
        if not receipt.lines:
            problems.append(f"{receipt.number_text}: в разбивке нет товаров")
        elif total != receipt.amount:
            problems.append(f"{receipt.number_text}: товары на {total}, а в списке {receipt.amount}")
        elif when != receipt.date or under != receipt.supplier:
            problems.append(f"{receipt.number_text}: в разбивке {under} от {when:%d.%m.%Y}, в списке {receipt.supplier} от {receipt.date:%d.%m.%Y}")
    if problems:
        raise ReportError("Приходные накладные: листы не сходятся: " + "; ".join(problems[:10]) + ".")
    return sorted(found.values(), key=lambda receipt: (receipt.date, receipt.number))


def _cell_date(value):
    """A date cell: a date, or text with one («27.01.2025»); None when there is none."""
    if value is None or value == "":
        return None
    if hasattr(value, "date"):
        return value.date()
    match = re.search(r"(\d{1,2})\.(\d{2})\.(\d{4})", str(value))
    return date(int(match.group(3)), int(match.group(2)), int(match.group(1))) if match else None


@dataclass
class BagLine:
    """A line of «Отчёт по мешкам»: sacks that came, their price, the day and the place they went to."""

    supplier: str
    name: str
    quantity: Decimal
    price: Decimal
    amount: Decimal
    date: date | None
    place: str
    row: int


def bag_report(path):
    """[BagLine] of the first sheet of «Отчёт по мешкам»: a supplier's heading in the first column, under it
    numbered lines «№ | Вид мешка | ед. изм. | кол-во | цена | сумма | дата прибытия | место назначения».
    Payment lines (no number) are left out."""
    book = _workbook(path)
    sheet = book[book.sheetnames[0]]
    result = []
    supplier = ""
    for index, row in enumerate(sheet.iter_rows(values_only=True), start=1):
        cells = list(row) + [None] * 8
        first = cells[0]
        if isinstance(first, str) and first.strip() and first.strip() != "№":
            supplier = clean_name(first)
            continue
        if not isinstance(first, (int, float)) or cells[3] in (None, "") or cells[4] in (None, ""):
            continue
        result.append(
            BagLine(
                supplier=supplier,
                name=clean_name(str(cells[1])),
                quantity=number(cells[3]),
                price=number(cells[4]),
                amount=number(cells[5]),
                date=_cell_date(cells[6]),
                place=clean_name(str(cells[7] or "")),
                row=index,
            )
        )
    book.close()
    return result


@dataclass
class Arrival:
    """Wagons of a lot that came to the station: one line of a station sheet of the summary of contracts."""

    product: str  # the heading of its table: «ПШЕНИЦА», «ОТРУБИ»
    lot: str
    shipper: str
    contract: str  # as the station sheet has it
    station: str  # the station the wagons were sent from
    sent: date | None
    arrived: date | None  # the last day named in «Дата прибытия»
    arrived_text: str
    wagons: Decimal
    quantity: Decimal
    price: Decimal
    amount: Decimal
    row: int


SUMMARY_PRODUCTS = ("ПШЕНИЦА", "ОТРУБИ", "ПОДСОЛНУХ")
SENDER = re.compile(r"^Отправитель:\s*(.+)$")


def _arrival_day(value):
    """«11,14.03.2026» → 14.03.2026, «14-15.06.2026» → 15.06.2026, «26,31.12.25-05.01.26.» → 05.01.2026."""
    if value is None or value == "":
        return None, ""
    if hasattr(value, "date"):
        return value.date(), value.strftime("%d.%m.%Y")
    text = str(value).strip()
    found = re.findall(r"(\d{1,2})\.(\d{2})\.(\d{4}|\d{2})(?!\d)", text)
    if not found:
        return None, text
    dd, mm, yy = found[-1]
    year = int(yy) if len(yy) == 4 else 2000 + int(yy)
    return date(year, int(mm), int(dd)), text


@dataclass
class Lot:
    """A lot as the first sheet of the summary has it: under «Отправитель: …», with its station and contract."""

    shipper: str
    station: str
    contract: str  # «111, СПЕЦ.5 от 17.09.2025», «38 от 15.04.2026»


def summary_lots(path):
    """{lot: Lot} of the first sheet of the summary of contracts."""
    book = _workbook(path)
    lots = _lot_info(book)
    book.close()
    return lots


def _lot_info(book):
    lots = {}
    sender = ""
    for row in book[book.sheetnames[0]].iter_rows(values_only=True):
        cells = list(row) + [None] * 4
        first = clean_name(str(cells[0])) if cells[0] is not None else ""
        match = SENDER.match(first)
        if match:
            sender = match.group(1).replace('"', "").replace("ООО ", "").replace("ТОО ", "").strip()
            continue
        lot = cells[1]
        if sender and lot not in (None, "") and str(lot).strip() not in ("пар-тия", "партия"):
            contract = clean_name(str(cells[3])) if isinstance(cells[3], str) else ""
            lots.setdefault(clean_name(str(lot)), Lot(sender, first, contract))
    return lots


def arrivals(path, sheet_name, products):
    """[Arrival] of the tables `products` («ПШЕНИЦА», «ОТРУБИ») of one station sheet of the summary of
    contracts («СВОД»); the other tables of the sheet are not read.

    Under a product heading stand lots: the first line of a lot has its number, shipper and contract,
    every line a group of wagons: sent, arrived, wagons, kilograms, price, sum. The wheat table has the
    price before the kilograms, the bran table after: the price is the smaller number, and kilograms ×
    price must give the sum. A lot without a shipper on this sheet takes the shipper it stands under on
    the first sheet.
    """
    wanted = {name.upper() for name in products}
    book = _workbook(path)
    if sheet_name not in book.sheetnames:
        raise ReportError(f"В своде {Path(path).name} нет листа «{sheet_name}».")
    lots = _lot_info(book)
    rows = list(book[sheet_name].iter_rows(values_only=True))
    book.close()
    result = []
    product = lot = shipper = contract = station = None
    for index, row in enumerate(rows, start=1):
        cells = list(row) + [None] * 14
        heading = clean_name(str(cells[1])).upper() if isinstance(cells[1], str) else ""
        if cells[0] in (None, "") and heading in SUMMARY_PRODUCTS:
            product = heading
            lot = None
            continue
        if product not in wanted or str(cells[0] or "").strip() == "№":
            continue
        if cells[0] not in (None, ""):
            lot = clean_name(str(cells[0]))
            known = lots.get(lot)
            shipper = clean_name(str(cells[1])) if isinstance(cells[1], str) and cells[1].strip() else (known.shipper if known else "")
            contract = next((clean_name(str(value)) for value in cells[9:14] if isinstance(value, str) and value.strip()), "")
            station = clean_name(str(cells[2])) if isinstance(cells[2], str) and cells[2].strip() else (known.station if known else "")
        elif isinstance(cells[2], str) and cells[2].strip():
            station = clean_name(cells[2])
        figures = cells[6:9]
        if lot is None or not all(isinstance(value, (int, float)) for value in figures):
            continue
        if cells[3] in (None, "") and cells[4] in (None, ""):
            continue
        first, second, amount = (number(value) for value in figures)
        quantity, price = (first, second) if first > second else (second, first)
        if abs(quantity * price - amount) > Decimal("0.05"):
            raise ReportError(f"Свод, лист «{sheet_name}», строка {index}: {quantity} × {price} не равно {amount}.")
        if not shipper:
            raise ReportError(f"Свод, лист «{sheet_name}», строка {index}: у партии {lot} не найден отправитель.")
        arrived, text = _arrival_day(cells[4])
        result.append(
            Arrival(
                product=product,
                lot=lot,
                shipper=shipper,
                contract=contract,
                station=station,
                sent=_cell_date(cells[3]),
                arrived=arrived,
                arrived_text=text,
                wagons=number(cells[5]),
                quantity=quantity,
                price=price,
                amount=amount,
                row=index,
            )
        )
    return result


def find(folder, *words, suffix=".csv", without=(), optional=False):
    """The one file of the folder whose name has all the words and none of `without`.
    `optional`: None when there is no such file."""
    folder = Path(folder)
    found = [
        path
        for path in sorted(folder.iterdir())
        if path.is_file()
        and path.suffix.lower() == suffix
        and not path.name.startswith("~$")
        and all(word.lower() in path.name.lower() for word in words)
        and not any(word.lower() in path.name.lower() for word in without)
    ]
    if not found and optional:
        return None
    if not found:
        raise ReportError(f"В папке {folder} нет файла {suffix} со словами: {', '.join(words)}.")
    if len(found) > 1:
        raise ReportError(f"В папке {folder} несколько файлов со словами {', '.join(words)}: {', '.join(p.name for p in found)}.")
    return found[0]
