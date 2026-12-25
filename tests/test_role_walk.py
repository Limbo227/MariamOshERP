"""Each role clicks through the whole workplace the way a person would.

From the top bar, its panels and «Избранное» into every list, document and report reachable by a
link. No page may fail, and no link may lead to a page the person may not open: a link that ends
in «Нет доступа» is a mistake in a menu, a tab or a «⋮» menu. A money document the person may not
handle (apps/ui/access.may_handle_money) is not linked either.

The company has one document of each everyday kind, so the walk reaches their pages.
"""

import re
from collections import Counter, deque
from datetime import date
from decimal import Decimal
from html import unescape
from urllib.parse import urlsplit

import pytest
from django.contrib.auth.models import Group
from django.urls import Resolver404, resolve

from apps.core.models import Organization, Party, User
from apps.core.services import record_opening
from apps.finance.models import CashOperation, ExpenseCategory, MoneyAccount, MoneyDocument
from apps.finance.services import record_money
from apps.inventory.issues import Op, save_issue
from apps.inventory.models import (
    Product,
    ProductCategory,
    StorageLocation,
    Warehouse,
    WriteOffArticle,
)
from apps.inventory.services import record_receipt
from apps.procurement.services import record_purchase
from apps.sales.services import sell_and_ship
from apps.ui.access import may_handle_money
from apps.ui.sections import page_allowed

pytestmark = pytest.mark.django_db

DAY = date(2026, 12, 5)
# Pages that change something on a plain GET or give a file: the walk does not open them.
SKIPPED = re.compile(r"(delete|toggle|reverse|status|skip|reopen|export|print|favorite|check_)")
LINK = re.compile(r'(?:href|data-href|data-url)="(/[^"#]*)"')
OUTSIDE = ("/static/", "/admin/", "/login/", "/logout/")
# The same kind of page (a document, a filter of a list) is opened at most this many times.
PER_PAGE = 3


@pytest.fixture
def company(db):
    Organization.objects.create(legal_name="Дан-Юг")
    cash = MoneyAccount.objects.create(name="Касса", kind=MoneyAccount.Kind.CASH)
    bank = MoneyAccount.objects.create(name="Мбанк", kind=MoneyAccount.Kind.BANK)
    raw = Warehouse.objects.create(code="raw", name="Склад сырья", kind=Warehouse.Kind.RAW)
    finished = Warehouse.objects.create(code="fg", name="Склад готовой продукции", kind=Warehouse.Kind.FINISHED)
    sack_bin = StorageLocation.objects.create(warehouse=raw, name="Мешки")
    flour_bin = StorageLocation.objects.create(warehouse=finished, name="Мука")
    sack = Product.objects.create(sku="SACK-50", name="Мешок 50 кг", category=ProductCategory.objects.get(code="SACK"), unit="PCS")
    flour = Product.objects.create(
        sku="FLOUR-50",
        name="Мука в/с 50 кг",
        category=ProductCategory.objects.get(code="FLOUR"),
        unit=Product.Unit.KG,
        package_kg=Decimal("50"),
        sack=sack,
    )
    customer = Party.objects.create(name="Магазин «Береке»", is_customer=True)
    supplier = Party.objects.create(name="Поставщик мешков", is_supplier=True)
    group = Party.objects.create(name="Комбикорм", is_group=True)
    record_opening(
        effective_date=date(2026, 11, 30),
        money=[{"account": cash, "amount": "500000"}, {"account": bank, "amount": "900000"}],
        stock=[
            {"product": flour, "location": flour_bin, "quantity": "5000", "bags": 100},
            {"product": sack, "location": sack_bin, "quantity": "100"},
        ],
    )
    order = record_purchase(
        supplier=supplier, effective_date=DAY, lines=[{"product": sack, "quantity": Decimal("1000"), "price": Decimal("23")}]
    )
    record_receipt(
        supplier=supplier,
        warehouse=raw,
        effective_date=DAY,
        lines=[{"product": sack, "quantity": Decimal("400"), "purchase_line": order.lines.get()}],
    )
    sell_and_ship(customer=customer, effective_date=DAY, lines=[{"product": flour, "count": "20", "price": "2150"}])

    def money(code, account, amount, **more):
        record_money(operation=CashOperation.objects.get(code=code), account=account, amount=amount, effective_date=DAY, **more)

    money("receive-customer", cash, "20000", party=customer)
    money("expense", cash, "1500", expense_category=ExpenseCategory.objects.get(code="FUEL"))
    money("pay-supplier", bank, "5000", party=supplier)
    money("deposit-to-bank", cash, "10000", counter_account=bank)
    money("group-out", cash, "3000", party=group)
    money("group-in", bank, "7000", party=group)

    issue = {"effective_date": DAY, "actor": None}
    save_issue(
        operation=Op.GROUP, warehouse=finished, customer=group, currency="KGS",
        lines=[{"product": flour, "quantity": Decimal("500"), "price": Decimal("36")}], **issue,
    )
    save_issue(
        operation=Op.WRITE_OFF, warehouse=raw, article=WriteOffArticle.objects.get(name="Брак"),
        lines=[{"product": sack, "quantity": Decimal("5")}], **issue,
    )


def walk(client, user):
    """Open every page reachable by links. Returns the pages opened by name and what went wrong."""
    queue = deque(["/", "/home/"])
    seen, opened, problems = set(), Counter(), []
    while queue:
        url = queue.popleft()
        if url in seen:
            continue
        seen.add(url)
        try:
            match = resolve(urlsplit(url).path)
        except Resolver404:
            problems.append(f"{url}: такой страницы нет")
            continue
        name = match.url_name
        if not name or SKIPPED.search(name) or opened[name] >= PER_PAGE:
            continue
        opened[name] += 1
        # The workplace itself is a whole window; every other page opens inside one.
        dest = "document" if name == "workspace" else "iframe"
        response = client.get(url, HTTP_SEC_FETCH_DEST=dest)
        if response.status_code >= 500:
            problems.append(f"{url}: ошибка {response.status_code}")
            continue
        if response.status_code == 403:
            problems.append(f"{url}: ссылка ведёт на «Нет доступа»")
            continue
        if response.status_code in (301, 302):
            queue.append(response.url)
            continue
        if response.status_code != 200 or "text/html" not in response.get("Content-Type", ""):
            continue
        for link in LINK.findall(response.content.decode("utf-8", "replace")):
            link = unescape(link)
            if link.startswith(OUTSIDE):
                continue
            try:
                target = resolve(urlsplit(link).path)
            except Resolver404:
                problems.append(f"{name}: ссылка на несуществующую страницу {link}")
                continue
            if target.url_name and not page_allowed(target.url_name, user):
                problems.append(f"{name}: ссылка на закрытую страницу {target.url_name}")
                continue
            if target.url_name == "money_detail":
                document = MoneyDocument.objects.select_related("operation", "account", "counter_account").get(
                    pk=target.kwargs["pk"]
                )
                if not may_handle_money(user, document):
                    problems.append(f"{name}: ссылка на чужой денежный документ {document.operation.code}")
                    continue
            queue.append(link)
    return opened, problems


def walker(client, login, *roles):
    user = User.objects.create_user(login, first_name=login.capitalize())
    for code in roles:
        user.groups.add(Group.objects.get(name=code))
    client.force_login(user)
    return user


def test_the_cashier_walks_the_workplace_without_dead_ends(client, company):
    opened, problems = walk(client, walker(client, "kassir", "cashier"))
    assert problems == []
    for name in ("cash_in", "cash_out", "cash_book", "money_detail", "receipt_detail", "stock_list", "deposit_create", "issue_create", "issue_detail"):
        assert opened[name], name
    assert not opened["bank_statements"] and not opened["purchase_list"]


def test_the_operator_walks_the_workplace_without_dead_ends(client, company):
    opened, problems = walk(client, walker(client, "oper", "operator"))
    assert problems == []
    for name in ("purchase_list", "purchase_detail", "receipt_detail", "bank_statements", "payment_create", "money_detail", "issue_create", "issue_detail"):
        assert opened[name], name
    assert not opened["sale_list"] and not opened["deposit_create"]


def test_the_boss_walks_the_workplace_without_dead_ends(client, company):
    opened, problems = walk(client, walker(client, "boss", "boss"))
    assert problems == []
    assert opened["sale_detail"] and opened["purchase_detail"] and opened["money_detail"]
    assert opened["issue_detail"] and opened["article_list"] and opened["report_group"]
