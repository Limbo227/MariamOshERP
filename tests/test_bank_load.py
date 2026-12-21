"""Пробная загрузка выписок банка: правила, обмены и свои переводы, сверка с тем, что уже есть из 1С."""

from datetime import date
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import call_command
from django.db.models import Sum

from apps.core.models import Document, Organization, Party
from apps.core.services import record_opening
from apps.finance.models import (
    CashOperation,
    ExpenseCategory,
    MoneyAccount,
    MoneyDocument,
    MoneyMove,
)
from apps.finance.queries import money_balance
from apps.finance.services import record_money
from apps.onec import bank

D = Decimal
US = 'ОсОО "Ромашка"'
US_INN = "01111111111111"
ALPHA_KGS, ALPHA_USD, BETA_KGS = "1001", "1002", "2001"

ACCOUNTS = """Банк;Валюта;Счёт в программе;Остаток на начало;Дата остатка
Альфа;KGS;Альфа, сом;1000;01.01.2026
Альфа;USD;Альфа, доллар;0;01.01.2026
Бета;KGS;Бета, сом;0;01.01.2026
"""

RULES = """№;Счёт;Направление;Кто содержит;Назначение содержит;Дата;Сумма;Операция;Статья;Контрагент;Проверить;Пояснение
1;Альфа, сом;расход;;;01.03.2026-31.03.2026;777;expense;OTHER;;да;за март
2;;расход;;комисси;;;expense;BANK;;;
3;;приход;;возмещение qr;;;qr;;;;
4;;приход;;пополнение счета от;;;deposit-to-bank;;;;
5;;расход;поставщик;;;;pay-supplier;;=Банк;;
6;;приход;;за товар;;;receive-customer;;Покупатель;;
"""


def doc(
    day,
    amount,
    payer_account,
    payer,
    receiver_account,
    receiver,
    purpose,
    number="1",
    payer_inn="",
    receiver_inn="",
):
    return {
        "Номер": number,
        "Дата": day,
        "Сумма": f"{amount}",
        "ПлательщикСчет": payer_account,
        "Плательщик": payer,
        "ПлательщикИНН": payer_inn,
        "ПолучательСчет": receiver_account,
        "Получатель": receiver,
        "ПолучательИНН": receiver_inn,
        "НазначениеПлатежа": purpose,
    }


def exchange(own, docs, *, opening="0", start="01.01.2026", end="31.03.2026", total_in=None):
    head = [
        "1CClientBankExchange",
        "ВерсияФормата=1.02",
        "Кодировка=Windows",
        f"ДатаНачала={start}",
        f"ДатаКонца={end}",
    ]
    head += [f"РасчСчет={own}", "СекцияРасчСчет", f"НачальныйОстаток={opening}"]
    if total_in is not None:
        head.append(f"ВсегоПоступило={total_in}")
    head.append("КонецРасчСчет")
    body = []
    for fields in docs:
        body.append("СекцияДокумент=Платежное поручение")
        body += [f"{key}={value}" for key, value in fields.items()]
        body.append("КонецДокумента")
    return "\r\n".join(head + body + ["КонецФайла", ""]).encode("cp1251")


def folder_with(tmp_path, files, rules=RULES):
    (tmp_path / "счета-банка.csv").write_text(ACCOUNTS, encoding="utf-8-sig")
    (tmp_path / "правила-банка.csv").write_text(rules, encoding="utf-8-sig")
    for (folder, name), raw in files.items():
        (tmp_path / folder).mkdir(exist_ok=True)
        (tmp_path / folder / name).write_bytes(raw)
    return tmp_path


def lines_of(plan, account):
    return [line for line in plan.lines if line.account.name == account]


def test_rules_give_the_operation_the_article_and_the_party(tmp_path):
    raw = exchange(
        ALPHA_KGS,
        [
            doc(
                "10.02.2026",
                "150.00",
                ALPHA_KGS,
                US,
                "9001",
                "Банк Альфа",
                "Комиссия за перевод",
                "1",
            ),
            doc(
                "11.02.2026",
                "40000.00",
                ALPHA_KGS,
                US,
                "9002",
                "ОсОО  Поставщик  Зерна",
                "Оплата за пшеницу",
                "2",
            ),
            doc(
                "12.02.2026", "777.00", ALPHA_KGS, US, "9003", "ИП Кто-то", "Непонятный платёж", "3"
            ),
            doc(
                "12.03.2026", "777.00", ALPHA_KGS, US, "9003", "ИП Кто-то", "Непонятный платёж", "4"
            ),
        ],
        opening="50000",
    )
    plan = bank.read(
        folder_with(tmp_path, {("Альфа-Сом", "a.txt"): raw}), date(2026, 3, 31), with_books=False
    )
    fee, supplier, february, march = lines_of(plan, "Альфа, сом")

    assert (fee.operation, fee.article, fee.check) == ("expense", "BANK", False)
    assert (supplier.operation, supplier.party) == ("pay-supplier", "ОсОО Поставщик Зерна")
    # The rule for 777 holds only in March: February's line has no rule and is shown for a check.
    assert (february.operation, february.check, february.note) == (
        bank.UNKNOWN,
        True,
        "нет правила",
    )
    assert (march.operation, march.article, march.check, march.note) == (
        "expense",
        "OTHER",
        True,
        "за март",
    )


def test_a_currency_deal_and_own_transfers_are_pairs_not_income(tmp_path):
    files = {
        ("Альфа-Сом", "a.txt"): exchange(
            ALPHA_KGS,
            [
                doc(
                    "05.02.2026",
                    "875000.00",
                    ALPHA_KGS,
                    US,
                    "9100",
                    "Банк Альфа",
                    "Конвертация: покупка USD по курсу 87,5",
                    "1",
                ),
                doc(
                    "06.02.2026",
                    "300000.00",
                    BETA_KGS,
                    US,
                    ALPHA_KGS,
                    US,
                    "Перевод собственных средств",
                    "2",
                    payer_inn=US_INN,
                ),
                doc(
                    "08.02.2026",
                    "120000.00",
                    "8888",
                    US,
                    ALPHA_KGS,
                    US,
                    "Пополнение счета",
                    "3",
                    payer_inn=US_INN,
                ),
            ],
            opening="1000000",
        ),
        ("Альфа-Доллар", "a usd.txt"): exchange(
            ALPHA_USD,
            [
                doc(
                    "05.02.2026",
                    "10000.00",
                    "9100",
                    "Банк Альфа",
                    ALPHA_USD,
                    US,
                    "Конвертация: покупка USD",
                    "1",
                )
            ],
        ),
        ("Бета-Сом", "b.txt"): exchange(
            BETA_KGS,
            [
                doc(
                    "06.02.2026",
                    "300000.00",
                    BETA_KGS,
                    US,
                    ALPHA_KGS,
                    US,
                    "Перевод собственных средств",
                    "7",
                    payer_inn=US_INN,
                ),
                # This bank names no one on the way out: the money is seen coming in to us on the other account.
                doc("07.02.2026", "120000.00", BETA_KGS, US, "8888", "", "Пополнение счета", "8"),
            ],
            opening="500000",
        ),
    }
    plan = bank.read(folder_with(tmp_path, files), date(2026, 3, 31), with_books=False)
    som_out, som_in_transfer, som_in_loose = lines_of(plan, "Альфа, сом")
    usd_in = lines_of(plan, "Альфа, доллар")[0]
    beta_transfer, beta_loose = sorted(lines_of(plan, "Бета, сом"), key=lambda line: line.date)

    assert som_out.operation == usd_in.operation == "convert"
    assert som_out.pair is usd_in and som_out.is_new and not usd_in.is_new
    assert beta_transfer.pair is som_in_transfer and som_in_transfer.operation == "transfer-bank"
    assert beta_loose.pair is som_in_loose and som_in_loose.operation == "transfer-bank"
    assert plan.our_inn == US_INN


def test_a_copy_of_a_file_is_read_once_and_the_bank_totals_are_checked(tmp_path):
    raw = exchange(
        ALPHA_KGS,
        [doc("10.02.2026", "500.00", "9", "Кто-то", ALPHA_KGS, US, "Возмещение QR платежей")],
        total_in="600",
    )
    plan = bank.read(
        folder_with(tmp_path, {("Альфа-Сом", "a.txt"): raw, ("Альфа-Сом-2", "a.txt"): raw}),
        date(2026, 3, 31),
        with_books=False,
    )

    assert len(plan.lines) == 1
    assert any("копия" in text for text in plan.warnings)
    assert any("по банку поступило 600.00, а строк на 500.00" in text for text in plan.warnings)


def test_lines_after_the_last_day_wait(tmp_path):
    raw = exchange(
        ALPHA_KGS,
        [doc("02.04.2026", "500.00", "9", "Кто-то", ALPHA_KGS, US, "Возмещение QR платежей")],
    )
    plan = bank.read(
        folder_with(tmp_path, {("Альфа-Сом", "a.txt"): raw}), date(2026, 3, 31), with_books=False
    )

    assert plan.lines == [] and len(plan.later) == 1


@pytest.fixture
def books(db):
    """What the 1C cash load leaves on the bank account: deposits and QR payments."""
    Organization.objects.create(legal_name="Ромашка")
    cash = MoneyAccount.objects.create(name="Касса", kind=MoneyAccount.Kind.CASH)
    alpha = MoneyAccount.objects.create(name="Альфа, сом", kind=MoneyAccount.Kind.BANK)
    record_opening(effective_date=date(2025, 12, 31), money=[{"account": cash, "amount": "200000"}])
    customer = Party.objects.create(name="Покупатель", is_customer=True)
    deposit = CashOperation.objects.get(code="deposit-to-bank")
    receive = CashOperation.objects.get(code="receive-customer")
    for day, amount in (
        (date(2026, 3, 5), "50000"),
        (date(2026, 3, 6), "30000"),
        (date(2026, 3, 7), "12345"),
    ):
        record_money(
            operation=deposit,
            account=cash,
            counter_account=alpha,
            amount=amount,
            effective_date=day,
        )
    for amount in ("3000", "2000"):
        record_money(
            operation=receive,
            account=alpha,
            amount=amount,
            party=customer,
            payment_method="QR",
            effective_date=date(2026, 3, 10),
        )
    return alpha


def test_lines_the_1c_load_already_has_are_not_new_and_the_rest_is_shown(tmp_path, books):
    raw = exchange(
        ALPHA_KGS,
        [
            doc(
                "05.03.2026",
                "50000.00",
                "9",
                "Банк Альфа",
                ALPHA_KGS,
                US,
                "Пополнение счета от кассира",
                "1",
            ),
            # 1C wrote a customer's money brought to the bank as a cash deposit.
            doc("06.03.2026", "30000.00", "9", "ИП Покупатель", ALPHA_KGS, US, "За товар", "2"),
            doc(
                "10.03.2026",
                "4990.00",
                "9",
                "Банк Альфа",
                ALPHA_KGS,
                US,
                "Возмещение QR платежей",
                "3",
            ),
            doc(
                "20.03.2026",
                "8000.00",
                "9",
                "Банк Альфа",
                ALPHA_KGS,
                US,
                "Пополнение счета от кассира",
                "4",
            ),
        ],
        opening="1000",
    )
    plan = bank.read(folder_with(tmp_path, {("Альфа-Сом", "a.txt"): raw}), date(2026, 3, 31))
    deposit, customer, qr, late = lines_of(plan, "Альфа, сом")

    assert deposit.books and not deposit.is_new and not deposit.check
    assert customer.books and customer.check and "Взнос наличных в банк" in customer.note
    assert qr.books and plan.residuals == [("Альфа, сом", (2026, 3), D("4990.00"), D("5000.00"))]
    # 1C cash ends on 10.03: a deposit after it takes cash the program does not have yet.
    assert plan.books_until == date(2026, 3, 10)
    assert late.is_new and late.check and "10.03.2026" in late.note
    assert [(item.amount, item.operation) for _name, item in plan.unmatched_books] == [
        (D("12345.00"), "deposit-to-bank")
    ]

    report = bank.reconcile(plan)
    assert "В программе есть, в выписке нет (1 документов, 12 345.00)" in report
    assert "| 03.2026 |" in report


def test_the_command_writes_the_review_and_posts_nothing(tmp_path, books):
    raw = exchange(
        ALPHA_KGS,
        [
            doc(
                "05.03.2026",
                "50000.00",
                "9",
                "Банк Альфа",
                ALPHA_KGS,
                US,
                "Пополнение счета от кассира",
            )
        ],
        opening="1000",
    )
    folder = folder_with(tmp_path, {("Альфа-Сом", "a.txt"): raw})
    documents = MoneyDocument.objects.count()
    out = StringIO()

    call_command("load_bank", str(folder), "--until", "31.03.2026", stdout=out)

    assert (folder / "разбор-банка.csv").exists() and (folder / "сверка-банка.md").exists()
    assert "Ничего не проведено" in out.getvalue()
    assert MoneyDocument.objects.count() == documents


def test_a_deposit_1c_put_on_another_account_is_moved_not_paid_twice(tmp_path, books):
    # 1C has the customer's cash and a deposit of 12 345 on Альфа; the customer paid straight into Бета.
    files = {
        ("Альфа-Сом", "a.txt"): exchange(
            ALPHA_KGS,
            [
                doc(
                    "05.03.2026",
                    "50000.00",
                    "9",
                    "Банк Альфа",
                    ALPHA_KGS,
                    US,
                    "Пополнение счета от кассира",
                    "1",
                ),
                doc(
                    "06.03.2026",
                    "30000.00",
                    "9",
                    "Банк Альфа",
                    ALPHA_KGS,
                    US,
                    "Пополнение счета от кассира",
                    "2",
                ),
                doc(
                    "10.03.2026",
                    "5000.00",
                    "9",
                    "Банк Альфа",
                    ALPHA_KGS,
                    US,
                    "Возмещение QR платежей",
                    "3",
                ),
            ],
            opening="1000",
        ),
        ("Бета-Сом", "b.txt"): exchange(
            BETA_KGS,
            [doc("07.03.2026", "12345.00", "7", "ИП Покупатель", BETA_KGS, US, "За товар", "1")],
        ),
    }
    plan = bank.read(folder_with(tmp_path, files), date(2026, 3, 31))
    (moved,) = lines_of(plan, "Бета, сом")

    assert not moved.is_new and moved.check
    assert (moved.moved_from, moved.moved_amount) == ("Альфа, сом", D("12345.00"))
    assert plan.unmatched_books == [] and plan.residuals == []
    report = bank.reconcile(plan)
    assert "разница" not in report


def test_post_puts_the_new_lines_in_the_books_once(tmp_path, books):
    files = {
        ("Альфа-Сом", "a.txt"): exchange(
            ALPHA_KGS,
            [
                doc(
                    "05.03.2026",
                    "50000.00",
                    "9",
                    "Банк Альфа",
                    ALPHA_KGS,
                    US,
                    "Пополнение счета от кассира",
                    "1",
                ),
                doc(
                    "06.03.2026",
                    "30000.00",
                    "9",
                    "Банк Альфа",
                    ALPHA_KGS,
                    US,
                    "Пополнение счета от кассира",
                    "2",
                ),
                doc(
                    "08.03.2026",
                    "150.00",
                    ALPHA_KGS,
                    US,
                    "9001",
                    "Банк Альфа",
                    "Комиссия за перевод",
                    "3",
                ),
                doc(
                    "08.03.2026",
                    "40000.00",
                    ALPHA_KGS,
                    US,
                    "9002",
                    "ОсОО Поставщик Зерна",
                    "Оплата за пшеницу",
                    "4",
                ),
                doc(
                    "09.03.2026",
                    "20000.00",
                    ALPHA_KGS,
                    US,
                    BETA_KGS,
                    US,
                    "Перевод собственных средств",
                    "5",
                    receiver_inn=US_INN,
                ),
                doc(
                    "10.03.2026",
                    "5000.00",
                    "9",
                    "Банк Альфа",
                    ALPHA_KGS,
                    US,
                    "Возмещение QR платежей",
                    "6",
                ),
            ],
            opening="1000",
        ),
        ("Бета-Сом", "b.txt"): exchange(
            BETA_KGS,
            [
                doc("07.03.2026", "12345.00", "7", "ИП Покупатель", BETA_KGS, US, "За товар", "1"),
                doc(
                    "09.03.2026",
                    "20000.00",
                    ALPHA_KGS,
                    US,
                    BETA_KGS,
                    US,
                    "Перевод собственных средств",
                    "2",
                    payer_inn=US_INN,
                ),
            ],
        ),
    }
    plan = bank.read(folder_with(tmp_path, files), date(2026, 3, 10))

    posted, problems = bank.post(plan)

    alpha, beta = (
        MoneyAccount.objects.get(name="Альфа, сом"),
        MoneyAccount.objects.get(name="Бета, сом"),
    )
    # Each account ends where its bank ends: 1000 + 50000 + 30000 − 150 − 40000 − 20000 + 5000.
    assert money_balance(alpha) == D("25850.00") and money_balance(beta) == D("32345.00")
    assert posted["Оплата поставщику"] == 1 and posted["Перевод между нашими счетами"] == 1
    assert posted["Исправление счёта взноса из 1С"] == 1 and posted["Начальные остатки банка"] == 1
    assert Party.objects.get(name="ОсОО Поставщик Зерна").is_supplier
    fee = MoneyDocument.objects.get(expense_category__code="BANK")
    assert fee.counterparty == "Банк Альфа" and "Комиссия за перевод" in fee.document.note
    assert problems == []
    with pytest.raises(bank.BankError, match="уже проведены"):
        bank.post(bank.read(tmp_path, date(2026, 3, 10)))


def test_post_refuses_lines_without_a_rule_and_deposits_after_the_cash(tmp_path, books):
    raw = exchange(
        ALPHA_KGS,
        [
            doc(
                "08.03.2026", "778.00", ALPHA_KGS, US, "9003", "ИП Кто-то", "Непонятный платёж", "1"
            ),
            doc(
                "20.03.2026",
                "8000.00",
                "9",
                "Банк Альфа",
                ALPHA_KGS,
                US,
                "Пополнение счета от кассира",
                "2",
            ),
        ],
    )
    plan = bank.read(folder_with(tmp_path, {("Альфа-Сом", "a.txt"): raw}), date(2026, 3, 31))
    documents = MoneyDocument.objects.count()

    with pytest.raises(bank.BankError) as refused:
        bank.post(plan)

    assert "Строк без правила: 1" in str(refused.value)
    assert "Касса из 1С загружена по 10.03.2026" in str(refused.value)
    assert MoneyDocument.objects.count() == documents


_HEAD, _BODY = RULES.split("\n", 1)
# The first rule that fits wins: the rules for single lines go before the general ones.
DECISIONS = (
    _HEAD
    + ";Курс;Сумма в 1С;Заменить в 1С\n"
    + "7;Альфа, сом;приход;;возмещение qr;07.03.2026;12300;deposit-to-bank;;;;кассир;;12345;\n"
    + "8;Альфа, сом;приход;;взнос от учредителя;;;group-in;;Завод;;Завод;;;\n"
    + "9;Альфа, сом;расход;;получение наличных;;;withdraw-from-bank;;;;;;;с банка\n"
    + _BODY
)


def test_decisions_a_different_sum_money_from_the_group_and_a_1c_document_replaced(tmp_path, books):
    cash = MoneyAccount.objects.get(name="Касса")
    owner = record_money(
        operation=CashOperation.objects.get(code="income"),
        account=cash,
        amount="4000",
        expense_category=ExpenseCategory.objects.get(code="OWNER_IN"),
        note="1С: От учредителя / с банка",
        effective_date=date(2026, 3, 9),
    )
    raw = exchange(
        ALPHA_KGS,
        [
            doc(
                "05.03.2026",
                "50000.00",
                "9",
                "Банк Альфа",
                ALPHA_KGS,
                US,
                "Пополнение счета от кассира",
                "1",
            ),
            doc(
                "06.03.2026",
                "30000.00",
                "9",
                "Банк Альфа",
                ALPHA_KGS,
                US,
                "Пополнение счета от кассира",
                "2",
            ),
            doc(
                "07.03.2026",
                "12300.00",
                "9",
                "Банк Альфа",
                ALPHA_KGS,
                US,
                "Возмещение QR платежей",
                "3",
            ),
            doc(
                "08.03.2026", "4000.00", ALPHA_KGS, US, "9", "Банк Альфа", "Получение наличных", "4"
            ),
            doc(
                "09.03.2026",
                "7000.00",
                "9",
                "Банк Альфа",
                ALPHA_KGS,
                US,
                "Взнос от учредителя",
                "5",
            ),
            doc(
                "10.03.2026",
                "5000.00",
                "9",
                "Банк Альфа",
                ALPHA_KGS,
                US,
                "Возмещение QR платежей",
                "6",
            ),
        ],
        opening="1000",
    )
    plan = bank.read(
        folder_with(tmp_path, {("Альфа-Сом", "a.txt"): raw}, rules=DECISIONS), date(2026, 3, 10)
    )
    qr_as_deposit, withdrawal, from_group = lines_of(plan, "Альфа, сом")[2:5]

    # The bank's 12 300 is the 1C deposit of 12 345; the 45 is shown, not hidden.
    assert qr_as_deposit.books and plan.unmatched_books == []
    assert "банк 12 300.00, в 1С 12 345.00 (" in bank.reconcile(plan)
    assert withdrawal.replaced.pk == owner.pk
    assert from_group.operation == "group-in" and from_group.is_new

    posted, problems = bank.post(plan)

    assert posted["Сторно документа 1С"] == 1
    assert Document.objects.filter(reverses=owner.document).exists()
    taken = MoneyDocument.objects.get(operation__code="withdraw-from-bank")
    assert taken.document.note == "1С: От учредителя / с банка"
    assert Party.objects.get(name="Завод").is_group
    # The group's 7 000 went straight to the bank: the till never had it.
    assert not MoneyDocument.objects.filter(account=cash, party__name="Завод").exists()
    assert MoneyDocument.objects.get(party__name="Завод").account.name == "Альфа, сом"
    # The till: the 4 000 came from the bank, not from the owner.
    assert money_balance(cash) == D("200000") - D("50000") - D("30000") - D("12345") + D("4000")
    assert money_balance(MoneyAccount.objects.get(name="Альфа, сом")) == D("1000") + D("92345") - D(
        "4000"
    ) + D("7000") + D("5000")


# The bank kept 1% of a QR paid from another bank's app; a QR 1C never wrote; a QR paid on 30.12 that the
# bank had before the opening and 1C wrote on 05.01 together with the next one.
FEES = (
    _HEAD
    + ";Курс;Сумма в 1С;Заменить в 1С;Комиссия;Не записано в 1С\n"
    + "7;Альфа, сом;приход;;возмещение qr;10.03.2026;2970;qr;;;;1% за QR из другого банка;;;;30\n"
    + "8;Альфа, сом;приход;;возмещение qr;11.03.2026;700;qr-customer;;Клиент (розница);да;Нет в 1С;;;;\n"
    + "9;Альфа, сом;приход;;возмещение qr;12.03.2026;305;qr;;Клиент (розница);да;В 1С 300;;;;;5\n"
    + _BODY
)
MOVES = (
    "Счёт;Дата в 1С;Сумма в 1С;Контрагент;Сумма;Дата по банку;Пояснение\n"
    "Альфа, сом;05.01.2026;800;Покупатель;500;30.12.2025;оплата 30.12 по банку\n"
)


def test_a_fee_more_than_1c_wrote_a_qr_1c_never_wrote_and_a_1c_document_on_the_bank_day(
    tmp_path, books
):
    early = record_money(
        operation=CashOperation.objects.get(code="receive-customer"),
        account=books,
        amount="800",
        party=Party.objects.get(name="Покупатель"),
        payment_method="QR",
        effective_date=date(2026, 1, 5),
        note="1С: кюар",
    )
    record_money(
        operation=CashOperation.objects.get(code="receive-customer"),
        account=books,
        amount="300",
        party=Party.objects.get(name="Покупатель"),
        payment_method="QR",
        effective_date=date(2026, 3, 12),
    )
    deposits = [
        doc(day, amount, "9", "Банк Альфа", ALPHA_KGS, US, "Пополнение счета от кассира", number)
        for day, amount, number in (
            ("05.03.2026", "50000.00", "1"),
            ("06.03.2026", "30000.00", "2"),
            ("07.03.2026", "12345.00", "3"),
        )
    ]
    qr = [
        doc(day, amount, "9", "Банк Альфа", ALPHA_KGS, US, "Возмещение QR платежей", number)
        for day, amount, number in (
            ("05.01.2026", "300.00", "7"),
            ("10.03.2026", "2970.00", "4"),
            ("10.03.2026", "2000.00", "5"),
            ("11.03.2026", "700.00", "6"),
            ("12.03.2026", "305.00", "8"),
        )
    ]
    # The bank's 1 000 on 1 January already holds the 500 paid on 30.12.
    raw = exchange(ALPHA_KGS, deposits + qr, opening="1000")
    folder = folder_with(tmp_path, {("Альфа-Сом", "a.txt"): raw}, rules=FEES)
    (folder / "перенос-1с.csv").write_text(MOVES, encoding="utf-8-sig")
    plan = bank.read(folder, date(2026, 3, 31))
    _, kept, missing, more = lines_of(plan, "Альфа, сом")[4:8]

    assert kept.fee == D("30") and kept.books
    assert missing.is_new and missing.check and missing.note == "Нет в 1С"
    assert more.extra == D("5") and more.books
    # January: 300 in the bank and 800 − 500 in 1C;
    # March: 2 970 + 30 kept + 2 000 + (305 − 5 more than 1C wrote) is what 1C has.
    assert plan.residuals == []
    report = bank.reconcile(plan)
    assert "500.00 из него по банку 30.12.2025 — оплата 30.12 по банку" in report
    assert "разница" not in report.split("| Месяц |")[1].split("\n\n")[0]

    posted, problems = bank.post(plan)

    assert posted["Документ 1С по дате банка"] == 1
    assert posted[bank.FEE_TITLE] == 1 and posted["QR покупателя, которого нет в 1С"] == 1
    assert posted[bank.EXTRA_TITLE] == 1
    assert Document.objects.filter(reverses=early.document).exists()
    parts = MoneyDocument.objects.filter(
        party__name="Покупатель", document__reversal__isnull=True, payment_method="QR"
    ).exclude(pk=early.pk)
    assert sorted(
        (m.document.effective_date, m.amount)
        for m in parts
        if m.amount in (300, 500) and m.document.effective_date.month != 3
    ) == [
        (date(2025, 12, 30), D("500")),
        (date(2026, 1, 5), D("300")),
    ]
    # The opening day's balance is the bank's: 500 in the opening document and 500 dated 30.12.
    on_first = MoneyMove.objects.filter(account=books, effective_date__lte=date(2026, 1, 1))
    assert on_first.aggregate(total=Sum("amount_delta"))["total"] == D("1000")
    fee = MoneyDocument.objects.get(expense_category__code="BANK")
    assert (fee.amount, fee.document.effective_date) == (D("30"), date(2026, 3, 10))
    retail = MoneyDocument.objects.filter(party__name="Клиент (розница)")
    assert sorted(
        (m.document.effective_date, m.amount, m.payment_method, m.account) for m in retail
    ) == [
        (date(2026, 3, 11), D("700"), "QR", books),
        (date(2026, 3, 12), D("5"), "QR", books),
    ]
    assert Party.objects.get(name="Клиент (розница)").is_customer
    assert money_balance(books) == (
        D("1000") + D("300") + D("92345") + D("2970") + D("2000") + D("700") + D("305")
    )
