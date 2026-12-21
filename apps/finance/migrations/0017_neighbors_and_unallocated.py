"""«Соседние предприятия»: a group of articles with «Жалал-Абад Нан» (a base that got it in «Вложения»
from an earlier version of 0016 has it moved).
«Нераспределённые»: expenses not yet given their article (1C «Налоги» that are not taxes of the company)."""

from django.db import migrations

ZHALAL_ABAD_NAN = (
    "ЗАО «Жалал-Абад Нан»: покупка долей и всё, что с ним связано",
    "ЗАО «Жалал-Абад Нан», соседнее предприятие: акции и всё, что с ним связано",
)


def forward(apps, schema_editor):
    from apps.finance.reference_data import seed_expense_groups, seed_new_expense_categories

    groups = apps.get_model("finance", "ExpenseGroup")
    articles = apps.get_model("finance", "ExpenseCategory")
    seed_expense_groups(groups)
    seed_new_expense_categories(articles, groups, {"UNALLOCATED", "ZHALAL_ABAD_NAN"})
    article = articles.objects.filter(code="ZHALAL_ABAD_NAN", group__code="investment").first()
    if article is not None:
        article.group = groups.objects.get(code="neighbors")
        if article.description == ZHALAL_ABAD_NAN[0]:
            article.description = ZHALAL_ABAD_NAN[1]
        article.save(update_fields=["group", "description"])


class Migration(migrations.Migration):

    dependencies = [
        ("finance", "0016_articles_as_in_1c"),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
