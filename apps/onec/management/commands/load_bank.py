from datetime import datetime
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.onec import bank


class Command(BaseCommand):
    help = (
        "Читает выписки банков за год (файлы 1С из интернет-банка) рядом с тем, что уже загружено из 1С. "
        "Пишет разбор строк и сверку по счетам рядом с файлами. С --apply проводит новые строки в базу."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "folder",
            help="Папка с выписками по банкам и файлами счета-банка.csv, правила-банка.csv",
        )
        parser.add_argument(
            "--until", required=True, help="Последний день, ДД.ММ.ГГГГ: строки позже не берутся"
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Провести новые строки: счета банка с остатками, контрагентов и денежные документы.",
        )

    def handle(self, *args, **options):
        folder = Path(options["folder"])
        if not folder.is_dir():
            raise CommandError(f"Нет папки {folder}.")
        try:
            until = datetime.strptime(options["until"], "%d.%m.%Y").date()
        except ValueError as exc:
            raise CommandError("Дата --until пишется так: 16.12.2026.") from exc
        try:
            plan = bank.read(folder, until)
        except bank.BankError as exc:
            raise CommandError(str(exc)) from exc
        review = folder / "разбор-банка.csv"
        bank.write_review(plan, review)
        report = folder / "сверка-банка.md"
        report.write_text(bank.reconcile(plan), encoding="utf-8")
        self.stdout.write(bank.summary(plan))
        checks = [line for line in plan.lines if line.check]
        if checks:
            self.stdout.write(f"Проверить: {len(checks)} строк, они помечены в разборе.")
        self.stdout.write(f"Разбор: {review}")
        self.stdout.write(f"Сверка: {report}")
        if not options["apply"]:
            self.stdout.write(
                self.style.WARNING(
                    "Ничего не проведено: это пробный прогон. Для проведения добавьте --apply."
                )
            )
            return
        try:
            posted, problems = bank.post(plan)
        except bank.BankError as exc:
            raise CommandError(f"Ничего не проведено.\n{exc}") from exc
        for name, count in sorted(posted.items()):
            self.stdout.write(f"  {name}: {count}")
        for text in problems:
            self.stdout.write(self.style.WARNING(text))
        self.stdout.write(self.style.SUCCESS("Выписки проведены."))
