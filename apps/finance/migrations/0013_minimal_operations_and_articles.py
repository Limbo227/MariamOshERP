"""Keep only the money operations and expense articles the company uses.

Operations: the standard list in apps.finance.reference_data. Any other operation is deleted,
or switched off if a document already uses it.
Articles: a short standard list. Documents on any other article move to the closest standard
one (electricity, water, phone → utilities; repair → household; unloading → transport; the rest → other),
then that article is deleted. «Группа расхода» on an operation is dropped: no report used it.
"""

import django.db.models.deletion
from django.db import migrations, models

# Words in an old article's code or name → the standard article its documents move to.
ARTICLE_MERGE = (
    (("electric", "water", "phone", "utilit", "электр", "вод", "связ", "интернет", "коммунал"), "UTILITIES"),
    (("repair", "household", "operating", "ремонт", "хоз", "операц"), "HOUSEHOLD"),
    (("unload", "transport", "разгруз", "перевоз", "транспорт", "авто"), "TRANSPORT"),
    (("rail", "железн", "жд"), "RAIL"),
    (("tax", "налог"), "TAX"),
    (("salary", "зарплат"), "SALARY"),
    (("bank", "комисс", "swift"), "BANK"),
    (("fuel", "гсм", "топлив"), "FUEL"),
)


def _merge_target(article):
    text = f"{article.code} {article.name}".lower()
    for marks, code in ARTICLE_MERGE:
        if any(mark in text for mark in marks):
            return code
    return "OTHER"


def keep_standard(apps, schema_editor):
    from apps.finance.reference_data import (
        CASH_OPERATIONS,
        EXPENSE_CATEGORIES,
        seed_cash_operations,
        seed_expense_categories,
    )

    CashOperation = apps.get_model("finance", "CashOperation")
    ExpenseCategory = apps.get_model("finance", "ExpenseCategory")
    MoneyDocument = apps.get_model("finance", "MoneyDocument")
    MoneyMove = apps.get_model("finance", "MoneyMove")

    seed_cash_operations(CashOperation)
    standard = {row[0] for row in CASH_OPERATIONS}
    for operation in CashOperation.objects.exclude(code__in=standard):
        used = MoneyDocument.objects.filter(operation=operation).exists() or MoneyMove.objects.filter(operation=operation).exists()
        if used:
            CashOperation.objects.filter(pk=operation.pk).update(active=False)
        else:
            operation.delete()

    seed_expense_categories(ExpenseCategory)
    standard = {row[0] for row in EXPENSE_CATEGORIES}
    targets = {article.code: article for article in ExpenseCategory.objects.filter(code__in=standard)}
    for article in ExpenseCategory.objects.exclude(code__in=standard):
        MoneyDocument.objects.filter(expense_category=article).update(expense_category=targets[_merge_target(article)])
        article.delete()


class Migration(migrations.Migration):

    dependencies = [
        ('finance', '0012_bank_statements'),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='expensecategory',
            options={'ordering': ['name'], 'verbose_name': 'Статья расхода', 'verbose_name_plural': 'Статьи расходов'},
        ),
        migrations.RemoveConstraint(
            model_name='cashoperation',
            name='operation_category',
        ),
        migrations.AlterField(
            model_name='cashoperation',
            name='effect',
            field=models.CharField(choices=[('PAY_PARTY', 'Оплата контрагенту'), ('RECEIVE_FROM_PARTY', 'Поступление от контрагента'), ('PAY_EXPENSE', 'Оплата расхода'), ('TRANSFER', 'Перевод между нашими счетами'), ('CONVERT', 'Обмен валюты'), ('ACCOUNTABLE', 'Выдача под отчёт'), ('ACCOUNTABLE_RETURN', 'Возврат подотчёта'), ('SHIPMENT_EXPENSE', 'Расход по поставке')], max_length=24, verbose_name='Смысл'),
        ),
        migrations.AlterField(
            model_name='moneydocument',
            name='expense_category',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='money_documents', to='finance.expensecategory', verbose_name='Статья расхода'),
        ),
        migrations.RemoveField(
            model_name='cashoperation',
            name='category',
        ),
        migrations.RunPython(keep_standard, migrations.RunPython.noop),
    ]
