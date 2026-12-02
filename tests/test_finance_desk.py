"""Касса и банк: расход по статье, кассовая книга, подотчёт, оплата покупателя, выписка банка."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.core.models import Organization, Party, User
from apps.core.services import record_opening
from apps.finance.models import (
    BankLine,
    BankStatement,
    CashOperation,
    ExpenseCategory,
    MoneyAccount,
    MoneyDocument,
    PaymentMethod,
)
from apps.finance.queries import money_balance, party_amount
from apps.finance.statements import (
    delete_statement,
    load_statement,
    parse,
    post_line,
    reconcile,
    suggest,
)
from apps.ui.access import ensure_boss_group

pytestmark = pytest.mark.django_db

DAY = date(2026, 11, 28)
OWN = "1031520000048321"


@pytest.fixture
def desk(db, client):
    Organization.objects.create(legal_name="Мариам-Ош")
    cash = MoneyAccount.objects.create(name="Касса", kind=MoneyAccount.Kind.CASH)
    bank = MoneyAccount.objects.create(name="Мбанк KGS", kind=MoneyAccount.Kind.BANK)
    record_opening(effective_date=date(2026, 11, 1), money=[{"account": cash, "amount": "100000"}])
    customer = Party.objects.create(name="ОсОО «Нан-Ордо»", is_customer=True)
    supplier = Party.objects.create(name="ТОО Агрохолдинг", is_supplier=True)
    worker = Party.objects.create(name="Токтогулов Э.", is_employee=True)
    user = User.objects.create_user("admin2", password="Admin-pass-1")
    user.groups.add(ensure_boss_group())
    client.force_login(user)
    return SimpleNamespace(
        client=client,
        cash=cash,
        bank=bank,
        customer=customer,
        supplier=supplier,
        worker=worker,
        electricity=ExpenseCategory.objects.get(code="ELECTRICITY"),
        fuel=ExpenseCategory.objects.get(code="FUEL"),
    )


def test_expense_by_article_leaves_the_cash_desk_and_shows_in_the_cash_book(desk):
    response = desk.client.post(
        reverse("expense_create"),
        {
            "article": desk.fuel.pk,
            "account": desk.cash.pk,
            "amount": "12500",
            "effective_date": "2026-11-28",
            "counterparty": "АЗС «Ак-Жол»",
            "note": "Дизель для погрузчика, 120 л",
        },
    )
    assert response.status_code == 302
    assert response["Location"] == f"{reverse('cash_book')}?account={desk.cash.pk}"
    money = MoneyDocument.objects.get(operation__code="expense")
    assert money.expense_category == desk.fuel
    assert money.counterparty == "АЗС «Ак-Жол»"
    assert money_balance(desk.cash) == Decimal("87500.00")

    page = desk.client.get(reverse("cash_book"), {"account": desk.cash.pk, "date_from": "2026-11-28", "date_to": "2026-11-28"})
    assert page.status_code == 200
    body = page.content.decode()
    assert "ГСМ" in body and "АЗС «Ак-Жол»" in body
    assert page.context["opening"] == Decimal("100000.00")
    assert page.context["spent"] == Decimal("12500.00")
    assert page.context["closing"] == Decimal("87500.00")
    assert page.context["rows"][0]["balance"] == Decimal("87500.00")


def test_customer_pays_by_qr_to_the_bank_and_cash_is_refused_there(desk):
    url = reverse("customer_receipt_create")
    refused = desk.client.post(
        url,
        {"party": desk.customer.pk, "account": desk.bank.pk, "payment_method": "CASH", "amount": "5000", "effective_date": "2026-11-28"},
    )
    assert refused.status_code == 200
    assert "Наличные принимаются в кассу" in refused.content.decode()
    done = desk.client.post(
        url,
        {"party": desk.customer.pk, "account": desk.bank.pk, "payment_method": "QR", "amount": "5000", "effective_date": "2026-11-28"},
    )
    assert done.status_code == 302
    money = MoneyDocument.objects.get(operation__effect=CashOperation.Effect.RECEIVE_FROM_PARTY)
    assert money.payment_method == PaymentMethod.QR
    assert money_balance(desk.bank) == Decimal("5000.00")
    # Paid before buying: an advance from the customer.
    assert party_amount(desk.customer, "receivable", "we_owe", "KGS") == Decimal("5000.00")


def test_accountable_money_is_issued_reported_and_returned(desk):
    client = desk.client
    assert client.post(
        reverse("accountable_issue"),
        {"party": desk.worker.pk, "account": desk.cash.pk, "amount": "40000", "effective_date": "2026-11-28", "note": "Таможня"},
    ).status_code == 302
    assert money_balance(desk.cash) == Decimal("60000.00")
    listing = client.get(reverse("accountable_list"))
    advance = listing.context["rows"][0]["item"]
    assert listing.context["rows"][0]["left"] == Decimal("40000.00")

    assert client.post(
        reverse("accountable_report"),
        {"advance": advance.pk, "article": desk.fuel.pk, "amount": "30000", "effective_date": "2026-11-29"},
    ).status_code == 302
    # The report does not touch the cash desk: the money left when it was issued.
    assert money_balance(desk.cash) == Decimal("60000.00")
    assert client.get(reverse("accountable_list")).context["rows"][0]["left"] == Decimal("10000.00")

    assert client.post(
        reverse("accountable_return"),
        {"party": desk.worker.pk, "account": desk.cash.pk, "amount": "10000", "effective_date": "2026-11-29"},
    ).status_code == 302
    assert money_balance(desk.cash) == Decimal("70000.00")
    assert client.get(reverse("accountable_list")).context["rows"] == []


def _statement(*documents, own=OWN, balances=None):
    head = [
        "1CClientBankExchange",
        "ВерсияФормата=1.02",
        "Кодировка=Windows",
        "ДатаНачала=27.11.2026",
        "ДатаКонца=28.11.2026",
        f"РасчСчет={own}",
    ]
    if balances is not None:
        opening, came, went, closing = balances
        head += [
            "СекцияРасчСчет",
            "ДатаНачала=27.11.2026",
            "ДатаКонца=28.11.2026",
            f"РасчСчет={own}",
            f"НачальныйОстаток={opening}",
            f"ВсегоПоступило={came}",
            f"ВсегоСписано={went}",
            f"КонечныйОстаток={closing}",
            "КонецРасчСчет",
        ]
    parts = []
    for number, direction, amount, other, purpose in documents:
        payer, payee = (other, "ОсОО Мариам-Ош") if direction == "IN" else ("ОсОО Мариам-Ош", other)
        payer_account, payee_account = ("1240000000000001", own) if direction == "IN" else (own, "1240000000000002")
        parts += [
            "СекцияДокумент=Платежное поручение",
            f"Номер={number}",
            "Дата=28.11.2026",
            f"Сумма={amount}",
            f"ПлательщикСчет={payer_account}",
            f"Плательщик1={payer}",
            f"ПолучательСчет={payee_account}",
            f"Получатель1={payee}",
            f"НазначениеПлатежа={purpose}",
            "КонецДокумента",
        ]
    return "\r\n".join(head + parts + ["КонецФайла"]).encode("cp1251")


LINES = (
    ("101", "IN", "300000.00", "ОсОО Нан-Ордо", "Оплата за муку по накладной"),
    ("102", "OUT", "214600.00", "ОАО Северэлектро", "За электроэнергию за октябрь 2026"),
    ("103", "IN", "35000.00", "Перевод от физ. лица", "Перевод по номеру телефона"),
    ("104", "OUT", "1250.00", "Мбанк", "Комиссия за обслуживание счёта"),
)
STATEMENT = _statement(*LINES, balances=("0.00", "335000.00", "215850.00", "119150.00"))


def _counts(result):
    return result["added"], result["known"], result["matched"]


def test_statement_file_is_read_with_direction_and_counterparty(desk):
    parsed = parse(STATEMENT)
    assert parsed["account_number"] == OWN
    assert [(row["number"], row["direction"], row["amount"]) for row in parsed["rows"]] == [
        ("101", "IN", Decimal("300000.00")),
        ("102", "OUT", Decimal("214600.00")),
        ("103", "IN", Decimal("35000.00")),
        ("104", "OUT", Decimal("1250.00")),
    ]
    assert parsed["rows"][1]["counterparty"] == "ОАО Северэлектро"


def test_statement_lines_are_loaded_once_and_recognised(desk):
    first = load_statement(account=desk.bank, raw=STATEMENT, filename="mbank.txt")
    assert _counts(first) == (4, 0, 0) and first["warnings"] == []
    assert _counts(load_statement(account=desk.bank, raw=STATEMENT, filename="mbank.txt")) == (0, 4, 0)
    assert BankStatement.objects.count() == 1
    lines = {line.number: line for line in BankLine.objects.all()}
    assert suggest(lines["101"])[0] == f"customer:{desk.customer.pk}"
    assert suggest(lines["102"])[0] == f"article:{desk.electricity.pk}"
    assert suggest(lines["103"]) == ("", "")
    assert suggest(lines["104"])[0].startswith("article:")


def test_posting_statement_lines_makes_money_documents(desk):
    load_statement(account=desk.bank, raw=STATEMENT)
    lines = {line.number: line for line in BankLine.objects.all()}
    post_line(lines["101"], f"customer:{desk.customer.pk}")
    post_line(lines["102"], f"article:{desk.electricity.pk}")
    receipt = MoneyDocument.objects.get(operation__code="receive-customer")
    assert receipt.party == desk.customer and receipt.payment_method == PaymentMethod.TRANSFER
    assert receipt.external_reference == "20261128-101"
    expense = MoneyDocument.objects.get(operation__code="expense")
    assert expense.expense_category == desk.electricity
    assert money_balance(desk.bank) == Decimal("85400.00")
    assert set(BankLine.objects.filter(status=BankLine.Status.POSTED).values_list("number", flat=True)) == {"101", "102"}


def test_a_payment_already_in_the_books_is_matched_not_doubled(desk):
    desk.client.post(
        reverse("customer_receipt_create"),
        {"party": desk.customer.pk, "account": desk.bank.pk, "payment_method": "TRANSFER", "amount": "300000", "effective_date": "2026-11-28"},
    )
    assert _counts(load_statement(account=desk.bank, raw=STATEMENT)) == (4, 0, 1)
    line = BankLine.objects.get(number="101")
    assert line.status == BankLine.Status.MATCHED and line.money is not None


def test_statement_screen_uploads_posts_recognised_and_skips(desk):
    from django.core.files.uploadedfile import SimpleUploadedFile

    client = desk.client
    response = client.post(
        reverse("bank_statements"),
        {"account": desk.bank.pk, "file": SimpleUploadedFile("mbank-kgs.txt", STATEMENT, content_type="text/plain")},
    )
    statement = BankStatement.objects.get()
    # After loading, the page opens on the statement just loaded, not on older lines.
    assert response.status_code == 302 and f"statement={statement.pk}" in response["Location"]
    page = client.get(response["Location"])
    assert page.status_code == 200
    body = page.content.decode()
    assert "Северэлектро" in body and "27/11/2026 — 28/11/2026" in body
    client.post(reverse("bank_post_suggested"), {"statement": statement.pk})
    assert BankLine.objects.filter(status=BankLine.Status.POSTED).count() == 3
    unknown = BankLine.objects.get(number="103")
    client.post(reverse("bank_line_skip", args=[unknown.pk]))
    unknown.refresh_from_db()
    assert unknown.status == BankLine.Status.SKIPPED
    client.post(reverse("bank_line_reopen", args=[unknown.pk]))
    unknown.refresh_from_db()
    assert unknown.status == BankLine.Status.NEW


def test_finance_pages_open(desk):
    for name in ("cash_book", "accountable_list", "accountable_issue", "accountable_report", "accountable_return", "bank_statements", "customer_debts", "expense_create", "customer_receipt_create"):
        assert desk.client.get(reverse(name)).status_code == 200, name


def test_statement_keeps_the_bank_balances_and_shows_the_gap(desk):
    result = load_statement(account=desk.bank, raw=STATEMENT, filename="mbank.txt")
    statement = result["statement"]
    assert (statement.opening, statement.total_in, statement.total_out, statement.closing) == (
        Decimal("0.00"),
        Decimal("335000.00"),
        Decimal("215850.00"),
        Decimal("119150.00"),
    )
    lines = {line.number: line for line in BankLine.objects.all()}
    post_line(lines["101"], f"customer:{desk.customer.pk}")
    post_line(lines["102"], f"article:{desk.electricity.pk}")
    post_line(lines["104"], suggest(lines["104"])[0])
    check = reconcile(statement)
    # Only the unknown 35 000 is not in the books yet: posting it would close the gap.
    assert check["gap"] == Decimal("35000.00")
    assert check["new_count"] == 1 and check["gap_after_new"] == Decimal("0.00")
    post_line(lines["103"], f"customer:{desk.customer.pk}")
    assert reconcile(statement)["agrees"]


def test_a_ruble_statement_is_refused_for_a_som_account(desk):
    rubles = _statement(("201", "IN", "988511.42", "МБанк", "Конвертация KGS на RUB по курсу 1.1470000000 согласно договора"))
    with pytest.raises(ValidationError, match="RUB"):
        load_statement(account=desk.bank, raw=rubles, filename="1031520000048321 (2) (1).txt")
    plain = _statement(("202", "OUT", "100.00", "МБанк", "Комиссия"))
    with pytest.raises(ValidationError, match="RUB"):
        load_statement(account=desk.bank, raw=plain, filename="выписка руб.txt")
    assert not BankLine.objects.exists() and not BankStatement.objects.exists()


def test_a_statement_of_another_bank_account_is_refused(desk):
    load_statement(account=desk.bank, raw=STATEMENT)
    other = _statement(("301", "OUT", "100.00", "МБанк", "Комиссия"), own="1031520000029729")
    with pytest.raises(ValidationError, match="1031520000029729"):
        load_statement(account=desk.bank, raw=other)


def test_qr_money_of_a_day_is_matched_with_the_qr_payments_in_sales(desk):
    for amount in ("5000", "3000"):
        desk.client.post(
            reverse("customer_receipt_create"),
            {"party": desk.customer.pk, "account": desk.bank.pk, "payment_method": "QR", "amount": amount, "effective_date": "28/11/2026"},
        )
    qr = _statement(("401", "IN", "8000.00", "МБанк", "Возмещение QR платежей2026-11-28 00:00:00"))
    assert load_statement(account=desk.bank, raw=qr)["matched"] == 1
    line = BankLine.objects.get(number="401")
    assert line.status == BankLine.Status.MATCHED and line.money is None
    # A day that does not add up stays for the accountant, with both sums shown.
    short = _statement(("402", "IN", "9000.00", "МБанк", "Возмещение QR платежей2026-11-27 00:00:00"))
    load_statement(account=desk.bank, raw=short)
    other = BankLine.objects.get(number="402")
    assert other.status == BankLine.Status.NEW
    assert suggest(other)[0] == "" and "QR за 27/11/2026" in suggest(other)[1]


def test_a_wrong_statement_is_deleted_unless_documents_came_from_it(desk):
    statement = load_statement(account=desk.bank, raw=STATEMENT)["statement"]
    line = BankLine.objects.get(number="101")
    post_line(line, f"customer:{desk.customer.pk}")
    with pytest.raises(ValidationError, match="MON-"):
        delete_statement(statement)
    from apps.core.posting import delete_document

    delete_document(MoneyDocument.objects.get(operation__code="receive-customer").document)
    delete_statement(statement)
    assert not BankLine.objects.exists() and not BankStatement.objects.exists()


def test_loading_an_old_statement_again_adds_its_balances(desk):
    old = BankStatement.objects.create(account=desk.bank, date_from=DAY, date_to=DAY, source_file="mbank.txt")
    BankLine.objects.create(
        account=desk.bank, statement=old, date=DAY, number="101", direction="IN", amount=Decimal("300000.00"), source_file="mbank.txt"
    )
    result = load_statement(account=desk.bank, raw=STATEMENT, filename="mbank.txt")
    assert result["statement"].pk == old.pk and result["statement"].closing == Decimal("119150.00")
    assert _counts(result) == (3, 1, 0) and BankStatement.objects.count() == 1


def test_cash_deposit_goes_from_the_cash_desk_to_the_bank_and_the_statement_finds_it(desk):
    response = desk.client.post(
        reverse("deposit_create"),
        {
            "account": desk.cash.pk,
            "counter_account": desk.bank.pk,
            "amount": "50000",
            "effective_date": "28/11/2026",
            "counterparty": "Тагайкулов М.К.",
        },
    )
    assert response.status_code == 302
    money = MoneyDocument.objects.get(operation__code="deposit-to-bank")
    assert money.counterparty == "Тагайкулов М.К."
    assert money_balance(desk.cash) == Decimal("50000.00") and money_balance(desk.bank) == Decimal("50000.00")
    deposit = _statement(("501", "IN", "50000.00", "Тагайкулов Мухаммед", "Пополнение счета от Эргешев Дастан"))
    assert load_statement(account=desk.bank, raw=deposit)["matched"] == 1
    assert BankLine.objects.get(number="501").money == money
    # The document opens in the same form and keeps who brought the money.
    page = desk.client.get(reverse("money_detail", args=[money.pk]))
    assert "Кто вносил" in page.content.decode()


def test_dates_are_typed_and_shown_as_day_month_year(desk):
    response = desk.client.post(
        reverse("expense_create"),
        {"article": desk.fuel.pk, "account": desk.cash.pk, "amount": "100", "effective_date": "28/11/2026"},
    )
    assert response.status_code == 302
    money = MoneyDocument.objects.get(operation__code="expense")
    assert money.document.effective_date == DAY
    page = desk.client.get(reverse("cash_book"), {"account": desk.cash.pk, "date_from": "28/11/2026", "date_to": "28/11/2026"})
    body = page.content.decode()
    assert page.context["date_from"] == DAY
    assert 'value="28/11/2026"' in body and "28/11/2026" in body
    assert "28.11.2026" not in body and "2026-11-28" not in body.split("href")[0]
