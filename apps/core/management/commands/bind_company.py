"""Write the company's code into a database made before multi-company (once, for Мариам-Ош).

    set ERP_COMPANY=mo
    manage.py bind_company mo

It shows what is in the database and asks to type the code again. A bound database is never
bound again: the code stays.
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import connections

from apps.core.company_guard import expected_code, read_state, write_stamp


class Command(BaseCommand):
    help = "Привязывает старую базу к предприятию из config/companies.json (один раз)."

    def add_arguments(self, parser):
        parser.add_argument("code", help="Код предприятия, тот же, что в ERP_COMPANY.")
        parser.add_argument("--yes", action="store_true", help="Не спрашивать подтверждение.")
        parser.add_argument("--database", default="default")

    def handle(self, *args, code, yes, database, **options):
        expected = expected_code()
        if not expected:
            raise CommandError(f"Запустите с ERP_COMPANY={code}: команда работает только с файлом секретов предприятия.")
        if code != expected:
            raise CommandError(f"Указан код {code}, а запущено предприятие {expected} (ERP_COMPANY).")
        state = read_state(database)
        name = connections[database].settings_dict["NAME"]
        if state.code == code:
            self.stdout.write(f"База {name} уже привязана к предприятию {code}.")
            return
        if state.code:
            raise CommandError(f"База {name} уже привязана к предприятию {state.code}. Перепривязка не делается.")
        if state.empty:
            raise CommandError(f"База {name} пустая: выполните migrate, он сам запишет предприятие {code}.")
        if not state.has_table:
            raise CommandError(
                f"В базе {name} ещё нет таблицы company_stamp. Сначала обновите её как раньше: "
                "migrate без ERP_COMPANY, с .env."
            )
        self.stdout.write(self._summary(database, name))
        if not yes:
            answer = input(f"Это база предприятия {code}? Чтобы привязать, введите код ещё раз: ").strip()
            if answer != code:
                raise CommandError("Код не совпал. База не привязана.")
        write_stamp(code, database)
        self.stdout.write(self.style.SUCCESS(f"База {name} привязана к предприятию {code}."))

    def _summary(self, database, name):
        from apps.core.models import Document, Organization, User

        settings = connections[database].settings_dict
        organization = Organization.objects.using(database).first()
        last = Document.objects.using(database).order_by("-pk").first()
        lines = [
            f"База: {name} на {settings['HOST']}:{settings['PORT']}, пользователь {settings['USER']}",
            f"Организация: {organization.legal_name if organization else 'карточки нет'}",
            f"Документов: {Document.objects.using(database).count()}",
            f"Последний документ: {f'{last.number} от {last.effective_date:%d/%m/%Y}' if last else 'нет'}",
            f"Пользователей: {User.objects.using(database).count()}",
        ]
        return "\n".join(lines)
