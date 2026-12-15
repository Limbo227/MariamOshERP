"""Django's migrate, guarded: it refuses a database of another company (apps/core/company_guard.py).

An empty database migrated with ERP_COMPANY gets that company's code at the end.
"""

from django.core.management.base import CommandError
from django.core.management.commands.migrate import Command as DjangoMigrate

from apps.core.company_guard import expected_code, problem, read_state, write_stamp


class Command(DjangoMigrate):
    def handle(self, *args, **options):
        using = options["database"]
        expected = expected_code()
        before = read_state(using)
        message = problem(before, expected, using, migrating=True)
        if message:
            raise CommandError(message)
        super().handle(*args, **options)
        if not expected or not before.empty or options.get("plan") or options.get("check_unapplied"):
            return
        after = read_state(using)
        if after.has_table and not after.code:
            write_stamp(expected, using)
            if options.get("verbosity", 1):
                self.stdout.write(f"База привязана к предприятию {expected}.")
