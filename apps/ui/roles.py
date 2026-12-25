"""Who may do what in the workplace: rights, and roles made of them.

A right is one area of work: the cash desk, the bank, purchases, the warehouse. Every page in
apps/ui/urls.py names the right it needs: page(SECTION, RIGHT, ...). A page answers 403 to a person
without that right, even by a direct link; the menu, the tabs and «Создать» leave it out.

A role is a job: a set of rights. Roles live here and are the same in every company, like the codes
of articles. A person gets a role by being put in the Django group with the role's code; a superuser
does that in /admin/. Several roles add up. A superuser has every right.

Business code (apps/finance, apps/inventory, ...) knows nothing of rights: it is called by pages,
commands and tests alike. Rights are checked here, at the door of the workplace.
"""

from dataclasses import dataclass

# ---- rights ----

OVERVIEW = "overview"
CASH = "cash"
BANK = "bank"
PURCHASE = "purchase"
PURCHASE_PRICES = "purchase_prices"
RECEIPT = "receipt"
STOCK = "stock"
ISSUE = "issue"
GROUP_STATEMENT = "group_statement"
SALES = "sales"
PRODUCTION = "production"
EDIT_RECIPES = "edit_recipes"
LAB = "lab"
PARTIES = "parties"
DIRECTORIES = "directories"

RIGHTS = {
    OVERVIEW: "Сводка руководителя: главная и «Итоги месяца»",
    CASH: "Касса: приход, расход, взнос в банк, подотчёт, займы",
    BANK: "Банк: оплаты со счёта, выписки, обмен валюты",
    PURCHASE: "Закупки: заказы, договоры, спецификации, поставки, отчёты по закупкам",
    PURCHASE_PRICES: "Закупочные цены и суммы в приёмках",
    RECEIPT: "Приёмка товара на склад",
    STOCK: "Склад: остатки и движения",
    ISSUE: "Склад: оформление расходных накладных",
    GROUP_STATEMENT: "Сверка предприятий: товары, касса и банк",
    SALES: "Продажи и долги покупателей",
    PRODUCTION: "Выпуск продукции",
    EDIT_RECIPES: "Создание и изменение рецептов",
    LAB: "Лаборатория",
    PARTIES: "Контрагенты: смотреть, добавлять, исправлять",
    DIRECTORIES: "Справочники и настройки: номенклатура, склады, кассы и счета, статьи, виды операций",
}



def any_of(*rights):
    """A page open to a person with any one of these rights."""
    for right in rights:
        if right not in RIGHTS:
            raise ValueError(f"Неизвестное право {right!r}.")
    return frozenset(rights)


# What a page may name instead of one right.
EVERYONE = frozenset({"*"})  # anyone with a role: the workplace and the home page
# Money pages: open to the cash desk and to the bank; which accounts each sees is
# apps/ui/access.money_kinds().
MONEY = any_of(CASH, BANK)
# «Дебиторы»: anyone who deals with debts; each sees the tabs of their own rights (apps/ui/analysis.py).
DEBTS = any_of(SALES, PURCHASE, CASH, BANK)


@dataclass(frozen=True)
class Role:
    name: str
    rights: frozenset
    # URL names the person finds in «Избранное» until they change it themselves
    # (apps/ui/favorites.py). A page the person cannot open here is left out.
    favorites: tuple = ()


# code (the Django group's name) → role
ROLES = {
    "boss": Role(
        "Руководитель",
        frozenset(RIGHTS),
        (
            "report_month",
            "finance_home",
            "cash_book",
            "sale_list",
            "customer_debts",
            "stock_list",
            "report_cashflow",
            "report_suppliers",
        ),
    ),
    "cashier": Role(
        "Кассир",
        frozenset({CASH, RECEIPT, STOCK, ISSUE, SALES, PRODUCTION, EDIT_RECIPES, PARTIES}),
        (
            "cash_in",
            "cash_out",
            "cash_book",
            "accountable_list",
            "deposit_create",
            "sale_list",
            "customer_debts",
            "receipt_list",
            "production_list",
            "stock_list",
        ),
    ),
    "operator": Role(
        "Оператор",
        frozenset({BANK, PURCHASE, PURCHASE_PRICES, RECEIPT, STOCK, ISSUE, PARTIES}),
        (
            "purchase_list",
            "materials_monitor",
            "shipment_list",
            "receipt_list",
            "bank_statements",
            "cash_in",
            "cash_out",
            "payment_create",
            "report_suppliers",
            "stock_list",
        ),
    ),
}


def needed(right):
    """A page's right as a set: one right, MONEY (either) or EVERYONE."""
    if isinstance(right, frozenset):
        return right
    if right not in RIGHTS:
        raise ValueError(f"Неизвестное право {right!r}.")
    return frozenset({right})
