"""Cash desk: groups of articles, money with our own companies, loans to people, other income.

Seeds the standard groups and articles (apps.finance.reference_data) and gives every article its group.
An article someone added by hand goes to «Прочие расходы». Seeds the new operations.
"""

import django.db.models.deletion
from django.db import migrations, models


def seed(apps, schema_editor):
    from apps.finance.reference_data import seed_cash_operations, seed_expense_categories

    ExpenseGroup = apps.get_model("finance", "ExpenseGroup")
    ExpenseCategory = apps.get_model("finance", "ExpenseCategory")
    CashOperation = apps.get_model("finance", "CashOperation")
    seed_expense_categories(ExpenseCategory, ExpenseGroup)
    other = ExpenseGroup.objects.get(code="other")
    ExpenseCategory.objects.filter(group__isnull=True).update(group=other)
    seed_cash_operations(CashOperation)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0008_party_is_group'),
        ('finance', '0013_minimal_operations_and_articles'),
        ('procurement', '0007_shipment_declaration_shipmentwagon_waybill'),
    ]

    operations = [
        migrations.CreateModel(
            name='ExpenseGroup',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('code', models.SlugField(unique=True, verbose_name='Код')),
                ('name', models.CharField(max_length=80, verbose_name='Название')),
                ('section', models.CharField(choices=[('OPERATING', 'Расходы предприятия'), ('INVESTMENT', 'Вложения'), ('OWNER', 'Собственник'), ('INCOME', 'Прочие поступления')], max_length=12, verbose_name='Раздел')),
                ('position', models.PositiveSmallIntegerField(default=0, verbose_name='Порядок')),
            ],
            options={
                'verbose_name': 'Группа статей',
                'verbose_name_plural': 'Группы статей',
                'db_table': 'expense_group',
                'ordering': ['position', 'name'],
            },
        ),
        migrations.AlterModelOptions(
            name='expensecategory',
            options={'ordering': ['name'], 'verbose_name': 'Статья', 'verbose_name_plural': 'Статьи'},
        ),
        migrations.RemoveConstraint(
            model_name='cashoperation',
            name='operation_effect',
        ),
        migrations.RemoveConstraint(
            model_name='openingpartyline',
            name='opening_party_lane',
        ),
        migrations.RemoveConstraint(
            model_name='openitem',
            name='open_item_lane',
        ),
        migrations.AlterField(
            model_name='cashoperation',
            name='effect',
            field=models.CharField(choices=[('PAY_PARTY', 'Оплата контрагенту'), ('RECEIVE_FROM_PARTY', 'Поступление от контрагента'), ('PAY_EXPENSE', 'Оплата расхода'), ('TRANSFER', 'Перевод между нашими счетами'), ('CONVERT', 'Обмен валюты'), ('ACCOUNTABLE', 'Выдача под отчёт'), ('ACCOUNTABLE_RETURN', 'Возврат подотчёта'), ('SHIPMENT_EXPENSE', 'Расход по поставке'), ('GROUP_OUT', 'Передача предприятию группы'), ('GROUP_IN', 'Поступление от предприятия группы'), ('LOAN_OUT', 'Выдача займа'), ('LOAN_IN', 'Возврат займа'), ('LOAN_WITHHOLD', 'Удержание займа из зарплаты'), ('INCOME', 'Прочее поступление')], max_length=24, verbose_name='Смысл'),
        ),
        migrations.AlterField(
            model_name='openingpartyline',
            name='lane',
            field=models.CharField(choices=[('PAYABLE', 'Расчёты с поставщиком'), ('RECEIVABLE', 'Расчёты с покупателем'), ('GROUP', 'Расчёты с предприятием группы'), ('LOAN', 'Займы')], max_length=12, verbose_name='Раздел'),
        ),
        migrations.AlterField(
            model_name='openitem',
            name='lane',
            field=models.CharField(choices=[('PAYABLE', 'Расчёты с поставщиком'), ('RECEIVABLE', 'Расчёты с покупателем'), ('ACCOUNTABLE', 'Подотчёт'), ('GROUP', 'Расчёты с предприятием группы'), ('LOAN', 'Займы')], max_length=12),
        ),
        migrations.AddConstraint(
            model_name='cashoperation',
            constraint=models.CheckConstraint(condition=models.Q(('effect__in', ['PAY_PARTY', 'RECEIVE_FROM_PARTY', 'PAY_EXPENSE', 'TRANSFER', 'CONVERT', 'ACCOUNTABLE', 'ACCOUNTABLE_RETURN', 'SHIPMENT_EXPENSE', 'GROUP_OUT', 'GROUP_IN', 'LOAN_OUT', 'LOAN_IN', 'LOAN_WITHHOLD', 'INCOME'])), name='operation_effect'),
        ),
        migrations.AddConstraint(
            model_name='openingpartyline',
            constraint=models.CheckConstraint(condition=models.Q(('lane__in', ['PAYABLE', 'RECEIVABLE', 'GROUP', 'LOAN'])), name='opening_party_lane'),
        ),
        migrations.AddConstraint(
            model_name='openitem',
            constraint=models.CheckConstraint(condition=models.Q(('lane__in', ['PAYABLE', 'RECEIVABLE', 'ACCOUNTABLE', 'GROUP', 'LOAN'])), name='open_item_lane'),
        ),
        migrations.AddConstraint(
            model_name='expensegroup',
            constraint=models.CheckConstraint(condition=models.Q(('section__in', ['OPERATING', 'INVESTMENT', 'OWNER', 'INCOME'])), name='expense_group_section'),
        ),
        migrations.AddField(
            model_name='expensecategory',
            name='group',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='articles', to='finance.expensegroup', verbose_name='Группа'),
        ),
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
