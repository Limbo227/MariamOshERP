"""Readers for the 1C reports a company exports for a year.

Every reader returns plain rows (dicts and tuples of str, Decimal, date) and knows nothing
about the database. The files are the ones 1C saves from its lists and reports:

    Поступление в кассу      CSV  Дата;Откуда;…;Статья;Сумма;…;Операция;Комментарий
    Расходы из кассы         CSV  Дата;Статья;Сумма;…;Комментарий;Операция;…;Корреспонденция
    Поступления на счёт (QR) CSV  Дата;Откуда;…;Сумма;Валюта;Операция;Статья;Комментарий
    Расходные накладные      CSV  …;Дата;Покупатель / Поставщик;Сумма;…;% оплаты;Структурная единица;…
    Производство             CSV  Дата;Номенклатура (строки «товар, 104 шт»);…;Получатель;…
    Продажи                  XLSX лист на каждый месяц: покупатель, под ним товары с количеством и выручкой
    Движение запасов         XLSX год и месяцы: склад, товар, начало, приход, расход, конец
    Дебиторская задолженность XLSX покупатель: долг на начало, увеличение, уменьшение, на конец
    Денежный поток           XLSX остатки кассы на начало и на конец периода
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


def invoices(path):
    """Расходные накладные. A row marked «-1» in the first column is not posted in 1C and is left out."""
    rows = read_csv(path)
    _require(rows, path, ("Дата", "Покупатель / Поставщик", "Сумма", "% оплаты", "Структурная единица"))
    flag = next(iter(rows[0])) if rows else ""
    result = []
    for row in rows:
        if not row["Дата"].strip() or row.get(flag, "").strip() == "-1":
            continue
        amount = number(row["Сумма"])
        if amount <= 0:
            continue
        percent = row["% оплаты"].strip()
        result.append(
            Invoice(
                line=row["_line"],
                date=day(row["Дата"]),
                customer=clean_name(row["Покупатель / Поставщик"]),
                amount=amount,
                paid_percent=number(percent) if percent else None,
                warehouse=clean_name(row["Структурная единица"]),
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


def sales_by_month(path):
    """{month: {(customer, product): (quantity, revenue)}} from the «Продажи» report.

    A customer row has no unit; the product rows under it do. 1C puts the quantity in one of
    three columns depending on the month, so the first filled one is taken.
    """
    book = _workbook(path)
    result = {}
    for month, sheet in _month_sheets(book, path).items():
        rows = {}
        customer = None
        for row in _sheet_rows(sheet)[2:]:
            name = clean_name(str(row[0])) if row[0] is not None else ""
            if not name or name == "Итого":
                continue
            unit = row[1] if len(row) > 1 else None
            if unit in (None, ""):
                customer = name
                continue
            quantity = next((value for value in row[2:5] if value not in (None, "")), None)
            revenue = row[5] if len(row) > 5 else None
            key = (customer, name)
            old_quantity, old_revenue = rows.get(key, (ZERO, ZERO))
            rows[key] = (old_quantity + number(quantity), old_revenue + number(revenue))
        result[month] = rows
    book.close()
    return result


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


def debtors(path):
    """{customer: (opening, increase, decrease, closing)} from the receivables report."""
    book = _workbook(path)
    sheet = book.worksheets[0]
    result = {}
    for row in _sheet_rows(sheet)[2:]:
        name = clean_name(str(row[0])) if row[0] is not None else ""
        if not name or name == "Итого":
            continue
        cells = (list(row) + [None] * 14)[:14]
        result[name] = (number(cells[1]), number(cells[3]), number(cells[7]), number(cells[13]))
    book.close()
    return result


def cash_balances(path):
    """[(date, balance)] of «Остаток на …» rows of the first sheet of «Денежный поток»."""
    book = _workbook(path)
    result = []
    for row in _sheet_rows(book.worksheets[0]):
        label = str(row[0] or "")
        match = re.match(r"^Остаток на (\d{2}\.\d{2}\.\d{4})", label.strip())
        if match:
            result.append((day(match.group(1)), number(row[1])))
    book.close()
    return result


def find(folder, *words, suffix=".csv"):
    """The one file of the folder whose name has all the words."""
    folder = Path(folder)
    found = [
        path
        for path in sorted(folder.iterdir())
        if path.is_file()
        and path.suffix.lower() == suffix
        and not path.name.startswith("~$")
        and all(word.lower() in path.name.lower() for word in words)
    ]
    if not found:
        raise ReportError(f"В папке {folder} нет файла {suffix} со словами: {', '.join(words)}.")
    if len(found) > 1:
        raise ReportError(f"В папке {folder} несколько файлов со словами {', '.join(words)}: {', '.join(p.name for p in found)}.")
    return found[0]
