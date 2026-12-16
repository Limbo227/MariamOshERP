"""Loading 1C reports: reading the files, the rules, and goods of a month spread over invoices."""

from datetime import date
from decimal import Decimal

import pytest

from apps.core.quantities import line_amount
from apps.onec import readers
from apps.onec.allocation import AllocationError, allocate, priced
from apps.onec.rules import classify, load_names, load_rules

D = Decimal


def write(path, text):
    path.write_text(text, encoding="utf-8-sig")
    return path


def test_goods_of_a_month_keep_every_invoice_sum_and_every_product_total():
    invoices = [("a", D("270000")), ("b", D("135000")), ("c", D("2780")), ("d", D("67500"))]
    products = [("Сонун 50 кг", D("300"), D("405000")), ("Отруби кг", D("3500"), D("70280"))]
    spread = allocate(invoices, products)
    for key, amount in invoices:
        assert sum(row[2] for row in spread[key]) == amount
    for name, quantity, _revenue in products:
        assert sum(row[1] for rows in spread.values() for row in rows if row[0] == name) == quantity
    assert all(row[1] > 0 and row[2] > 0 for rows in spread.values() for row in rows)


def test_an_invoice_smaller_than_one_unit_still_gets_a_unit():
    spread = allocate([("big", D("13500")), ("tiny", D("100"))], [("Сонун 50 кг", D("10"), D("13600"))])
    assert spread["tiny"] == [("Сонун 50 кг", 1, D("100"))]
    assert sum(row[1] for row in spread["big"]) == 9


def test_invoices_and_revenue_must_agree():
    with pytest.raises(AllocationError):
        allocate([("a", D("100"))], [("Мука", D("1"), D("90"))])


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
        "05.01.2026;Арып;;Погашение долга;1 500 000,50;От покупателя;\n"
        ";;;;;;\n",
    )
    rows = readers.cash_receipts(path)
    assert len(rows) == 1
    assert rows[0].date == date(2026, 1, 5) and rows[0].amount == D("1500000.50") and rows[0].party == "Арып"


def test_an_unposted_invoice_is_left_out(tmp_path):
    path = write(
        tmp_path / "Расходные накладные.csv",
        "Номер картинки оплаты;Дата;Покупатель / Поставщик;Сумма;% оплаты;Структурная единица\n"
        "2;05.01.2026;Арып;237 300,00;;Склад\n"
        "-1;25.04.2026;Арып;555 000,00;;Склад\n"
        ";11.12.2026;Клиент;20 550,00;100;Склад\n",
    )
    rows = readers.invoices(path)
    assert [(row.customer, row.amount, row.paid_percent) for row in rows] == [
        ("Арып", D("237300.00"), None),
        ("Клиент", D("20550.00"), D("100")),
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
