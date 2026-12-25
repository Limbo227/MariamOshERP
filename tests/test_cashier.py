"""Кассир: статьи по группам, передачи в наши предприятия, займы, прочие поступления, журналы и денежный поток."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.core.models import Organization, Party, User
from apps.core.posting import delete_document
from apps.core.services import record_opening, reverse_document
from apps.finance.cashflow import cash_flow, journal
from apps.finance.models import (
    CashOperation,
    ExpenseCategory,
    ExpenseGroup,
    MoneyAccount,
    MoneyMove,
)
from apps.finance.queries import money_balance
from apps.finance.reference_data import EXPENSE_CATEGORIES, EXPENSE_GROUPS
from apps.finance.services import (
    group_balance,
    loan_balance,
    recognize_accountable,
    record_money,
    update_money,
)
from apps.inventory.models import Product, ProductCategory
from apps.ui.access import ensure_boss_group

pytestmark = pytest.mark.django_db

D = Decimal
START = date(2026, 12, 1)
DAY = date(2026, 12, 5)


def op(code):
    return CashOperation.objects.get(code=code)


def article(code):
    return ExpenseCategory.objects.get(code=code)


@pytest.fixture
def desk(db, client):
    Organization.objects.create(legal_name="Дан-Юг")
    cash = MoneyAccount.objects.create(name="Касса", kind=MoneyAccount.Kind.CASH)
    oil = MoneyAccount.objects.create(name="Касса масла", kind=MoneyAccount.Kind.CASH)
    bank = MoneyAccount.objects.create(name="Мбанк", kind=MoneyAccount.Kind.BANK)
    record_opening(effective_date=date(2026, 11, 30), money=[{"account": cash, "amount": "1000000"}, {"account": oil, "amount": "50000"}])
    user = User.objects.create_user("cashier1", password="Cashier-pass-1")
    user.groups.add(ensure_boss_group())
    client.force_login(user)
    return SimpleNamespace(
        client=client,
        cash=cash,
        oil=oil,
        bank=bank,
        mpz=Party.objects.create(name="МПЗ", is_group=True),
        feed=Party.objects.create(name="Комбикорм", is_group=True),
        worker=Party.objects.create(name="Эмир", is_employee=True),
        customer=Party.objects.create(name="Келечек", is_customer=True),
        supplier=Party.objects.create(name="Госматрезерв", is_supplier=True),
    )


def money(desk, code, amount, **extra):
    extra.setdefault("account", desk.cash)
    return record_money(operation=op(code), amount=amount, effective_date=extra.pop("day", DAY), **extra)


def test_every_article_has_its_group_and_the_codes_are_the_standard_ones(desk):
    assert set(ExpenseGroup.objects.values_list("code", flat=True)) == {row[0] for row in EXPENSE_GROUPS}
    assert set(ExpenseCategory.objects.values_list("code", flat=True)) == {row[0] for row in EXPENSE_CATEGORIES}
    assert not ExpenseCategory.objects.filter(group__isnull=True).exists()
    assert article("OWNER_HOME").group.section == ExpenseGroup.Section.OWNER
    assert article("RENT_INCOME").is_income
    assert not article("SALARY").is_income


def test_cash_handed_to_a_company_of_the_group_is_a_debt_not_an_expense(desk):
    money(desk, "group-out", "500000", party=desk.mpz, counterparty="Бакыт отвёз")
    money(desk, "group-in", "200000", party=desk.mpz)
    assert group_balance(desk.mpz) == D("300000")
    assert money_balance(desk.cash) == D("700000")
    money(desk, "group-in", "450000", party=desk.mpz)
    assert group_balance(desk.mpz) == D("-150000")
    with pytest.raises(ValidationError, match="предприятие группы"):
        money(desk, "group-out", "1000", party=desk.supplier)


def test_a_loan_is_given_returned_and_withheld_from_salary(desk):
    money(desk, "loan-give", "10000", party=desk.worker)
    money(desk, "loan-return", "3000", party=desk.worker)
    withheld = money(desk, "loan-withhold", "5000", party=desk.worker, expense_category=article("SALARY"))
    assert loan_balance(desk.worker) == D("2000")
    assert not MoneyMove.objects.filter(document=withheld.document).exists()
    assert money_balance(desk.cash) == D("993000")
    with pytest.raises(ValidationError, match="больше долга"):
        money(desk, "loan-return", "2500", party=desk.worker)
    with pytest.raises(ValidationError, match="больше долга"):
        money(desk, "loan-withhold", "2500", party=desk.worker, expense_category=article("SALARY"))


def test_a_returned_loan_cannot_be_deleted_but_the_return_can(desk):
    loan = money(desk, "loan-give", "10000", party=desk.worker)
    back = money(desk, "loan-return", "4000", party=desk.worker)
    with pytest.raises(ValidationError, match="нельзя удалить"):
        delete_document(loan.document)
    delete_document(back.document)
    assert loan_balance(desk.worker) == D("10000")


def test_other_income_needs_an_income_article_and_an_expense_cannot_use_one(desk):
    with pytest.raises(ValidationError, match="статью поступления"):
        money(desk, "income", "7000", expense_category=article("OTHER"))
    money(desk, "income", "7000", expense_category=article("RENT_INCOME"), counterparty="Альфа Телеком")
    assert money_balance(desk.cash) == D("1007000")
    with pytest.raises(ValidationError, match="статья поступления"):
        money(desk, "expense", "100", expense_category=article("RENT_INCOME"))


def test_money_between_our_cash_desks_is_a_move_not_income(desk):
    money(desk, "transfer-cash", "30000", account=desk.oil, counter_account=desk.cash)
    both = cash_flow([desk.cash, desk.oil], START, DAY)
    assert both["total_in"] == D("0") and both["total_out"] == D("0")
    alone = cash_flow([desk.cash], START, DAY)
    assert alone["total_in"] == D("30000")
    assert alone["money_in"][0]["key"] == "transfers"


def test_the_report_keeps_the_owner_apart_and_adds_up(desk):
    money(desk, "receive-customer", "120000", party=desk.customer)
    money(desk, "expense", "15000", expense_category=article("FUEL"), counterparty="АЗС")
    money(desk, "expense", "40000", expense_category=article("OWNER_HOME"))
    money(desk, "pay-supplier", "300000", party=desk.supplier)
    money(desk, "group-out", "100000", party=desk.feed)
    money(desk, "loan-give", "8000", party=desk.worker)
    money(desk, "loan-withhold", "8000", party=desk.worker, expense_category=article("SALARY"))
    money(desk, "deposit-to-bank", "50000", counter_account=desk.bank)
    cancelled = money(desk, "expense", "999", expense_category=article("OTHER"))
    reverse_document(cancelled.document, effective_date=DAY)
    report = cash_flow([desk.cash], START, DAY)
    sections = {section["key"]: section for section in report["money_out"]}
    assert sections["owner"]["total"] == D("40000")
    assert sections["expenses"]["total"] == D("23000")  # ГСМ 15 000 + зарплата 8 000 удержанием
    assert "loans" not in sections  # выдан и удержан из зарплаты: в займах ничего не осталось
    assert sections["group"]["total"] == D("100000")
    assert "other" not in sections or sections["other"]["total"] == D("0")
    staff = next(line for line in sections["expenses"]["lines"] if line["label"] == "Персонал")
    assert staff["children"][0]["label"] == "Зарплата"
    assert report["opening"] == D("1000000")
    assert report["closing"] == money_balance(desk.cash)
    assert report["opening"] + report["total_in"] - report["total_out"] == report["closing"]


def test_the_report_tells_money_taken_with_a_sale_from_debt_paid_later(desk):
    from apps.sales.models import Sale
    from apps.sales.services import record_sale

    flour = Product.objects.create(
        sku="F-50", name="Мука 50 кг", category=ProductCategory.objects.get(code="FLOUR"), unit="BAG", unit_weight_kg=D("50")
    )
    sale = record_sale(customer=desk.customer, effective_date=DAY, lines=[{"product": flour, "quantity": "10", "price": "1350"}])
    money(desk, "receive-customer", "13500", party=desk.customer, sale=Sale.objects.get(pk=sale.pk))
    money(desk, "receive-customer", "70000", party=desk.customer)
    report = cash_flow([desk.cash], START, DAY)
    customers = next(section for section in report["money_in"] if section["key"] == "customers")
    assert [(line["label"], line["amount"]) for line in customers["lines"]] == [
        ("Оплата при продаже", D("13500")),
        ("Погашение долга и авансы", D("70000")),
    ]
    assert [(child["label"], child["amount"]) for child in customers["lines"][1]["children"]] == [
        (desk.customer.name, D("70000"))
    ]


def test_the_money_report_puts_every_month_beside_the_total(desk):
    from datetime import timedelta

    from apps.finance.cashflow import cash_flow_by_month

    money(desk, "expense", "15000", expense_category=article("FUEL"))
    report = cash_flow_by_month([desk.cash], START - timedelta(days=40), DAY)
    assert len(report["months"]) >= 2
    fuel = next(section for section in report["money_out"] if section["key"] == "expenses")
    assert sum(fuel["months"]) == fuel["total"] == D("15000")
    assert report["month_opening"][0] == report["opening"]
    assert report["month_closing"][-1] == report["closing"]


def test_an_expense_reported_from_accountable_money_moves_to_its_article(desk):
    desk.worker.is_employee = True
    advance = money(desk, "accountable-advance", "6000", party=desk.worker)
    item = advance.document.open_items.get()
    recognize_accountable(advance=item, operation=op("expense"), amount="4500", effective_date=DAY, expense_category=article("SPARE_PARTS"))
    report = cash_flow([desk.cash], START, DAY)
    sections = {section["key"]: section for section in report["money_out"]}
    assert sections["expenses"]["total"] == D("4500")
    assert sections["accountable"]["total"] == D("1500")
    assert report["total_out"] == D("6000")


def test_journals_hide_cancelled_documents_unless_asked(desk):
    kept = money(desk, "expense", "1200", expense_category=article("STAFF_FOOD"), note="хлеб на кухню")
    gone = money(desk, "expense", "500", expense_category=article("OTHER"))
    reverse_document(gone.document, effective_date=DAY)
    rows = journal([desk.cash], START, DAY, direction="out")
    assert [row["money"].pk for row in rows] == [kept.pk]
    assert rows[0]["group"] == "Персонал"
    shown = journal([desk.cash], START, DAY, direction="out", cancelled=True)
    assert sorted(row["amount"] for row in shown) == [D("-500"), D("500"), D("1200")]


def test_the_report_puts_money_in_on_the_left_and_money_out_on_the_right(desk):
    money(desk, "income", "700", expense_category=article("OTHER_INCOME"))
    money(desk, "expense", "300", expense_category=article("OTHER"))
    period = {"date_from": "2026-12-01", "date_to": "2026-12-05"}
    page = desk.client.get(reverse("report_cashflow"), period).content.decode()
    main = page[page.index("<main") :]
    assert main.count("<table") == 2 and main.index(">Поступления</th>") < main.index(">Выбытие</th>")
    months = desk.client.get(reverse("report_cashflow"), {**period, "months": "1"}).content.decode()
    assert months[months.index("<main") :].count("<table") == 1


def test_journals_say_whether_a_document_is_posted_or_cancelled(desk):
    money(desk, "expense", "300", expense_category=article("OTHER"))
    gone = money(desk, "expense", "999", expense_category=article("OTHER"))
    reverse_document(gone.document, effective_date=DAY)
    period = {"account": desk.cash.pk, "date_from": "2026-12-01", "date_to": "2026-12-05"}
    page = desk.client.get(reverse("cash_out"), period).content.decode()
    assert page.count(">Проведён<") == 1 and ">Отменён<" not in page
    for name in ("cash_out", "cash_book"):
        page = desk.client.get(reverse(name), {**period, "cancelled": "1"}).content.decode()
        assert (page.count(">Проведён<"), page.count(">Отменён<"), page.count(">Отмена<")) == (1, 1, 1), name


def test_a_statement_marks_a_cancelled_payment(desk):
    paid = money(desk, "group-out", "500", party=desk.mpz)
    reverse_document(paid.document, effective_date=DAY)
    period = {"date_from": "2026-12-01", "date_to": "2026-12-05"}
    pages = (
        desk.client.get(reverse("report_debtor", args=[desk.mpz.pk]), period),
        desk.client.get(reverse("report_group"), {**period, "party": desk.mpz.pk}),
    )
    for page in pages:
        text = page.content.decode()
        assert ">Отменён<" in text and ">Отмена<" in text and ">Проведён<" not in text


def test_editing_a_transfer_to_a_company_of_the_group_changes_its_balance(desk):
    document = money(desk, "group-out", "500000", party=desk.mpz)
    update_money(document, account=desk.cash, amount="350000", effective_date=DAY, party=desk.mpz)
    assert group_balance(desk.mpz) == D("350000")


def test_cashier_pages_open_and_a_transfer_returns_to_the_journal(desk):
    money(desk, "group-out", "10000", party=desk.mpz, note="в кассу масла")
    money(desk, "income", "7000", expense_category=article("RENT_INCOME"))
    client = desk.client
    period = "date_from=01/12/2026&date_to=31/12/2026"
    for name in ("cash_in", "cash_out", "settlements", "report_cashflow", "settlement_opening"):
        assert client.get(f"{reverse(name)}?{period}").status_code == 200, name
    page = client.get(f"{reverse('cash_out')}?{period}&kind=group").content.decode()
    assert "в кассу масла" in page and "МПЗ" in page
    page = client.get(f"{reverse('cash_in')}?{period}").content.decode()
    assert "Аренда полученная" in page
    for name in ("group_out_create", "group_in_create", "loan_give", "loan_return", "loan_withhold", "income_create"):
        assert client.get(reverse(name)).status_code == 200, name
    assert "Собственник" in client.get(f"{reverse('expense_create')}?section=OWNER").content.decode()
    back = f"{reverse('cash_out')}?{period}"
    response = client.post(
        f"{reverse('group_out_create')}?{urlencode({'next': back})}",
        {"party": desk.feed.pk, "account": desk.cash.pk, "amount": "25000", "effective_date": "05/12/2026"},
    )
    assert response.status_code == 302 and response.url == back
    assert group_balance(desk.feed) == D("25000")
    page = client.get(f"{reverse('settlements')}?party={desk.feed.pk}&lane=GROUP").content.decode()
    assert "Комбикорм" in page and "25 000" in page


def test_an_opening_balance_with_a_company_of_the_group_and_a_loan(desk):
    response = desk.client.post(
        reverse("settlement_opening"),
        {"lane": "GROUP", "party": desk.mpz.pk, "side": "WE_OWE", "amount": "2000000", "effective_date": "01/01/2026"},
    )
    assert response.status_code == 302
    assert group_balance(desk.mpz) == D("-2000000")
    desk.client.post(
        reverse("settlement_opening"),
        {"lane": "LOAN", "party": desk.worker.pk, "side": "THEY_OWE", "amount": "15000", "effective_date": "01/01/2026"},
    )
    assert loan_balance(desk.worker) == D("15000")
    refused = desk.client.post(
        reverse("settlement_opening"),
        {"lane": "GROUP", "party": desk.worker.pk, "side": "THEY_OWE", "amount": "1", "effective_date": "01/01/2026"},
    )
    assert refused.status_code == 200
    assert money_balance(desk.cash) == D("1000000")
