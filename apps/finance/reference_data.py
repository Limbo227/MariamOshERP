"""The standard money directories: kinds of operations and expense articles.

A kind of operation says how money moves and which debts change.
An expense article only says what the money was spent on; it never changes a posting.
"""

# code, name, effect, from, to
CASH_OPERATIONS = (
    ("receive-customer", "Поступление от покупателя", "RECEIVE_FROM_PARTY", "", ""),
    ("pay-supplier", "Оплата поставщику", "PAY_PARTY", "", ""),
    ("expense", "Расход по статье", "PAY_EXPENSE", "", ""),
    ("shipment-expense", "Расход по поставке", "SHIPMENT_EXPENSE", "", ""),
    ("deposit-to-bank", "Взнос наличных в банк", "TRANSFER", "CASH", "BANK"),
    ("withdraw-from-bank", "Снятие наличных из банка", "TRANSFER", "BANK", "CASH"),
    ("transfer-bank", "Перевод между банковскими счетами", "TRANSFER", "BANK", "BANK"),
    ("convert", "Обмен валюты", "CONVERT", "", ""),
    ("accountable-advance", "Выдача под отчёт", "ACCOUNTABLE", "", ""),
    ("accountable-return", "Возврат подотчёта", "ACCOUNTABLE_RETURN", "", ""),
)

# code, name, what goes there
EXPENSE_CATEGORIES = (
    ("SALARY", "Зарплата", "Зарплата и авансы сотрудникам"),
    ("TAX", "Налоги и взносы", "Налоги, НДС, страховые взносы, сборы"),
    ("BANK", "Банковская комиссия", "Комиссии банка за переводы, ведение счёта, SMS"),
    ("UTILITIES", "Коммунальные услуги и связь", "Электричество, вода, канализация, телефон, интернет"),
    ("FUEL", "ГСМ", "Бензин, дизель, масла"),
    ("HOUSEHOLD", "Хозяйственные расходы", "Ремонт, запчасти, мелкие покупки для предприятия"),
    ("RAIL", "Железная дорога", "Тариф и услуги железной дороги по поставке"),
    ("TRANSPORT", "Перевозка", "Автоперевозка, экспедитор, разгрузка"),
    ("OTHER", "Прочие расходы", "Всё, что не подходит под другие статьи"),
)


def seed_cash_operations(model):
    for code, name, effect, source, destination in CASH_OPERATIONS:
        model.objects.update_or_create(
            code=code,
            defaults={
                "name": name,
                "effect": effect,
                "source_kind": source,
                "destination_kind": destination,
                "active": True,
            },
        )


def seed_expense_categories(model):
    for code, name, description in EXPENSE_CATEGORIES:
        model.objects.update_or_create(
            code=code,
            defaults={"name": name, "description": description, "active": True},
        )


def seed_shipment_operation(model):
    """Kept for migration 0008, which seeded only this operation."""
    model.objects.update_or_create(
        code="shipment-expense",
        defaults={"name": "Расход поставки", "effect": "SHIPMENT_EXPENSE", "active": True},
    )
