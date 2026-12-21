"""The standard money directories: kinds of operations, groups of articles and the articles.

A kind of operation says how money moves and which debts change.
An article only says what the money was spent on, or where other money came from;
it never changes a posting. Its group decides the part of the money report it falls in.

The codes are the same in every company. A new one is added here, and a migration seeds it.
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
    ("transfer-cash", "Перемещение между кассами", "TRANSFER", "CASH", "CASH"),
    ("convert", "Обмен валюты", "CONVERT", "", ""),
    ("accountable-advance", "Выдача под отчёт", "ACCOUNTABLE", "", ""),
    ("accountable-return", "Возврат подотчёта", "ACCOUNTABLE_RETURN", "", ""),
    ("group-out", "Передача предприятию группы", "GROUP_OUT", "", ""),
    ("group-in", "Поступление от предприятия группы", "GROUP_IN", "", ""),
    ("loan-give", "Выдача займа", "LOAN_OUT", "", ""),
    ("loan-return", "Возврат займа", "LOAN_IN", "", ""),
    ("loan-withhold", "Удержание займа из зарплаты", "LOAN_WITHHOLD", "", ""),
    ("income", "Прочее поступление", "INCOME", "", ""),
    ("loan-take", "Получение кредита или займа", "BORROW", "", ""),
    ("loan-repay", "Погашение кредита или займа", "REPAY", "", ""),
)

# code, name, section of the money report
EXPENSE_GROUPS = (
    ("staff", "Персонал", "OPERATING"),
    ("production", "Производство", "OPERATING"),
    ("logistics", "Перевозка и вагоны", "OPERATING"),
    ("vehicles", "Транспорт и техника", "OPERATING"),
    ("admin", "Администрация", "OPERATING"),
    ("household", "Хозяйство и территория", "OPERATING"),
    ("tax", "Налоги и взносы", "OPERATING"),
    ("taxes", "Банк, проценты, штрафы", "OPERATING"),
    ("hospitality", "Представительские и помощь", "OPERATING"),
    ("other", "Прочие расходы", "OPERATING"),
    ("neighbors", "Соседние предприятия", "OPERATING"),
    ("investment", "Вложения", "INVESTMENT"),
    ("owner", "Собственник", "OWNER"),
    ("income", "Прочие поступления", "INCOME"),
)

# code, name, what goes there, group
EXPENSE_CATEGORIES = (
    ("SALARY", "Зарплата", "Зарплата и аванс по ведомости", "staff"),
    ("PIECEWORK", "Сдельная оплата", "Грузчики, охрана и другие: оплата за смену или за тонну", "staff"),
    ("BAGGERS", "Оплата выбийщикам", "Оплата выбийщикам, как статья 1С «Оплата Выбийщикам»", "staff"),
    ("MILLERS", "Оплата мельникам", "Оплата мельникам, как статья 1С «Оплата Мельникам»", "staff"),
    ("ELEVATOR_PAY", "Оплата элеватор", "Оплата по элеватору, как статья 1С «Оплата Элеватор»", "staff"),
    ("BONUS", "Премии", "Премии и поощрения работникам", "staff"),
    ("VACATION", "Отпускные", "Отпускные выплаты", "staff"),
    ("STAFF_AID", "Помощь работникам", "Материальная помощь, лечение, похороны у работников", "staff"),
    ("TRAVEL", "Командировочные", "Суточные, билеты, проживание в командировке", "staff"),
    ("STAFF_FOOD", "Кухня", "Кухня: продукты, хлеб, газ", "staff"),
    ("SPARE_MILL", "Запчасти мельница", "Запчасти и ремонт мельницы", "production"),
    ("SPARE_ELEVATOR", "Запчасти элеватор", "Запчасти и ремонт элеватора", "production"),
    ("SPARE_STORE", "Запчасти склад", "Запчасти и ремонт склада", "production"),
    ("SPARE_PARTS", "Запчасти и ремонт оборудования", "Прочие запчасти, ремонт, сварка, электрика", "production"),
    ("GRAIN_CARE", "Обработка зерна и лаборатория", "Фосфин, газация, реактивы и приборы лаборатории", "production"),
    ("ELECTRICITY", "Электроэнергия", "Электроэнергия завода, склада и офиса", "production"),
    ("SAFETY", "Пожарная безопасность и охрана труда", "МЧС, огнетушители, спецодежда", "production"),
    (
        "STATE_RESERVE",
        "Госматрезерв",
        "Оплата Госматрезерву за проданную муку, отруби и зерноотход из его зерна, по нарядам",
        "production",
    ),
    ("TRANSPORT", "Перевозка и погрузка", "Перевозка муки, отрубей, мешков; погрузка и выгрузка", "logistics"),
    ("RAIL", "Железная дорога", "Тариф, оформление вагонов, пломбы, услуги станции", "logistics"),
    ("RAIL_REPAIR", "Ремонт ж/д тупика", "Ремонт и содержание своего железнодорожного тупика", "logistics"),
    ("FUEL", "ГСМ", "Бензин, дизель, масла", "vehicles"),
    ("VEHICLE_REPAIR", "Ремонт и содержание техники", "Погрузчики, грузовики, легковые: ремонт, шины, мойка, техосмотр", "vehicles"),
    ("OFFICE", "Офис и касса", "Канцтовары, техника, камеры, программы, бумага для кассы", "admin"),
    ("UTILITIES", "Коммунальные услуги и связь", "Вода, канализация, телефон, интернет", "admin"),
    ("RENT", "Аренда", "Аренда складов и помещений", "admin"),
    ("LEGAL", "Юридические и госуслуги", "Юрист, нотариус, суд, патенты, справки, сертификаты", "admin"),
    ("INSURANCE", "Страхование", "Страхование имущества и техники", "admin"),
    ("HOUSEHOLD", "Хозяйственные расходы", "Уборка, вывоз мусора, мелкий ремонт зданий, хозтовары", "household"),
    ("TAX_SOCIAL", "Страховые взносы", "Соцфонд: страховые взносы с зарплаты", "tax"),
    ("TAX_PENSION", "Страховые взносы ГНПФ", "Соцфонд: взносы в накопительный пенсионный фонд", "tax"),
    ("TAX_PERSONAL", "Подоходный налог", "Подоходный налог с зарплаты работников", "tax"),
    ("TAX_SALES", "Налог с продаж", "НСП за месяц", "tax"),
    ("TAX_VAT", "НДС", "НДС за месяц", "tax"),
    ("TAX_VAT_IMPORT", "НДС ЕАЭС", "НДС на товары, ввезённые из стран ЕАЭС", "tax"),
    ("TAX_PROFIT", "Налог на прибыль", "Налог на прибыль", "tax"),
    ("TAX_PROPERTY", "Налог на имущество", "Налог на здания, помещения и землю под ними", "tax"),
    ("TAX_LAND", "Земельный налог", "Земельный налог", "tax"),
    ("TAX_CUSTOMS", "Таможенные платежи", "Ввозные пошлины и сборы за таможенное оформление", "tax"),
    ("TAX", "Прочие налоги и сборы", "Сборы айыл окмоту, лицензии, ижара акы и другие сборы", "tax"),
    ("BANK", "Банковская комиссия", "Комиссии банка за переводы, ведение счёта, SMS", "taxes"),
    ("INTEREST", "Проценты по кредитам", "Проценты банку или фонду по кредитам и займам", "taxes"),
    ("FINES", "Штрафы", "Штрафы и пени", "taxes"),
    ("HOSPITALITY", "Праздники и гости", "Ифтар, праздники, подарки, приём гостей и проверок", "hospitality"),
    ("CHARITY", "Благотворительность", "Помощь мэрии, мечети, школе, соседям", "hospitality"),
    ("OTHER", "Прочие расходы", "Всё, что не подходит под другие статьи", "other"),
    ("UNALLOCATED", "Нераспределённые", "Расходы, которые ещё не разнесены по статьям", "other"),
    ("ZHALAL_ABAD_NAN", "Жалал-Абад Нан", "ЗАО «Жалал-Абад Нан», соседнее предприятие: акции и всё, что с ним связано", "neighbors"),
    ("CONSTRUCTION", "Строительство", "Стройка и реконструкция своих зданий", "investment"),
    ("EQUIPMENT", "Оборудование и техника", "Покупка оборудования, машин, техники", "investment"),
    ("SHARES", "Доли и акции", "Покупка долей других предприятий", "investment"),
    ("FEED_PLANT", "Завод комбикормов", "Стройка завода комбикормов, оборудование, лаборатория, сырьё для пуска", "investment"),
    ("OWNER_HOME", "Дом Бишкек", "Расходы дома собственника", "owner"),
    ("OWNER_CASH", "Передано собственнику", "Деньги на руки собственнику или его семье", "owner"),
    ("OWNER_PERSONAL", "Личные расходы собственника", "Личные покупки, машины, семейные мероприятия", "owner"),
    ("OWNER_DASTAN", "Дастан", "Расходы по статье 1С «Дастан»", "owner"),
    ("OWNER_CHEF", "Шеф", "Расходы по статье 1С «Шеф»", "owner"),
    ("OWNER_WEDDING", "Свадьба", "Расходы по статье 1С «Свадьба»", "owner"),
    ("OWNER_YNTYMAK", "Ынтымак", "Расходы по статье 1С «Ынтымак»", "owner"),
    ("RENT_INCOME", "Аренда полученная", "Ижара: аренда наших помещений, места под антенну", "income"),
    ("RESERVE_SERVICES", "Услуги Госматрезерву", "Госматрезерв платит за хранение зерна, помол, погрузку, подъездной путь", "income"),
    ("POWER_REFUND", "Возмещение электроэнергии", "Соседи и арендаторы возвращают деньги за электроэнергию", "income"),
    ("RETURNS", "Возвраты денег", "Отменённый банком платёж, деньги, которые вернул продавец", "income"),
    ("OWNER_IN", "Личные средства собственника", "Собственник внёс свои деньги", "income"),
    ("ADILET", "Адилет", "Деньги, которые внёс Адилет", "income"),
    ("OTHER_INCOME", "Прочие поступления", "Всё, что не подходит под другие статьи", "income"),
)


def seed_cash_operations(model):
    """Every standard operation the table can hold. An older migration's table knows fewer kinds:
    the rest are seeded by the migration that adds them."""
    known = {value for value, _label in model._meta.get_field("effect").choices}
    for code, name, effect, source, destination in CASH_OPERATIONS:
        if effect not in known:
            continue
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


def seed_expense_groups(model):
    for position, (code, name, section) in enumerate(EXPENSE_GROUPS, start=1):
        model.objects.update_or_create(code=code, defaults={"name": name, "section": section, "position": position})


def seed_expense_categories(model, group_model=None):
    """The standard articles. With ``group_model`` the groups are seeded too and every article gets its group."""
    groups = {}
    if group_model is not None:
        seed_expense_groups(group_model)
        groups = {group.code: group for group in group_model.objects.all()}
    for code, name, description, group in EXPENSE_CATEGORIES:
        defaults = {"name": name, "description": description, "active": True}
        if groups:
            defaults["group"] = groups[group]
        model.objects.update_or_create(code=code, defaults=defaults)


def seed_new_expense_categories(model, group_model, codes):
    """Only the articles named, for a migration that adds them: articles already there are left as they are."""
    groups = {group.code: group for group in group_model.objects.all()}
    for code, name, description, group in EXPENSE_CATEGORIES:
        if code in codes:
            model.objects.get_or_create(
                code=code, defaults={"name": name, "description": description, "active": True, "group": groups[group]}
            )


def rename_expense_categories(model, changes):
    """{code: (old name, new name, old description, new description)}: a standard article gets its new
    name and description, unless someone in this base already changed it."""
    for code, (old_name, new_name, old_description, new_description) in changes.items():
        model.objects.filter(code=code, name=old_name).update(name=new_name)
        model.objects.filter(code=code, description=old_description).update(description=new_description)


def seed_shipment_operation(model):
    """Kept for migration 0008, which seeded only this operation."""
    model.objects.update_or_create(
        code="shipment-expense",
        defaults={"name": "Расход поставки", "effect": "SHIPMENT_EXPENSE", "active": True},
    )
