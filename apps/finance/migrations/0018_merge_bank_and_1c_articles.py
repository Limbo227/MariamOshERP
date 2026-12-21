"""Joins two lines of articles made side by side: the bank (0015_loans_taken_and_bank_articles) and the 1C cash
(0015–0017). Both only add what is missing from apps/finance/reference_data.py, so their order does not matter."""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('finance', '0015_loans_taken_and_bank_articles'),
        ('finance', '0017_neighbors_and_unallocated'),
    ]

    operations = [
    ]
