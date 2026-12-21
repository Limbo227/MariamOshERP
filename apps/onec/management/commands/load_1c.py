from datetime import datetime
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.onec import loader
from apps.onec.allocation import AllocationError
from apps.onec.readers import ReportError
from apps.onec.rules import OPERATIONS


class Command(BaseCommand):
    help = (
        "Загружает год из отчётов 1С (касса, банк QR, накладные, продажи, выпуск, склад, долги) в чистую базу. "
        "Без --apply только показывает, что будет загружено, и пишет разбор кассы рядом с файлами."
    )

    def add_arguments(self, parser):
        parser.add_argument("folder", help="Папка с отчётами 1С и файлами правила-1с.csv, контрагенты-1с.csv")
        parser.add_argument("--until", required=True, help="Последний день данных, ДД.ММ.ГГГГ: строки позже не берутся")
        parser.add_argument("--apply", action="store_true", help="Провести в базу. База должна быть без документов.")

    def handle(self, *args, **options):
        folder = Path(options["folder"])
        if not folder.is_dir():
            raise CommandError(f"Нет папки {folder}.")
        try:
            until = datetime.strptime(options["until"], "%d.%m.%Y").date()
        except ValueError as exc:
            raise CommandError("Дата --until пишется так: 11.12.2026.") from exc
        try:
            plan = loader.read(folder, until)
        except (ReportError, AllocationError) as exc:
            raise CommandError(str(exc)) from exc
        review = folder / "разбор-кассы-1с.csv"
        loader.write_review(plan, review)
        self.stdout.write(loader.summary(plan))
        self.stdout.write(f"Разбор кассы: {review}")
        checks = [d for d in plan.decisions if d.check]
        if checks:
            by_rule = {}
            for decision in checks:
                by_rule.setdefault((decision.rule, decision.note), []).append(decision)
            self.stdout.write("Проверить:")
            for (rule, note), rows in sorted(by_rule.items(), key=lambda item: -len(item[1])):
                total = sum((d.row.amount for d in rows), 0)
                target = OPERATIONS.get(rows[0].operation, rows[0].operation)
                self.stdout.write(f"  правило {rule}: {len(rows)} строк на {total:,.2f} → {target}. {note}".replace(",", " "))
        if not options["apply"]:
            self.stdout.write(self.style.WARNING("Ничего не проведено. Для проведения добавьте --apply."))
            return
        from apps.onec.check import reconcile
        from apps.onec.post import Loader, LoadError

        try:
            posted = Loader(plan, log=lambda text: self.stdout.write(text)).run()
        except LoadError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write("Проведено:")
        for name, count in sorted(posted.items()):
            self.stdout.write(f"  {name}: {count}")
        report = reconcile(plan)
        path = folder / "сверка-1с.md"
        path.write_text(f"# Сверка загрузки из 1С на {until:%d.%m.%Y}\n\n{report}\n", encoding="utf-8")
        self.stdout.write(report)
        self.stdout.write(self.style.SUCCESS(f"Готово. Сверка: {path}"))
