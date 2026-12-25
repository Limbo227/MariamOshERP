"""The workplace menu, like 1C «Такси».

Blocks sit on the top bar of the workplace (templates/ui/workspace.html). A click on a block opens
its panel: groups of lists, each with what can be created there. «Избранное» on the left is the
person's own (apps/ui/favorites.py). A page opened on its own shows the same blocks in its sidebar.

Each link is (url name, label). A page of a company section that is off here, or that the person has
no right to (apps/ui/sections.py), is left out; a group with nothing left goes, then a block.
"""

from django.urls import NoReverseMatch, reverse

from apps.ui.sections import page_allowed

BLOCKS = [
    {
        "key": "dashboard",
        "label": "Главное",
        "icon": "home",
        "groups": [{"label": "", "items": [("dashboard", "Начальная страница")]}],
    },
    {
        "key": "buying",
        "label": "Закупки",
        "icon": "box",
        "groups": [
            {
                "label": "Закупка сырья",
                "items": [
                    ("wheat_summary", "Свод по сырью"),
                    ("specification_list", "Спецификации"),
                    ("shipment_list", "Поставки и вагоны"),
                    ("contract_list", "Договоры"),
                ],
                "create": [("specification_start", "Спецификация"), ("shipment_create", "Поставка")],
            },
            {
                "label": "Закупка товаров",
                "items": [
                    ("materials_monitor", "Мониторинг материалов"),
                    ("purchase_list", "Заказы поставщикам"),
                    ("receipt_list", "Приёмки"),
                ],
                "create": [("purchase_create", "Заказ поставщику"), ("receipt_create", "Приёмка по заказу"), ("incoming_invoice", "Приходная накладная")],
            },
            {
                "label": "Отчёты",
                "items": [
                    ("report_procurement", "Закупки"),
                    ("report_shipments", "Поставки"),
                    ("report_suppliers", "Долги поставщикам"),
                ],
            },
        ],
    },
    {
        "key": "production",
        "label": "Производство",
        "icon": "factory",
        "groups": [
            {
                "label": "Выпуск",
                "items": [("production_list", "Выпуск продукции"), ("recipe_list", "Рецепты")],
                "create": [("production_create", "Выпуск за день")],
            },
        ],
    },
    {
        "key": "lab",
        "label": "Лаборатория",
        "icon": "flask",
        "groups": [{"label": "", "items": [("lab_wagons", "Анализы вагонов"), ("lab_flour", "Контроль муки")]}],
    },
    {
        "key": "sales",
        "label": "Продажи",
        "icon": "cart",
        "groups": [
            {
                "label": "Продажи",
                "items": [("sale_list", "Продажи и отгрузки"), ("customer_debts", "Покупатели и долги")],
                "create": [("sale_create", "Продажа")],
            },
            {"label": "Отчёты", "items": [("report_sales", "Продажи")]},
        ],
    },
    {
        "key": "stock",
        "label": "Склад",
        "icon": "stack",
        "groups": [
            {
                "label": "Склад",
                "items": [("stock_list", "Остатки"), ("move_list", "Движения"), ("receipt_list", "Приёмки"),
                          ("issue_list", "Расходные накладные")],
                "create": [("receipt_create", "Приёмка по заказу"), ("incoming_invoice", "Приходная накладная"),
                           ("issue_create", "Расходная накладная")],
            },
            {"label": "Отчёты", "items": [("report_stock", "Движение запасов")]},
        ],
    },
    {
        "key": "finance",
        "label": "Финансы",
        "icon": "wallet",
        "groups": [
            {
                "label": "Деньги",
                "items": [
                    ("cash_in", "Поступления в кассу"),
                    ("cash_out", "Расходы из кассы"),
                    ("cash_book", "Кассовая книга"),
                    ("finance_home", "Журнал денег"),
                ],
                "create": [
                    ("customer_receipt_create", "Поступление от покупателя"),
                    ("income_create", "Прочее поступление"),
                    ("expense_create", "Расход по статье"),
                    ("payment_create", "Оплата поставщику"),
                    ("shipment_expense_create", "Расход по поставке"),
                ],
            },
            {
                "label": "Касса",
                "items": [("accountable_list", "Подотчёт"), ("cash_list", "Кассы")],
                "create": [("accountable_issue", "Выдача под отчёт"), ("deposit_create", "Взнос наличных в банк")],
            },
            {
                "label": "Банк",
                "items": [("bank_statements", "Выписки банка"), ("bank_list", "Банковские счета")],
                "create": [("transfer_create", "Перевод между счетами"), ("convert_create", "Конвертация")],
            },
            {
                "label": "Займы и предприятия группы",
                "items": [("settlements", "Расчёты и займы")],
                "create": [
                    ("group_out_create", "Передача предприятию группы"),
                    ("group_in_create", "Поступление от предприятия группы"),
                    ("loan_give", "Выдача займа"),
                    ("loan_return", "Возврат займа"),
                ],
            },
            {
                "label": "Отчёты",
                "items": [("report_cashflow", "Денежный поток"), ("report_money", "Остатки денег"), ("report_debtors", "Дебиторы")],
            },
        ],
    },
    {
        "key": "reports",
        "label": "Отчёты",
        "icon": "chart",
        "groups": [
            {"label": "Руководителю", "items": [("report_month", "Итоги месяца")]},
            {"label": "Деньги", "items": [("report_cashflow", "Денежный поток"), ("report_money", "Остатки денег")]},
            {"label": "Расчёты", "items": [("report_debtors", "Дебиторы"), ("report_group", "Сверка предприятий"),
                                           ("customer_debts", "Покупатели и долги")]},
            {"label": "Продажи и склад", "items": [("report_sales", "Продажи"), ("report_stock", "Движение запасов")]},
            {
                "label": "Закупки",
                "items": [
                    ("report_procurement", "Закупки"),
                    ("report_shipments", "Поставки"),
                    ("report_suppliers", "Долги поставщикам"),
                ],
            },
        ],
    },
    {
        "key": "directories",
        "label": "Справочники",
        "icon": "book",
        "groups": [
            {
                "label": "Справочники",
                "items": [
                    ("directory_home", "Все справочники"),
                    ("product_list", "Номенклатура"),
                    ("party_list", "Контрагенты"),
                    ("warehouse_list", "Склады"),
                    ("article_list", "Статьи списания"),
                ],
            },
        ],
    },
]

# A page's fine section (templatetags.ui_format.current_section) → its block on the top bar.
BLOCK_OF_SECTION = {
    "dashboard": "dashboard",
    "wheat": "buying",
    "goods": "buying",
    "production": "production",
    "lab": "lab",
    "sales": "sales",
    "stock": "stock",
    "finance": "finance",
    "reports": "reports",
    "directories": "directories",
}

# The money lists show a cashier the cash desks and the bank its accounts (apps/ui/access.money_kinds),
# so their names follow: (cash desks only or both, bank accounts only).
MONEY_WORDS = {
    "cash_in": ("Поступления в кассу", "Поступления на счета"),
    "cash_out": ("Расходы из кассы", "Списания со счетов"),
    "cash_book": ("Кассовая книга", "Движение по счетам"),
}


def money_word(name, user, label=None):
    """The name of a money list for this person: a cash word, or a bank word for the bank alone."""
    from apps.finance.models import MoneyAccount
    from apps.ui.access import money_kinds

    words = MONEY_WORDS.get(name)
    if words is None:
        return label
    return words[1] if money_kinds(user) == {MoneyAccount.Kind.BANK} else words[0]


def _labels():
    labels = {}
    for block in BLOCKS:
        for group in block["groups"]:
            for name, label in group["items"] + group.get("create", []):
                labels.setdefault(name, label)
    return labels


LABELS = _labels()
# Pages that make a new document: «Избранное» marks them with «+», like «Создать» in the panels.
CREATE_NAMES = {name for block in BLOCKS for group in block["groups"] for name, _label in group.get("create", [])}


def menu_label(name, user):
    """A page's name as the menu shows it to this person, or None for a page outside the menu."""
    label = LABELS.get(name)
    return money_word(name, user, label) if label else None


def _link(name, label, current, user):
    if not page_allowed(name, user):
        return None
    try:
        url = reverse(name)
    except NoReverseMatch:
        return None
    return {"name": name, "url": url, "label": money_word(name, user, label), "active": name == current}


def blocks(user, current_name=None, active_block=None):
    """The blocks this person may use, each with its groups of lists and «Создать»."""
    result = []
    for block in BLOCKS:
        groups = []
        for group in block["groups"]:
            items = [link for link in (_link(n, label, current_name, user) for n, label in group["items"]) if link]
            create = [
                link for link in (_link(n, label, current_name, user) for n, label in group.get("create", [])) if link
            ]
            if items or create:
                groups.append({"label": group["label"], "items": items, "create": create})
        if not groups:
            continue
        links = [link for group in groups for link in group["items"] + group["create"]]
        result.append(
            {
                "key": block["key"],
                "label": block["label"],
                "icon": block["icon"],
                "url": links[0]["url"],
                # A block with one page opens it at once; others open their panel.
                "direct": len(links) == 1,
                "active": block["key"] == active_block,
                "groups": groups,
            }
        )
    return result


def _unique(links):
    seen = set()
    kept = []
    for link in links:
        if link["url"] not in seen:
            seen.add(link["url"])
            kept.append(link)
    return kept


def sidebar(active_section, current_name, user):
    """The blocks for a page opened on its own and for the home page: each with all its lists in one column."""
    active = BLOCK_OF_SECTION.get(active_section, active_section)
    sections = []
    for block in blocks(user, current_name, active):
        items = _unique([link for group in block["groups"] for link in group["items"]])
        create = _unique([link for group in block["groups"] for link in group["create"]])
        sections.append({**block, "items": items, "create": create})
    return sections
