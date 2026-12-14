"""Sidebar sections, 1C «Такси» style: a section, its lists, and what can be created there.

Each entry is (url name, label). The active section comes from templatetags.ui_format.current_section.
A page of a company section that is off here, or that the person has no right to
(apps/ui/sections.py), is left out; a menu section with nothing left disappears.
"""

from django.urls import NoReverseMatch, reverse

from apps.ui.sections import page_allowed

SECTIONS = [
    {"key": "dashboard", "label": "Главная", "icon": "home", "items": [("dashboard", "Обзор")]},
    {
        "key": "wheat",
        "label": "Закупка сырья",
        "icon": "wheat",
        "items": [
            ("wheat_summary", "Свод"),
            ("specification_list", "Спецификации"),
            ("shipment_list", "Поставки и вагоны"),
            ("contract_list", "Договоры"),
        ],
        "create": [("specification_start", "Спецификация"), ("shipment_create", "Поставка")],
    },
    {
        "key": "goods",
        "label": "Закупка товаров",
        "icon": "box",
        "items": [("materials_monitor", "Мониторинг"), ("purchase_list", "Заказы"), ("receipt_list", "Приёмки")],
        "create": [("purchase_create", "Заказ"), ("receipt_create", "Приёмка")],
    },
    {
        "key": "production",
        "label": "Производство",
        "icon": "factory",
        "items": [("production_list", "Выпуск продукции")],
        "create": [("production_create", "Выпуск за день")],
    },
    {
        "key": "lab",
        "label": "Лаборатория",
        "icon": "flask",
        "items": [("lab_wagons", "Анализы вагонов"), ("lab_flour", "Контроль муки")],
    },
    {
        "key": "sales",
        "label": "Продажи",
        "icon": "cart",
        "items": [("sale_list", "Продажи и отгрузки"), ("customer_debts", "Покупатели и долги")],
        "create": [("sale_create", "Продажа")],
    },
    {
        "key": "finance",
        "label": "Финансы",
        "icon": "wallet",
        "items": [
            ("cash_in", "Поступления в кассу"),
            ("cash_out", "Расходы из кассы"),
            ("cash_book", "Кассовая книга"),
            ("settlements", "Займы и предприятия группы"),
            ("bank_statements", "Выписки банка"),
            ("accountable_list", "Подотчёт"),
            ("finance_home", "Журнал денег"),
            ("cash_list", "Кассы"),
            ("bank_list", "Банковские счета"),
        ],
        "create": [
            ("customer_receipt_create", "Поступление от покупателя"),
            ("income_create", "Прочее поступление"),
            ("expense_create", "Расход по статье"),
            ("payment_create", "Оплата поставщику"),
            ("group_out_create", "Передача предприятию группы"),
            ("group_in_create", "Поступление от предприятия группы"),
            ("loan_give", "Выдача займа"),
            ("loan_return", "Возврат займа"),
            ("shipment_expense_create", "Расход по поставке"),
            ("accountable_issue", "Выдача под отчёт"),
            ("deposit_create", "Взнос наличных в банк"),
            ("transfer_create", "Перевод между счетами"),
            ("convert_create", "Конвертация"),
        ],
    },
    {
        "key": "stock",
        "label": "Склад",
        "icon": "stack",
        "items": [("stock_list", "Остатки"), ("move_list", "Движения")],
    },
    {
        "key": "reports",
        "label": "Отчёты",
        "icon": "chart",
        "items": [
            ("report_cashflow", "Движение денег"),
            ("report_money", "Остатки денег"),
            ("report_procurement", "Закупки"),
            ("report_shipments", "Поставки"),
            ("report_suppliers", "Долги поставщикам"),
        ],
    },
    {
        "key": "directories",
        "label": "Справочники",
        "icon": "book",
        "items": [
            ("directory_home", "Все справочники"),
            ("product_list", "Номенклатура"),
            ("party_list", "Контрагенты"),
            ("warehouse_list", "Склады"),
        ],
    },
]


def _link(name, label, current, user):
    if not page_allowed(name, user):
        return None
    try:
        url = reverse(name)
    except NoReverseMatch:
        return None
    return {"url": url, "label": label, "active": name == current}


def sidebar(active_section, current_name, user):
    sections = []
    for section in SECTIONS:
        items = [link for link in (_link(n, label, current_name, user) for n, label in section["items"]) if link]
        create = [
            link for link in (_link(n, label, current_name, user) for n, label in section.get("create", [])) if link
        ]
        if not items and not create:
            continue
        sections.append(
            {
                "key": section["key"],
                "label": section["label"],
                "icon": section["icon"],
                "url": (items or create)[0]["url"],
                "active": section["key"] == active_section,
                "items": items,
                "create": create,
            }
        )
    return sections
