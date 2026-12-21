"""Two more standard articles: payments to the state reserve for its grain (production) and money from Adilet (income)."""

from django.db import migrations


def seed(apps, schema_editor):
    from apps.finance.reference_data import seed_new_expense_categories

    seed_new_expense_categories(
        apps.get_model("finance", "ExpenseCategory"),
        apps.get_model("finance", "ExpenseGroup"),
        {"STATE_RESERVE", "ADILET"},
    )


class Migration(migrations.Migration):

    dependencies = [
        ("finance", "0014_article_groups_group_and_loan_money"),
    ]

    operations = [
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
