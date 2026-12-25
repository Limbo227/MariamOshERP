"""Standalone issues, no change to sale shipments, and read-only group reconciliation."""

from datetime import date, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.core.models import AuditEntry, Document, Organization, Party, User
from apps.core.services import record_opening, reverse_document
from apps.finance.debtors import group_statement
from apps.finance.models import Allocation, CashOperation, MoneyAccount, MoneyMove, OpenItem
from apps.finance.queries import item_remaining
from apps.finance.services import record_money
from apps.inventory.invoices import record_invoice
from apps.inventory.issues import Op, issue_action, save_issue
from apps.inventory.models import (
    GoodsIssue,
    Product,
    ProductCategory,
    StockMove,
    StorageLocation,
    Warehouse,
    WriteOffArticle,
)
from apps.inventory.queries import stock_qty
from apps.inventory.services import record_issue, repost_issue
from apps.sales.models import Sale

pytestmark = pytest.mark.django_db
DAY = date(2026, 12, 10)
BEFORE = DAY - timedelta(days=1)
AFTER = DAY + timedelta(days=1)


@pytest.fixture
def shop(client):
    Organization.objects.create(legal_name="Север")
    user = User.objects.create_user("chief")
    user.groups.add(Group.objects.get(name="boss"))
    client.force_login(user)
    party = Party.objects.create(name="Юг", is_supplier=True, is_group=True, is_customer=True)
    store = Warehouse.objects.create(
        code="fg", name="Готовая продукция", kind=Warehouse.Kind.FINISHED
    )
    raw = Warehouse.objects.create(code="raw", name="Элеватор")
    flour = Product.objects.create(
        name="Барс 50",
        sku="B50",
        unit="BAG",
        unit_weight_kg=50,
        category=ProductCategory.objects.get(code="FLOUR"),
    )
    grain = Product.objects.create(
        name="Пшеница", sku="GR", unit="KG", category=ProductCategory.objects.get(code="WHEAT")
    )
    sack = Product.objects.create(
        name="Мешок", sku="S", unit="PCS", category=ProductCategory.objects.get(code="SACK")
    )
    cash = MoneyAccount.objects.create(name="Касса", kind="CASH")
    bank = MoneyAccount.objects.create(name="Банк", kind="BANK")
    record_opening(
        effective_date=BEFORE,
        stock=[
            {"location": store.locations.get(), "product": flour, "quantity": "1000"},
            {"location": raw.locations.get(), "product": grain, "quantity": "300000"},
            {"location": raw.locations.get(), "product": sack, "quantity": "100"},
        ],
        money=[{"account": cash, "amount": "500000"}, {"account": bank, "amount": "500000"}],
    )
    return SimpleNamespace(**locals(), article=WriteOffArticle.objects.get(name="Подарки"))


def transfer(shop, qty=500, price=1800, **more):
    return save_issue(
        operation=Op.GROUP,
        warehouse=shop.store,
        customer=shop.party,
        actor=shop.user,
        currency="KGS",
        effective_date=DAY,
        lines=[{"product": shop.flour, "quantity": qty, "price": price}],
        **more,
    )


def money(shop, code, account, amount):
    return record_money(
        operation=CashOperation.objects.get(code=code),
        account=account,
        amount=amount,
        party=shop.party,
        actor=shop.user,
        effective_date=DAY,
    )


def test_independent_claim_and_cash_flow_counted_once(shop):
    issue = transfer(shop)
    assert not Sale.objects.exists()
    assert stock_qty(shop.flour)[0] == 500
    assert not issue.document.money_moves.exists()
    debt = issue.document.open_items.get()
    assert (debt.lane, debt.side, debt.amount) == ("RECEIVABLE", "THEY_OWE", 900000)
    receipt = record_invoice(
        supplier=shop.party,
        invoice_number="A-125",
        currency="KGS",
        effective_date=DAY,
        warehouse=shop.store,
        lines=[{"product": shop.flour, "quantity": 600, "price": 1800}],
    )
    money(shop, "group-out", shop.cash, 100000)
    money(shop, "group-out", shop.bank, 200000)
    money(shop, "group-in", shop.cash, 50000)
    money(shop, "group-in", shop.bank, 30000)
    record_money(
        operation=CashOperation.objects.get(code="deposit-to-bank"),
        account=shop.cash,
        counter_account=shop.bank,
        amount=500,
        effective_date=DAY,
    )
    money(shop, "loan-give", shop.cash, 900)
    assert item_remaining(debt) == 900000
    assert item_remaining(receipt.document.open_items.get()) == 1080000
    models = (Document, OpenItem, Allocation, StockMove, MoneyMove, AuditEntry)
    counts = [m.objects.count() for m in models]
    url = reverse("report_group")
    params = dict(party=shop.party.pk, date_from=DAY, date_to=DAY)
    page = shop.client.get(url, params)
    assert page.status_code == 200
    assert page.context["closing"] == 40000
    assert page.context["totals"] == {
        "money_out": 300000,
        "money_in": 80000,
        "cash_out": 100000,
        "cash_in": 50000,
        "bank_out": 200000,
        "bank_in": 30000,
        "goods_out": 900000,
        "goods_in": 1080000,
    }
    assert len(page.context["rows"]) == 6
    assert reverse("issue_detail", args=[issue.pk]) in page.content.decode()
    assert reverse("receipt_detail", args=[receipt.pk]) in page.content.decode()
    csv = shop.client.get(url, {**params, "export": "csv", "mode": "money"}).content.decode()
    assert "40000" in csv and issue.document.number not in csv and "Банк" in csv
    assert shop.client.post(url, params).status_code == 405
    assert [m.objects.count() for m in models] == counts
    assert group_statement(shop.party, AFTER, AFTER, "KGS")[:3] == (40000, [], 40000)
    assert group_statement(shop.party, DAY, AFTER, "USD")[:3] == (0, [], 0)


def test_draft_post_change_undo_repost_reverse(shop):
    issue = transfer(shop, post=False)
    assert not issue.document.stock_moves.exists() and not issue.document.open_items.exists()
    issue = repost_issue(issue, actor=shop.user)
    with pytest.raises(ValidationError):
        repost_issue(issue)
    with pytest.raises(ValidationError):
        transfer(shop, qty=1500, previous=issue, revision=issue.revision)
    assert stock_qty(shop.flour)[0] == 500
    assert issue.document.open_items.get().amount == 900000
    number = issue.document.number
    issue = transfer(shop, qty=200, previous=issue, revision=issue.revision)
    assert issue.document.number == number and issue.document.open_items.get().amount == 360000
    assert stock_qty(shop.flour)[0] == 800
    issue = issue_action(issue, "unpost", actor=shop.user, revision=issue.revision)
    assert stock_qty(shop.flour)[0] == 1000 and not issue.document.open_items.exists()
    issue = repost_issue(issue)
    issue_action(
        issue, "reverse", revision=issue.revision, actor=shop.user, day=AFTER, note="Ошибка"
    )
    assert stock_qty(shop.flour)[0] == 1000
    assert item_remaining(issue.document.open_items.get()) == 0
    opening, rows, closing, totals = group_statement(shop.party, AFTER, AFTER, "KGS")
    assert (opening, closing, totals["goods_out"]) == (360000, 0, -360000)
    assert rows[0]["source"] == issue.document_id
    assert shop.client.get(reverse("issue_edit", args=[issue.pk])).status_code == 404


def test_duplicate_submission_shortage_and_paid_claim(shop):
    token = uuid4()
    issue = transfer(shop, submission=token)
    with pytest.raises(ValidationError, match="уже сохранена"):
        transfer(shop, submission=token)
    assert GoodsIssue.objects.count() == 1
    money(shop, "receive-customer", shop.cash, 100)
    for action in ("delete", "unpost", "reverse"):
        with pytest.raises(ValidationError, match="зачёт"):
            issue_action(
                issue, action, actor=shop.user, revision=issue.revision, note="Ошибка", day=DAY
            )
    assert stock_qty(shop.flour)[0] == 500
    assert item_remaining(issue.document.open_items.get()) == 899900


def test_history_locations_and_nonfinancial_write_off(shop):
    place = StorageLocation.objects.create(warehouse=shop.raw, name="Второе место")
    record_opening(
        effective_date=DAY, stock=[{"product": shop.sack, "location": place, "quantity": 40}]
    )
    data = dict(operation=Op.WRITE_OFF, actor=shop.user, article=shop.article, warehouse=shop.raw)
    later = save_issue(**data, effective_date=AFTER, lines=[{"product": shop.sack, "quantity": 80}])
    for row in (
        {"quantity": 21},
        {"quantity": "0.5"},
        {"quantity": 1, "location": shop.store.locations.get()},
    ):
        with pytest.raises(ValidationError):
            save_issue(
                **data,
                effective_date=DAY,
                lines=[{"product": shop.grain, "quantity": 100}, {"product": shop.sack, **row}],
            )
        assert stock_qty(shop.grain)[0] == 300000
    issue = save_issue(
        **data,
        effective_date=DAY,
        recipient="Школа",
        lines=[
            {"product": shop.sack, "quantity": 10, "location": place},
            {
                "product": shop.sack,
                "quantity": 20,
                "location": shop.raw.locations.get(name="Основное"),
            },
        ],
    )
    assert stock_qty(shop.sack)[0] == 30 and stock_qty(shop.sack, place)[0] == 30
    assert not OpenItem.objects.exists() and not issue.document.money_moves.exists()
    issue_action(later, "delete", actor=shop.user, revision=later.revision)
    assert stock_qty(shop.sack)[0] == 110
    assert AuditEntry.objects.filter(
        document_number=later.document.number, action="DELETED"
    ).exists()


@pytest.mark.section("mill_feed")
def test_mill_number_and_grain_only(shop):
    data = dict(
        operation=Op.MILL,
        actor=shop.user,
        source_number=" Э-10 ",
        effective_date=DAY,
        warehouse=shop.raw,
        lines=[{"product": shop.grain, "quantity": 100000}],
    )
    issue = save_issue(**data)
    assert stock_qty(shop.grain)[0] == 200000
    assert not issue.document.open_items.exists() and not issue.document.money_moves.exists()
    with pytest.raises(ValidationError, match="уже есть"):
        save_issue(**{**data, "source_number": "э-10"})
    with pytest.raises(ValidationError, match="зерно"):
        save_issue(
            **{**data, "source_number": "12", "lines": [{"product": shop.sack, "quantity": 1}]}
        )
    assert stock_qty(shop.grain)[0] == 200000


def test_journal_cannot_mutate_sales_or_imports(shop, settings):
    old = record_issue(
        customer=shop.party,
        warehouse=shop.store,
        effective_date=DAY,
        lines=[{"product": shop.flour, "quantity": 1}],
    )
    for name in ("issue_detail", "issue_edit", "issue_action"):
        assert (
            shop.client.post(reverse(name, args=[old.pk]), {"action": "delete"}).status_code == 404
        )
    assert old.document.number not in shop.client.get(reverse("issue_list")).content.decode()
    settings.ERP_SECTIONS = {"raw", "warehouse_issues"}
    assert "MILL" not in dict(
        shop.client.get(reverse("issue_create")).context["form"].fields["operation"].choices
    )
    with pytest.raises(ValidationError):
        save_issue(
            operation=Op.MILL,
            actor=shop.user,
            warehouse=shop.raw,
            effective_date=DAY,
            source_number="1",
            lines=[{"product": shop.grain, "quantity": 1}],
        )
    settings.ERP_SECTIONS = {"raw"}
    for name in ("issue_list", "issue_create", "article_list", "report_group", "issue_balances"):
        assert shop.client.get(reverse(name)).status_code == 404
    assert stock_qty(shop.flour)[0] == 999


def test_issue_pages_and_directory_history(shop):
    url = reverse("issue_create")
    form = shop.client.get(url).context["form"]
    data = {
        "operation": "WRITE_OFF",
        "article": shop.article.pk,
        "recipient": "Школа",
        "warehouse": shop.store.pk,
        "effective_date": "10/12/2026",
        "action": "draft",
        "submission": form["submission"].value(),
        "revision": 0,
        "lines-TOTAL_FORMS": 1,
        "lines-INITIAL_FORMS": 0,
        "lines-0-product": shop.flour.pk,
        "lines-0-quantity": "12",
    }
    place = StorageLocation.objects.create(warehouse=shop.store, name="Второе место")
    assert f'<option value="{place.pk}">Второе место</option>' in shop.client.get(url).content.decode()
    assert shop.client.post(url, data).status_code == 302
    issue = GoodsIssue.objects.get()
    detail = reverse("issue_detail", args=[issue.pk])
    edit = reverse("issue_edit", args=[issue.pk])
    action = reverse("issue_action", args=[issue.pk])
    assert "Черновик" in shop.client.get(detail).content.decode()
    assert shop.client.get(edit).status_code == 200
    assert shop.client.post(action, {"action": "post", "revision": 1}).status_code == 302
    assert stock_qty(shop.flour)[0] == 988
    assert shop.client.post(action, {"action": "delete", "revision": 1}).status_code == 302
    assert stock_qty(shop.flour)[0] == 988
    assert "Школа" in shop.client.get(reverse("issue_list"), {"q": "Барс"}).content.decode()
    assert shop.client.get(
        reverse("issue_balances"), {"warehouse": shop.store.pk, "day": DAY}
    ).json()["stock"]
    assert shop.client.get(reverse("article_list")).status_code == 200
    assert (
        shop.client.post(reverse("article_create"), {"name": "Проба", "active": "on"}).status_code
        == 302
    )
    assert (
        shop.client.post(
            reverse("article_edit", args=[shop.article.pk]), {"name": "Изменено"}
        ).status_code
        == 302
    )
    shop.client.post(reverse("article_delete", args=[shop.article.pk]))
    shop.article.refresh_from_db()
    assert not shop.article.active
    assert "Подарки" in shop.client.get(detail).content.decode()
    assert "Изменено" not in shop.client.get(url).content.decode()


def test_roles_and_cash_reversal(shop):
    payment = money(shop, "group-in", shop.cash, 2000)
    reverse_document(payment.document, effective_date=AFTER)
    opening, rows, closing, totals = group_statement(shop.party, AFTER, AFTER, "KGS")
    assert (opening, closing, totals["money_in"], totals["cash_in"]) == (-2000, 0, -2000, -2000)
    for role in ("cashier", "operator"):
        shop.user.groups.set([Group.objects.get(name=role)])
        assert shop.client.get(reverse("issue_create")).status_code == 200
        assert (
            shop.client.get(
                reverse("report_group"), {"party": shop.party.pk, "export": "csv"}
            ).status_code
            == 403
        )
        assert shop.client.post(reverse("article_create"), {"name": "Ошибка"}).status_code == 403
