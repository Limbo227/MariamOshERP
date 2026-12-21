"""Articles that 1C keeps apart: pay to baggers, millers and the elevator; spare parts of the mill, the
elevator and the store; the owner's own articles. «Питание работников» is called «Кухня».
«Жалал-Абад Нан» is seeded by 0017, with its group."""

from django.db import migrations

NEW = {
    "BAGGERS",
    "MILLERS",
    "ELEVATOR_PAY",
    "SPARE_MILL",
    "SPARE_ELEVATOR",
    "SPARE_STORE",
    "OWNER_DASTAN",
    "OWNER_CHEF",
    "OWNER_WEDDING",
    "OWNER_YNTYMAK",
}
CHANGES = {
    "STAFF_FOOD": ("Питание работников", "Кухня", "Кухня: продукты, хлеб, газ", "Кухня: продукты, хлеб, газ"),
    "PIECEWORK": (
        "Сдельная оплата",
        "Сдельная оплата",
        "Выбойщики, мельники, грузчики, охрана: оплата за смену или за тонну",
        "Грузчики, охрана и другие: оплата за смену или за тонну",
    ),
    "SPARE_PARTS": (
        "Запчасти и ремонт оборудования",
        "Запчасти и ремонт оборудования",
        "Мельница, элеватор, склад: запчасти, ремонт, сварка, электрика",
        "Прочие запчасти, ремонт, сварка, электрика",
    ),
}


def forward(apps, schema_editor):
    from apps.finance.reference_data import rename_expense_categories, seed_new_expense_categories

    model = apps.get_model("finance", "ExpenseCategory")
    seed_new_expense_categories(model, apps.get_model("finance", "ExpenseGroup"), NEW)
    rename_expense_categories(model, CHANGES)


class Migration(migrations.Migration):

    dependencies = [
        ("finance", "0015_state_reserve_and_adilet_articles"),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
