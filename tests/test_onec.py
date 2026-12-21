"""Loading 1C reports: reading the files, the rules, and every invoice with its own goods."""

from datetime import date
from decimal import Decimal

import pytest
from django.db.models import Sum

from apps.core.quantities import line_amount
from apps.onec import readers
from apps.onec.allocation import priced
from apps.onec.rules import classify, load_names, load_rules

D = Decimal


def write(path, text):
    path.write_text(text, encoding="utf-8-sig")
    return path


def _sales_book(tmp_path, *, january=None):
    """«Продажи» with documents: a customer, under it its invoices, under each the goods."""
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    head = [("Покупатель",), ("Документ движения",), ("Номенклатура",)]
    year_rows = [
        ("Покупатель А", None, None, 30, None, 41000),
        ("Расходная накладная 6 от 06.01.2026", None, None, 20, None, 27000),
        ("Мука 50 кг", "шт", None, 20, None, 27000),
        ("Расходная накладная 9 от 03.02.2026", None, None, 10, None, 14000),
        ("Мука 50 кг", "шт", None, 4, None, 5600),
        ("Мука 25 кг", "шт", None, 6, None, 8400),
        ("Итого", None, None, 30, None, 41000),
    ]
    sheets = {
        "2026": year_rows,
        "Январь": january or year_rows[:3],
        "Февраль": [year_rows[0], *year_rows[3:6]],
    }
    book.active.title = "2026"
    for title, rows in sheets.items():
        sheet = book[title] if title in book.sheetnames else book.create_sheet(title)
        for row in [*head, *rows]:
            sheet.append(row)
    path = tmp_path / "Продажи.xlsx"
    book.save(path)
    return path


def test_sales_are_read_invoice_by_invoice_with_their_own_goods(tmp_path):
    sales = readers.sales_by_invoice(_sales_book(tmp_path))
    assert sorted(sales) == [6, 9]
    assert (sales[6].date, sales[6].customer, sales[6].lines) == (date(2026, 1, 6), "Покупатель А", [("Мука 50 кг", 20, 27000)])
    assert sales[9].lines == [("Мука 50 кг", 4, 5600), ("Мука 25 кг", 6, 8400)]
    assert sales[9].amount == D("14000")


def test_a_month_sheet_copied_twice_is_refused(tmp_path):
    doubled = [
        ("Покупатель А", None, None, 20, None, 27000),
        ("Расходная накладная 6 от 06.01.2026", None, None, 20, None, 27000),
        ("Мука 50 кг", "шт", None, 20, None, 27000),
        ("Мука 50 кг", "шт", None, 20, None, 27000),
    ]
    with pytest.raises(readers.ReportError, match="накладной 6"):
        readers.sales_by_invoice(_sales_book(tmp_path, january=doubled))


def test_invoices_and_sales_must_agree_on_number_date_customer_and_sum(tmp_path):
    from apps.onec import loader

    sales = readers.sales_by_invoice(_sales_book(tmp_path))
    good = readers.Invoice(1, date(2026, 1, 6), "Покупатель А", D("27000"), None, "Склад", number=6, number_text="НФУК-000006")
    other = readers.Invoice(2, date(2026, 2, 3), "Покупатель А", D("14000"), None, "Склад", number=9, number_text="НФУК-000009")
    assert loader._match_sales([good, other], sales, date(2026, 12, 31)) == {1: sales[6], 2: sales[9]}
    wrong = readers.Invoice(2, date(2026, 2, 3), "Покупатель А", D("15000"), None, "Склад", number=9, number_text="НФУК-000009")
    with pytest.raises(readers.ReportError, match="НФУК-000009"):
        loader._match_sales([good, wrong], sales, date(2026, 12, 31))
    with pytest.raises(readers.ReportError, match="накладная 9"):
        loader._match_sales([good], sales, date(2026, 12, 31))


def test_money_taken_with_a_sale_goes_with_the_invoice_of_its_sum():
    from apps.onec import loader

    invoices = [
        readers.Invoice(1, date(2026, 12, 10), "Покупатель А", D("77500"), None, "Склад", number=924),
        readers.Invoice(2, date(2026, 12, 10), "Покупатель А", D("25000"), D("100"), "Склад", number=922),
    ]
    paid = loader.Money(date(2026, 12, 10), "receive-customer", D("25000"), loader.CASH, None, party="Покупатель А", sale_link=True)
    later = loader.Money(date(2026, 12, 11), "receive-customer", D("5000"), loader.CASH, None, party="Покупатель А", sale_link=True)
    plan = loader.Plan(
        folder=None, until=date(2026, 12, 11), year=2026, names={}, cash_opening=D("0"), cash_closing=None, debtors={},
        decisions=[], money=[paid, later], invoices=invoices, sale_lines={}, outputs=[], wheat_use={}, stock_year=[],
        stock_months={}, scope={}, other_in={}, other_out={},
    )
    loader._link_payments(plan)
    assert (paid.sale_line, later.sale_line) == (2, None)
    assert plan.paid_at_sale == {2: D("25000")}


def _plan_of(invoices, money):
    from apps.onec import loader

    return loader.Plan(
        folder=None, until=date(2026, 12, 31), year=2026, names={}, cash_opening=D("0"), cash_closing=None, debtors={},
        decisions=[], money=money, invoices=invoices, sale_lines={}, outputs=[], wheat_use={}, stock_year=[],
        stock_months={}, scope={}, other_in={}, other_out={},
    )


def test_money_goes_with_a_sale_only_as_far_as_the_1c_invoice_is_paid():
    from apps.onec import loader

    day = date(2026, 5, 4)
    unpaid = readers.Invoice(1, day, "Покупатель А", D("40000"), None, "Склад", number=11)
    paid = readers.Invoice(2, day, "Покупатель А", D("40000"), D("100"), "Склад", number=12)
    on_credit = readers.Invoice(3, date(2026, 6, 8), "Покупатель Б", D("300000"), None, "Склад", number=13)
    part = readers.Invoice(4, day, "Покупатель В", D("1000000"), D("60"), "Склад", number=14)
    cash = loader.Money(day, "receive-customer", D("40000"), loader.CASH, None, party="Покупатель А", sale_link=True)
    debt = loader.Money(date(2026, 6, 8), "receive-customer", D("50000"), loader.CASH, None, party="Покупатель Б", sale_link=True)
    at_till = loader.Money(day, "receive-customer", D("599980"), loader.CASH, None, party="Покупатель В", sale_link=True)
    by_qr = loader.Money(day, "receive-customer", D("400020"), loader.BANK, None, party="Покупатель В", sale_link=True)
    plan = _plan_of([unpaid, paid, on_credit, part], [cash, debt, at_till, by_qr])
    loader._link_payments(plan)
    assert [item.sale_line for item in (cash, debt, at_till, by_qr)] == [2, None, 4, None]
    assert plan.paid_at_sale == {2: D("40000"), 4: D("599980")}
    assert loader.paid_unlike_1c(plan) == []


def test_an_invoice_1c_counts_paid_without_money_that_day_stays_a_debt_marked_to_check():
    from apps.onec import loader

    invoice = readers.Invoice(1, date(2026, 5, 4), "Покупатель А", D("7000"), D("100"), "Склад", number=21, number_text="НФУК-000021")
    other = loader.Money(date(2026, 5, 6), "receive-customer", D("3000"), loader.CASH, None, party="Покупатель А", note="1С: От покупателя")
    later = loader.Money(date(2026, 5, 9), "receive-customer", D("7000"), loader.CASH, None, party="Покупатель А", note="1С: От покупателя")
    again = loader.Money(date(2026, 5, 20), "receive-customer", D("7000"), loader.CASH, None, party="Покупатель А", note="1С: От покупателя")
    plan = _plan_of([invoice], [other, later, again])
    loader._link_payments(plan)
    loader._mark_paid_later(plan)
    assert later.sale_line is None
    assert loader.paid_unlike_1c(plan) == [(invoice, D("0"))]
    assert plan.paid_later == {1: later}
    assert later.note.startswith("1С: От покупателя. Проверить: видимо, оплата накладной НФУК-000021 от 04.05.2026")
    assert (other.note, again.note) == ("1С: От покупателя", "1С: От покупателя")
    note = loader.sale_note(invoice, paid=D("0"), later=later)
    assert "Проверить: в 1С накладная оплачена, а в день продажи денег не было — у нас записана в долг" in note
    assert "09.05.2026 на 7000.00" in note
    assert "ВНИМАНИЕ: в 1 накладных" in loader.summary(plan)


def test_a_sale_paid_as_in_1c_has_no_mark_to_check():
    from apps.onec import loader

    invoice = readers.Invoice(1, date(2026, 5, 4), "Покупатель А", D("7000"), D("100"), "Склад", number=21)
    assert "Проверить" not in loader.sale_note(invoice, paid=D("7000"))
    on_credit = readers.Invoice(2, date(2026, 5, 4), "Покупатель А", D("7000"), None, "Склад", number=22)
    assert "Проверить" not in loader.sale_note(on_credit)


@pytest.mark.parametrize(
    ("quantity", "amount"),
    [(D("37"), D("49950.00")), (D("3"), D("100.00")), (D("1"), D("17.31")), (D("1250"), D("26437.50")), (D("7"), D("0.10"))],
)
def test_priced_lines_add_up_exactly(quantity, amount):
    lines = priced(quantity, amount)
    assert sum(q for q, _p, _a in lines) == quantity
    assert sum(a for _q, _p, a in lines) == amount
    for q, p, a in lines:
        assert p > 0 and line_amount(q, p) == a


def test_cash_lists_are_read_with_their_lines(tmp_path):
    path = write(
        tmp_path / "Поступление-в-кассу.csv",
        "Дата;Откуда;Подотчетник;Статья;Сумма;Операция;Комментарий\n"
        "05.01.2026;Покупатель А;;Погашение долга;1 200 000,50;От покупателя;\n"
        ";;;;;;\n",
    )
    rows = readers.cash_receipts(path)
    assert len(rows) == 1
    assert rows[0].date == date(2026, 1, 5) and rows[0].amount == D("1200000.50") and rows[0].party == "Покупатель А"


def test_an_unposted_invoice_is_left_out(tmp_path):
    path = write(
        tmp_path / "Расходные накладные.csv",
        "Номер картинки оплаты;Дата;Номер;Покупатель / Поставщик;Сумма;% оплаты;Структурная единица\n"
        "2;05.01.2026;НФУК-000002;Покупатель А;111 100,00;;Склад\n"
        "-1;25.04.2026;НФУК-000300;Покупатель А;222 000,00;;Склад\n"
        ";11.12.2026;НФУК-000040;Покупатель Б;33 300,00;100;Склад\n",
    )
    rows = readers.invoices(path)
    assert [(row.number, row.customer, row.amount, row.paid_percent) for row in rows] == [
        (2, "Покупатель А", D("111100.00"), None),
        (40, "Покупатель Б", D("33300.00"), D("100")),
    ]


def test_rules_first_match_wins_and_take_the_1c_name(tmp_path):
    rules = load_rules(
        write(
            tmp_path / "правила.csv",
            "№;Где;Операция 1С;Статья 1С;От кого 1С;Комментарий содержит;Дата;Сумма;Наша операция;Статья;Контрагент;Проверить;Пояснение\n"
            "1;расход;;Прочее;;бензин|солярка;;;expense;FUEL;;;\n"
            "2;расход;;Прочее;;;;;expense;OTHER;;да;Не понять\n"
            "3;приход;От покупателя;;;;;;receive-customer;;=Откуда;;\n",
        )
    )
    names = load_names(write(tmp_path / "контрагенты.csv", "Имя в 1С;Наше имя;Роль\nКлиент;Клиент (розница);покупатель\n"))
    rows = [
        readers.CashRow("расход", 2, date(2026, 3, 2), D("1000"), "На расходы", "Прочее", comment="Солярка Адилет"),
        readers.CashRow("расход", 3, date(2026, 3, 2), D("500"), "На расходы", "Прочее", comment="?"),
        readers.CashRow("приход", 2, date(2026, 3, 2), D("900"), "От покупателя", "Оплата", party="Клиент"),
    ]
    first, second, third = classify(rows, rules, names)
    assert (first.operation, first.article, first.check) == ("expense", "FUEL", False)
    assert (second.article, second.check) == ("OTHER", True)
    assert (third.operation, third.party) == ("receive-customer", "Клиент (розница)")


def test_stock_report_reads_three_levels_and_rebuilds_a_month_that_repeats_the_year(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    year = book.active
    year.title = "за год"

    def fill(sheet, rows):
        for row in [("Склад", None, None, None, "Расход", "Конец"), ("x",), ("y",), *rows]:
            sheet.append(row)

    year_rows = [
        ("Склад Готовой Продукции", 10, 100, None, 90, 20),
        ("Склад Готовой Продукции", 10, 100, None, 90, 20),
        ("Мука 50 кг", 10, 100, None, 90, 20),
        ("Склад Сырья и Материалов", None, 5, None, 5, None),
        ("Мешок 50кг", None, 5, None, 5, None),
    ]
    fill(year, year_rows)
    fill(book.create_sheet("Январь"), year_rows)
    fill(
        book.create_sheet("Февраль"),
        [
            ("Склад Готовой Продукции", 15, 60, None, 55, 20),
            ("Склад Готовой Продукции", 15, 60, None, 55, 20),
            ("Мука 50 кг", 15, 60, None, 55, 20),
        ],
    )
    path = tmp_path / "Движение.xlsx"
    book.save(path)
    months, totals = readers.stock_movement(path)
    assert [(row.warehouse, row.product) for row in totals] == [("Склад Готовой Продукции", "Мука 50 кг")]
    january = months[1][0]
    assert (january.opening, january.incoming, january.outgoing, january.closing) == (10, 40, 35, 15)


def _debt_book(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    year = book.active
    year.title = "Дебитор-Клиенты"
    for row in [
        ("Контрагент", None, None, "Увеличение долга", None, None, None, "Уменьшение долга", None, None, None, "Продажа покупателю", None, None),
        (None, None, None, "Сумма", None, "Сумма", None, "Сумма", None, "Сумма", None, "Сумма", None, "Итого"),
        ("Покупатель А", 100, None, 50, None, 50, None, 30, None, 30, None, None, None, 120),
        ("Покупатель Б", None, None, 10, None, 10, None, 10, None, 10, None, None, None, None),
        ("Итого", 100, None, None, None, 60, None, None, None, 40, None, None, None, 120),
    ]:
        year.append(row)
    other = book.create_sheet("Дебитор-Прочее")
    for row in [
        ("Контрагент", None, None, "Увеличение долга", None, None, None, "Уменьшение долга", None, None, None, "11.12.2026"),
        (None, None, None, "Сумма", None, "Сумма", None, "Сумма", None, "Сумма", None, "Итого"),
        ("Соседи", -40, None, 15, None, 15, None, 25, None, 25, None, -50),
    ]:
        other.append(row)
    month = book.create_sheet("Дебитор-Клиенты-Декабрь")
    for row in [
        ("Контрагент", None, None, "Увеличение долга", None, None, None, "Уменьшение долга", None, None, None, "11.12.2026"),
        (None, None, None, "Сумма", None, "Сумма", None, "Сумма", None, "Сумма", None, "Итого"),
        ("Покупатель А", 110, None, 20, None, 20, None, 10, None, 10, None, 120),
    ]:
        month.append(row)
    month_other = book.create_sheet("Дебитор-Прочее-Декабрь")
    for row in [("Контрагент", None, None, "11.12.2026"), (None, None, None, "Итого"), ("Соседи", -50, None, -50)]:
        month_other.append(row)
    path = tmp_path / "Дебитор.xlsx"
    book.save(path)
    return path


def test_receivables_are_read_by_their_headings_from_every_sheet(tmp_path):
    sheets = readers.debt_sheets(_debt_book(tmp_path))
    assert set(sheets) == {("клиенты", None), ("прочее", None), ("клиенты", 12), ("прочее", 12)}
    first = sheets[("клиенты", None)]["Покупатель А"]
    assert (first.opening, first.increase, first.decrease, first.closing) == (100, 50, 30, 120)
    neighbours = sheets[("прочее", None)]["Соседи"]
    assert (neighbours.opening, neighbours.increase, neighbours.decrease, neighbours.closing) == (-40, 15, 25, -50)
    assert sheets[("прочее", 12)]["Соседи"].closing == -50
    assert sheets[("клиенты", 12)]["Покупатель А"].opening == 110
    assert "Итого" not in sheets[("клиенты", None)]


def _flow_book(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    from openpyxl.styles import Alignment

    book = openpyxl.Workbook()

    def fill(sheet, rows):
        for label, amount, indent in rows:
            sheet.append((label, amount))
            sheet.cell(sheet.max_row, 1).alignment = Alignment(indent=indent)

    cash = book.active
    cash.title = "Наличные"
    fill(
        cash,
        [
            ("Хоз. операция", "Сумма", 0),
            ("Основная касса", None, 0),
            ("Остаток на 01.01.2026", 1000, 0),
            ("Поступления", 700, 0),
            ("От покупателя", 500, 2),
            ("Покупатель А", 500, 4),
            ("Прочие расчеты", 200, 2),
            ("Соседи", 200, 4),
            ("Платежи", 900, 0),
            ("На расходы", 600, 2),
            ("Производственные расходы", 600, 4),
            ("Взнос наличными в банк", 300, 2),
            ("Счёт 1", 300, 4),
            ("Остаток на 11.12.2026", 800, 0),
            ("Чистый денежный поток", -200, 0),
        ],
    )
    bank = book.create_sheet("БезНал(QR и Взносы)")
    fill(
        bank,
        [
            ("Счёт 1", None, 0),
            ("Остаток на 01.12.2026", 50, 0),
            ("Поступления", 80, 0),
            ("Взнос наличными в банк", 30, 2),
            ("Основная касса", 30, 4),
            ("От покупателя", 50, 2),
            ("Клиент", 50, 4),
            ("Остаток на 11.12.2026", 130, 0),
        ],
    )
    path = tmp_path / "Денежный.xlsx"
    book.save(path)
    return path


def test_cash_flow_is_read_by_indent_and_a_month_is_found_by_its_opening_day(tmp_path):
    path = _flow_book(tmp_path)
    sheets = readers.cash_flow(path)
    year = readers.flow_sheet(sheets, bank=False)
    account = year.accounts[0]
    assert account.name == "Основная касса"
    assert account.opening == (date(2026, 1, 1), 1000) and account.closing == (date(2026, 12, 11), 800)
    assert account.totals == {"Поступления": 700, "Платежи": 900}
    assert account.operations[("Платежи", "Взнос наличными в банк")] == 300
    assert ("Поступления", "Прочие расчеты", "Соседи", 200) in account.lines
    december = readers.flow_sheet(sheets, bank=True, month=12)
    assert december is not None and december.accounts[0].operations[("Поступления", "От покупателя")] == 50
    assert readers.cash_balances(path) == [(date(2026, 1, 1), 1000), (date(2026, 12, 11), 800)]


def test_an_expense_keeps_its_counterparty_as_text_and_a_rule_can_add_to_the_note(tmp_path):
    from apps.onec import loader

    rules = load_rules(
        write(
            tmp_path / "правила.csv",
            "№;Где;Операция 1С;Статья 1С;От кого 1С;Комментарий содержит;Дата;Сумма;Наша операция;Статья;Контрагент;Проверить;Пояснение;В документ\n"
            "1;расход;Взнос наличными в банк;;;;05.03.2026;700;deposit-to-bank;;;;;Внесено через QR\n"
            "2;расход;Взнос наличными в банк;;;кюар;;;qr-via-cash;;;;;\n"
            "3;расход;;Резерв;;;;;expense;OTHER;Хранитель;;;\n",
        )
    )
    rows = [
        readers.CashRow("расход", 2, date(2026, 3, 5), D("700"), "Взнос наличными в банк", "", comment="кюар"),
        readers.CashRow("расход", 3, date(2026, 3, 5), D("400"), "На расходы", "Резерв", comment="за 1 сорт"),
    ]
    decisions = classify(rows, rules, {})
    plan = loader.Plan(
        folder=tmp_path, until=date(2026, 3, 31), year=2026, names={}, cash_opening=D("2000"), cash_closing=None,
        debtors={}, decisions=decisions, money=[], invoices=[], sale_lines={}, outputs=[], wheat_use={},
        stock_year=[], stock_months={}, scope={}, other_in={}, other_out={},
    )
    loader._money(plan)
    deposit, expense = plan.money
    assert deposit.operation == "deposit-to-bank" and deposit.note.endswith("Внесено через QR")
    assert (expense.party, expense.counterparty, expense.article) == ("", "Хранитель", "OTHER")
    assert loader.cash_by_day(plan) == {date(2026, 3, 5): D("900")}


def _copied_book(tmp_path, *blocks, name="Не распределенные продажи.xlsx"):
    """Invoices copied from 1C by hand: the number, the heading, the lines."""
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    sheet = book.active
    for number, lines in blocks:
        sheet.append((None, None, None, None, number))
        sheet.append((None, None, None, None, "N", "Номенклатура", "Прослеживаемый товар", "Количество", "Ед.", "Цена", "Сумма"))
        for index, (product, quantity, price, amount) in enumerate(lines, 1):
            sheet.append((None, None, None, None, index, product, "Нет", quantity, "шт", price, amount))
    path = tmp_path / name
    book.save(path)
    return path


def test_copied_invoices_keep_one_product_at_two_prices_and_a_repeat_once(tmp_path):
    nine = ("НФУК-000009", [("Мука 50 кг", 3, 1400, 4200), ("Мука 25 кг", 6, 1400, 8400), ("Мука 50 кг", 1, 1400, 1400)])
    six = ("НФУК-000006", [("Мука 50 кг", 19, 1350, 25650), ("Мука 50 кг", 1, 1350, 1350)])
    lines, repeated = readers.copied_invoices(_copied_book(tmp_path, six, nine, six))
    assert sorted(lines) == [6, 9]
    assert lines[6] == [("Мука 50 кг", D("19"), D("1350"), D("25650")), ("Мука 50 кг", D("1"), D("1350"), D("1350"))]
    assert repeated == ["НФУК-000006"]


def test_copied_invoices_refuse_a_wrong_line_and_a_repeat_with_other_lines(tmp_path):
    wrong = ("НФУК-000006", [("Мука 50 кг", 20, 1350, 27001)])
    with pytest.raises(readers.ReportError, match="20 × 1350 не равно 27001"):
        readers.copied_invoices(_copied_book(tmp_path, wrong))
    first = ("НФУК-000006", [("Мука 50 кг", 20, 1350, 27000)])
    other = ("НФУК-000006", [("Мука 50 кг", 10, 1350, 13500)])
    with pytest.raises(readers.ReportError, match="дважды, и строки разные"):
        readers.copied_invoices(_copied_book(tmp_path, first, other))


def test_copied_invoices_must_agree_with_sales_product_by_product(tmp_path):
    from apps.onec import loader

    sales = readers.sales_by_invoice(_sales_book(tmp_path))
    good = ("НФУК-000006", [("Мука 50 кг", 19, 1350, 25650), ("Мука 50 кг", 1, 1350, 1350)])
    lines, _repeated = loader._copied(_copied_book(tmp_path, good), sales)
    assert len(lines[6]) == 2
    short = ("НФУК-000006", [("Мука 50 кг", 19, 1350, 25650)])
    with pytest.raises(readers.ReportError, match="накладная 6 от 06.01.2026, «Мука 50 кг»"):
        loader._copied(_copied_book(tmp_path, short), sales)


def test_the_sales_report_is_told_apart_from_the_copied_invoices(tmp_path):
    (tmp_path / "Продажи-2026.xlsx").write_bytes(b"")
    (tmp_path / "Не распределенные Клиенты Продажи.xlsx").write_bytes(b"")
    assert readers.find(tmp_path, "Продажи", suffix=".xlsx", without=("распредел",)).name == "Продажи-2026.xlsx"
    assert readers.find(tmp_path, "Нет такого", suffix=".xlsx", optional=True) is None


def test_an_average_price_is_said_in_the_sale_comment():
    from apps.onec import loader

    invoice = readers.Invoice(1, date(2026, 1, 5), "Покупатель А", D("4000"), D("100"), "Склад", number=31, number_text="НФУК-000031")
    note = loader.sale_note(invoice, averaged=[("Мука 50 кг", D("3"), D("4000"), D("1333.3333"))], paid=D("4000"))
    assert note == (
        "1С: расходная накладная НФУК-000031, оплачено 100%. «Мука 50 кг»: в 1С 3 на 4000.00, цена 1333.3333 — "
        "средняя (в накладной 1С, видимо, несколько цен), количество и сумма как в 1С"
    )


# ---------- goods coming in ----------


def _receipts_book(tmp_path, *, bran_sum=2600):
    """«Приходные накладные»: the list of invoices and the breakdown by supplier, invoice and goods."""
    from datetime import datetime

    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    listed = book.active
    listed.title = "Приходные"
    listed.append((None, "Дата", "Номер", "Поставщик / Покупатель", "Сумма", "Валюта", "Склад"))
    listed.append((None, datetime(2026, 3, 5, 10, 0), "ПН-000002", "Поставщик Б", 50000, "₽", "Склад сырья"))
    listed.append((None, datetime(2026, 3, 6, 11, 0), "ПН-000003", "Поставщик В", 2600, "c̱", "Склад сырья"))
    listed.append((None, datetime(2026, 3, 7, 12, 0), "ПН-000004", "Поставщик Г", 300, "c̱", "Склад сырья"))
    listed.append(("-1", datetime(2026, 3, 8, 12, 0), "ПН-000005", "Поставщик В", 100, "c̱", "Склад сырья"))
    breakdown = book.create_sheet("Приходные Разбивка")
    for row in [
        ("Контрагент",),
        ("Документ движения",),
        ("Номенклатура",),
        ("Поставщик Б", 50000, 50000),
        ("Приходная накладная 2 от 05.03.2026", 50000, 50000),
        ("Пшеница кг", 50000, 50000),
        ("Поставщик В", 100, 2600),
        ("Приходная накладная 3 от 06.03.2026", 100, 2600),
        ("Мешок Алтын 50кг", 100, bran_sum),
        ("Поставщик Г", 300, 300),
        ("Приходная накладная 4 от 07.03.2026", 300, 300),
        ("Пшеница кг", 300, 300),
        ("Итого", 50400, 52900),
    ]:
        breakdown.append(row)
    path = tmp_path / "Приходные накладные.xlsx"
    book.save(path)
    return path


def test_receipts_are_read_from_the_list_and_its_breakdown(tmp_path):
    found = readers.receipts(_receipts_book(tmp_path))
    assert [(r.number, r.number_text, r.date, r.supplier, r.currency) for r in found] == [
        (2, "ПН-000002", date(2026, 3, 5), "Поставщик Б", "RUB"),
        (3, "ПН-000003", date(2026, 3, 6), "Поставщик В", "KGS"),
        (4, "ПН-000004", date(2026, 3, 7), "Поставщик Г", "KGS"),
    ]
    assert found[1].lines == [("Мешок Алтын 50кг", D("100"), D("2600"))]


def test_receipts_whose_sheets_disagree_are_refused(tmp_path):
    with pytest.raises(readers.ReportError, match="ПН-000003: товары на 2500, а в списке 2600"):
        readers.receipts(_receipts_book(tmp_path, bran_sum=2500))


def _bags_book(tmp_path):
    from datetime import datetime

    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "СВОД"
    for row in [
        ("ПОСТАВЩИК В, ГОРОД",),
        ("№", "Вид мешка", "ед. изм.", "кол-во", "цена", "сумма", "дата прибытия", "место назначения"),
        (1, "Алтын 1 сорт 50", "шт", 40, 23, 920, datetime(2026, 3, 6), "Склад"),
        (2, "Алтын 1 сорт 50", "шт", 60, 26, 1560, datetime(2026, 3, 6), "Склад"),
        (3, "Бирюза 1 сорт 50", "шт", 100, 30, 3000, "06.03.2025", "Склад"),
        (None, "оплата", None, None, None, 5480),
    ]:
        sheet.append(row)
    path = tmp_path / "Отчет по мешкам.xlsx"
    book.save(path)
    return path


def test_the_bag_report_reads_numbered_lines_under_their_supplier(tmp_path):
    lines = readers.bag_report(_bags_book(tmp_path))
    assert [(line.supplier, line.name, line.quantity, line.price, line.date) for line in lines] == [
        ("ПОСТАВЩИК В, ГОРОД", "Алтын 1 сорт 50", D("40"), D("23"), date(2026, 3, 6)),
        ("ПОСТАВЩИК В, ГОРОД", "Алтын 1 сорт 50", D("60"), D("26"), date(2026, 3, 6)),
        ("ПОСТАВЩИК В, ГОРОД", "Бирюза 1 сорт 50", D("100"), D("30"), date(2025, 3, 6)),
    ]


def test_sacks_take_their_price_from_the_bag_report(tmp_path):
    from apps.onec import loader

    bags = readers.bag_report(_bags_book(tmp_path))
    receipt = readers.Receipt(3, "ПН-000003", date(2026, 3, 6), "Поставщик В", D("2600"), "KGS", "Склад")
    found, remark, unlike = loader._bag_lines(bags, receipt, "1/C Мешок Алтын 50кг", D("100"), D("2600"))
    assert found == [(D("40"), D("23")), (D("60"), D("26"))]
    assert unlike and remark.endswith("(в 1С 26)")
    found, remark, unlike = loader._bag_lines(bags, receipt, "1/C Мешок Бирюза 50кг", D("100"), D("3000"))
    assert found == [(D("100"), D("30"))] and not unlike
    assert "от 06.03.2025" in remark
    found, remark, unlike = loader._bag_lines(bags, receipt, "1/C Мешок Алтын 50кг", D("70"), D("1610"))
    assert found is None and unlike and "строки нет — цена как в 1С" in remark


def _summary_book(tmp_path):
    from datetime import datetime

    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    main = book.active
    main.title = "Договоры"
    main.append(('Отправитель: ООО "ПОСТАВЩИК Р"',))
    main.append((None, "12-П"))
    station = book.create_sheet("СТАНЦИЯ")
    for row in [
        (None, "ПШЕНИЦА"),
        ("№", "Отправитель", None, "Отправлено", "Дата прибытия", "Вагонов", "Цена", "Кг", "Сумма", "Контракт"),
        ("12-П", None, None, datetime(2026, 3, 1), "11,14.03.2026", 5, 13, 70000, 910000, "К-1"),
        (None, None, None, datetime(2026, 3, 9), "20.03.2026", 2, 13, 28000, 364000),
        ("15-П", "ПОСТАВЩИК С", None, datetime(2026, 3, 25), None, 1, 14, 14000, 196000, "К-2"),
        (None, "ОТРУБИ"),
        ("5-О", "ПОСТАВЩИК Т", None, datetime(2026, 3, 2), "07.03.2026", 1, 60000, 9.1, 546000, "К-3"),
    ]:
        station.append(row)
    path = tmp_path / "СВОД по договорам.xlsx"
    book.save(path)
    return path


def test_arrivals_of_the_summary_are_read_with_the_last_day_and_the_shipper_of_the_lot(tmp_path):
    rows = readers.arrivals(_summary_book(tmp_path), "СТАНЦИЯ", ["ПШЕНИЦА", "ОТРУБИ"])
    assert [(r.product, r.lot, r.shipper, r.contract, r.arrived, r.quantity, r.price) for r in rows] == [
        ("ПШЕНИЦА", "12-П", "ПОСТАВЩИК Р", "К-1", date(2026, 3, 14), D("70000"), D("13")),
        ("ПШЕНИЦА", "12-П", "ПОСТАВЩИК Р", "К-1", date(2026, 3, 20), D("28000"), D("13")),
        ("ПШЕНИЦА", "15-П", "ПОСТАВЩИК С", "К-2", None, D("14000"), D("14")),
        ("ОТРУБИ", "5-О", "ПОСТАВЩИК Т", "К-3", date(2026, 3, 7), D("60000"), D("9.1")),
    ]
    assert [r.product for r in readers.arrivals(_summary_book(tmp_path), "СТАНЦИЯ", ["ОТРУБИ"])] == ["ОТРУБИ"]


def _receipts_folder(tmp_path):
    _receipts_book(tmp_path)
    _bags_book(tmp_path)
    _summary_book(tmp_path)
    write(
        tmp_path / "приходы-1с.csv",
        "Поставщик 1С;Как грузить;Пояснение\n"
        "Поставщик Б;по своду;в 1С цена условная\n"
        "Поставщик В;по отчёту по мешкам;\n"
        "Поставщик Г;без цены;местная пшеница\n",
    )
    write(tmp_path / "свод-1с.csv", "Лист свода;Таблица;Товар;Валюта\nСТАНЦИЯ;ПШЕНИЦА;Пшеница кг;RUB\n")
    write(tmp_path / "контрагенты-1с.csv", "Имя в 1С;Наше имя;Роль\nПОСТАВЩИК Р;Поставщик Р;поставщик\n")
    return tmp_path


def test_receipts_are_loaded_the_way_each_supplier_is_told(tmp_path):
    from apps.onec import loader

    folder = _receipts_folder(tmp_path)
    plan = _plan_of([], [])
    plan.folder, plan.names = folder, load_names(folder / "контрагенты-1с.csv")
    loader._purchases(plan)
    got = [(p.date, p.supplier, p.currency, p.lines, p.source, p.priced) for p in plan.purchases]
    assert got == [
        (date(2026, 3, 6), "Поставщик В", "KGS", [("Мешок Алтын 50кг", D("40"), D("23")), ("Мешок Алтын 50кг", D("60"), D("26"))], "1С", True),
        (date(2026, 3, 7), "Поставщик Г", "KGS", [("Пшеница кг", D("300"), None)], "1С", False),
        (date(2026, 3, 14), "Поставщик Р", "RUB", [("Пшеница кг", D("70000"), D("13"))], "свод", True),
        (date(2026, 3, 20), "Поставщик Р", "RUB", [("Пшеница кг", D("28000"), D("13"))], "свод", True),
    ]
    assert plan.purchases[1].note == "1С: приходная ПН-000004 от 07.03.2026, Поставщик Г, 300 сом. Только товар, без цены и долга: местная пшеница"
    assert "партия 12-П: ПОСТАВЩИК Р, контракт К-1" in plan.purchases[2].note
    assert plan.received_1c[(3, "Пшеница кг")] == D("50300")
    assert plan.from_summary == {"Пшеница кг"}
    assert plan.shift == {"Пшеница кг": {3: D("98000") - D("50000")}}
    assert any("партия 15-П" in text and "даты прибытия нет" in text for text in plan.receipt_notes)
    assert {"is_supplier"} <= plan.party_roles()["Поставщик Р"]
    assert "Поставщик Г" not in plan.party_roles()


def test_a_line_of_the_summary_can_be_loaded_with_other_kilograms(tmp_path):
    from apps.onec import loader

    folder = _receipts_folder(tmp_path)
    write(folder / "поправки-свода.csv", "Лист свода;Партия;Кг в своде;Кг;Пояснение\nСТАНЦИЯ;12-П;28000;28010;вес как в 1С\n")
    plan = _plan_of([], [])
    plan.folder, plan.names = folder, load_names(folder / "контрагенты-1с.csv")
    loader._purchases(plan)
    assert plan.purchases[-1].lines == [("Пшеница кг", D("28010"), D("13"))]
    assert "28 010 кг по 13 ₽ = 364 130 ₽; в своде 28 000 кг — вес как в 1С" in plan.purchases[-1].note
    assert plan.shift == {"Пшеница кг": {3: D("98010") - D("50000")}}
    write(folder / "поправки-свода.csv", "Лист свода;Партия;Кг в своде;Кг;Пояснение\nСТАНЦИЯ;12-П;27000;28010;\n")
    plan = _plan_of([], [])
    plan.folder, plan.names = folder, load_names(folder / "контрагенты-1с.csv")
    with pytest.raises(readers.ReportError, match="партия 12-П, строк с 27 000 кг 0, а нужна одна"):
        loader._purchases(plan)


def test_goods_in_no_report_are_loaded_from_the_hand_written_file(tmp_path):
    from apps.onec import loader

    folder = _receipts_folder(tmp_path)
    write(
        folder / "приходы-вручную.csv",
        "Дата;Поставщик;Товар;Количество;Цена;Валюта;Пояснение\n"
        "21.03.2026;Склад Х;Пшеница кг;1000;;;Проверить: документа нет\n"
        "22.03.2026;ПОСТАВЩИК Р;Пшеница кг;500;12;RUB;\n",
    )
    plan = _plan_of([], [])
    plan.folder, plan.names = folder, load_names(folder / "контрагенты-1с.csv")
    loader._purchases(plan)
    by_hand = [p for p in plan.purchases if p.source == "вручную"]
    assert [(p.date, p.supplier, p.currency, p.lines, p.priced) for p in by_hand] == [
        (date(2026, 3, 21), "Склад Х", "KGS", [("Пшеница кг", D("1000"), None)], False),
        (date(2026, 3, 22), "Поставщик Р", "RUB", [("Пшеница кг", D("500"), D("12"))], True),
    ]
    assert by_hand[0].note == (
        "Приход не по приходной 1С и не по своду: Склад Х, «Пшеница кг» 1 000 — только товар, без цены и долга. Проверить: документа нет"
    )
    assert plan.shift == {"Пшеница кг": {3: D("98000") + D("1500") - D("50000")}}


def test_an_unknown_way_to_load_receipts_is_refused(tmp_path):
    from apps.onec import loader

    path = write(tmp_path / "приходы-1с.csv", "Поставщик 1С;Как грузить;Пояснение\nПоставщик Б;как-нибудь;\n")
    with pytest.raises(readers.ReportError, match="«как-нибудь» — можно: как в 1С"):
        loader.load_receipt_rules(path)


@pytest.mark.django_db
def test_a_purchase_is_posted_with_its_receipt_and_goods_only_without_a_debt():
    from apps.finance.models import OpenItem
    from apps.inventory.models import StockMove
    from apps.onec import loader
    from apps.onec.post import Loader
    from apps.procurement.models import PurchaseOrder

    plan = _plan_of([], [])
    plan.scope = {"Пшеница кг": "Склад сырья", "Мешок Алтын 50кг": "Склад сырья"}
    plan.purchases = [
        loader.Purchase(date(2026, 3, 5), "Поставщик Р", "RUB", [("Пшеница кг", D("50000"), D("13"))], "Свод: партия 12-П", "свод"),
        loader.Purchase(date(2026, 3, 6), "Поставщик Г", "KGS", [("Мешок Алтын 50кг", D("100"), None)], "Только товар", "1С", priced=False),
    ]
    posting = Loader(plan, log=lambda text: None)
    posting.setup()
    posting.purchases(3)
    order = PurchaseOrder.objects.get()
    assert (order.supplier.name, order.currency, order.document.note) == ("Поставщик Р", "RUB", "Свод: партия 12-П")
    debt = OpenItem.objects.get(lane=OpenItem.Lane.PAYABLE)
    assert (debt.side, debt.currency, debt.amount, debt.party.name) == (OpenItem.Side.WE_OWE, "RUB", D("650000"), "Поставщик Р")
    stock = {row["product__name"]: row["qty"] for row in StockMove.objects.values("product__name").annotate(qty=Sum("qty_delta"))}
    assert stock == {"Пшеница кг": D("50000"), "Мешок Алтын 50кг": D("100")}
    assert dict(posting.posted) == {"Закупка и приёмка": 1, "Приход товара без цены": 1}
