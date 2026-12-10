"""Expenses are written by article (статья расхода). Only missing rows are added; nothing is changed or removed.

The articles are the kinds of payments found in the company's bank statements and cash
reports. One general operation «Расход по статье» carries them; the article says what it was.
"""

from django.db import migrations

# code, name, other names that already mean the same article
ARTICLES = (
    ("ELECTRICITY", "Электричество", ("электроэнергия",)),
    ("WATER", "Вода", ()),
    ("FUEL", "ГСМ", ("топливо", "бензин")),
    ("PHONE", "Связь и интернет", ("связь",)),
    ("TAX", "Налоги и сборы", ("налоги", "налог")),
    ("SALARY", "Зарплата", ("заработная плата",)),
    ("BANK", "Банковская комиссия", ("банковские комиссии", "комиссия банка")),
    ("UNLOADING", "Разгрузка вагонов", ("разгрузка",)),
    ("HOUSEHOLD", "Хозяйственные расходы", ("хозяйственные",)),
    ("REPAIR", "Ремонт и запчасти", ("ремонт",)),
    ("OTHER", "Прочие расходы", ("прочее",)),
)


def add_articles(apps, schema_editor):
    ExpenseCategory = apps.get_model("finance", "ExpenseCategory")
    CashOperation = apps.get_model("finance", "CashOperation")
    names = {name.lower() for name in ExpenseCategory.objects.values_list("name", flat=True)}
    codes = set(ExpenseCategory.objects.values_list("code", flat=True))
    for code, name, aliases in ARTICLES:
        if code in codes or name.lower() in names or any(alias in names for alias in aliases):
            continue
        ExpenseCategory.objects.create(code=code, name=name, active=True)
    CashOperation.objects.get_or_create(
        code="expense",
        defaults={
            "name": "Расход по статье",
            "effect": "PAY_EXPENSE",
            "category": "OPERATING",
            "source_kind": "",
            "destination_kind": "",
            "active": True,
        },
    )


class Migration(migrations.Migration):

    dependencies = [
        ("finance", "0010_bank_lines_and_payment_method"),
    ]

    operations = [
        migrations.RunPython(add_articles, migrations.RunPython.noop),
    ]
