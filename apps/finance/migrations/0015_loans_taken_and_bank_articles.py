"""Credits and loans we take, and the articles a bank account needs.

Two operations: «Получение кредита или займа» and «Погашение кредита или займа». The lender stands
in the loans lane: we owe it what we took and did not repay. Interest is an expense
(«Проценты по кредитам»).

Taxes get their own group, one article per tax; the old «Налоги и взносы» stays there as
«Прочие налоги и сборы». New articles: electricity, insurance, interest, the feed plant, and three
kinds of money coming in (services to the state reserve, electricity paid back, money returned).
A name or description someone changed in this base is left as it is.
"""

from django.db import migrations, models

NEW_ARTICLES = {
    "TAX_SOCIAL",
    "TAX_PENSION",
    "TAX_PERSONAL",
    "TAX_SALES",
    "TAX_VAT",
    "TAX_VAT_IMPORT",
    "TAX_PROFIT",
    "TAX_PROPERTY",
    "TAX_LAND",
    "TAX_CUSTOMS",
    "INTEREST",
    "ELECTRICITY",
    "INSURANCE",
    "FEED_PLANT",
    "RESERVE_SERVICES",
    "POWER_REFUND",
    "RETURNS",
}
NEW_OPERATIONS = {"loan-take", "loan-repay"}
# code: (old name, new name, old description, new description)
CHANGED = {
    "TAX": (
        "Налоги и взносы",
        "Прочие налоги и сборы",
        "Налоги, НДС, страховые взносы, сборы",
        "Сборы айыл окмоту, лицензии, ижара акы и другие сборы",
    ),
    "UTILITIES": (
        "Коммунальные услуги и связь",
        "Коммунальные услуги и связь",
        "Электричество, вода, канализация, телефон, интернет",
        "Вода, канализация, телефон, интернет",
    ),
}
OLD_TAXES_GROUP = "Налоги, банк, штрафы"


def forward(apps, schema_editor):
    from apps.finance.reference_data import CASH_OPERATIONS, EXPENSE_CATEGORIES, EXPENSE_GROUPS

    Group = apps.get_model("finance", "ExpenseGroup")
    Article = apps.get_model("finance", "ExpenseCategory")
    Operation = apps.get_model("finance", "CashOperation")
    renamed_taxes = Group.objects.filter(code="taxes", name=OLD_TAXES_GROUP).exists()
    for position, (code, name, section) in enumerate(EXPENSE_GROUPS, start=1):
        group, created = Group.objects.get_or_create(code=code, defaults={"name": name, "section": section, "position": position})
        if not created:
            group.position = position
            if code == "taxes" and renamed_taxes:
                group.name = name
            group.save(update_fields=["position", "name"])
    groups = {group.code: group for group in Group.objects.all()}
    for code, name, description, group in EXPENSE_CATEGORIES:
        if code in NEW_ARTICLES:
            Article.objects.get_or_create(
                code=code, defaults={"name": name, "description": description, "active": True, "group": groups[group]}
            )
    for code, (old_name, new_name, old_description, new_description) in CHANGED.items():
        Article.objects.filter(code=code, name=old_name).update(name=new_name)
        Article.objects.filter(code=code, description=old_description).update(description=new_description)
    Article.objects.filter(code="TAX", group__code="taxes").update(group=groups["tax"])
    for code, name, effect, source, destination in CASH_OPERATIONS:
        if code in NEW_OPERATIONS:
            Operation.objects.get_or_create(
                code=code,
                defaults={"name": name, "effect": effect, "source_kind": source, "destination_kind": destination, "active": True},
            )


class Migration(migrations.Migration):

    dependencies = [
        ("finance", "0014_article_groups_group_and_loan_money"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="cashoperation",
            name="operation_effect",
        ),
        migrations.AlterField(
            model_name="cashoperation",
            name="effect",
            field=models.CharField(
                choices=[
                    ("PAY_PARTY", "Оплата контрагенту"),
                    ("RECEIVE_FROM_PARTY", "Поступление от контрагента"),
                    ("PAY_EXPENSE", "Оплата расхода"),
                    ("TRANSFER", "Перевод между нашими счетами"),
                    ("CONVERT", "Обмен валюты"),
                    ("ACCOUNTABLE", "Выдача под отчёт"),
                    ("ACCOUNTABLE_RETURN", "Возврат подотчёта"),
                    ("SHIPMENT_EXPENSE", "Расход по поставке"),
                    ("GROUP_OUT", "Передача предприятию группы"),
                    ("GROUP_IN", "Поступление от предприятия группы"),
                    ("LOAN_OUT", "Выдача займа"),
                    ("LOAN_IN", "Возврат займа"),
                    ("LOAN_WITHHOLD", "Удержание займа из зарплаты"),
                    ("INCOME", "Прочее поступление"),
                    ("BORROW", "Получение кредита или займа"),
                    ("REPAY", "Погашение кредита или займа"),
                ],
                max_length=24,
                verbose_name="Смысл",
            ),
        ),
        migrations.AddConstraint(
            model_name="cashoperation",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "effect__in",
                        [
                            "PAY_PARTY",
                            "RECEIVE_FROM_PARTY",
                            "PAY_EXPENSE",
                            "TRANSFER",
                            "CONVERT",
                            "ACCOUNTABLE",
                            "ACCOUNTABLE_RETURN",
                            "SHIPMENT_EXPENSE",
                            "GROUP_OUT",
                            "GROUP_IN",
                            "LOAN_OUT",
                            "LOAN_IN",
                            "LOAN_WITHHOLD",
                            "INCOME",
                            "BORROW",
                            "REPAY",
                        ],
                    )
                ),
                name="operation_effect",
            ),
        ),
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
