"""Test money for the cash desk screens: about two and a half months of a cashier's work.

For a local or trial database only. Stops if the test data is already there.
Everything goes through the normal posting services, so the cash desk never goes below zero.

    manage.py seed_cash_demo
    manage.py seed_cash_demo --second-cash "Касса масла"

Companies of the group are the other companies of config/companies.json and «Орто-Азия».
"""

import random
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.core.models import Document, Organization, Party
from apps.core.services import record_opening
from apps.finance.models import CashOperation, ExpenseCategory, MoneyAccount, OpenItem
from apps.finance.queries import item_remaining, money_balance
from apps.finance.services import loan_balance, recognize_accountable, record_money

MARK = "Тестовые данные кассы (manage.py seed_cash_demo)"
OPENING_NOTE = "Начальные остатки (тест кассы)"
D = Decimal

CUSTOMERS = ("ОсОО «Нан-Ордо»", "ИП Асанов", "Магазин «Береке»", "Пекарня «Таш-Нан»", "ИП Турдуев", "Базар «Ак-Тилек»")
EMPLOYEES = ("Азамат Токтогулов", "Бекжан Осмонов", "Нурлан Абдыкеримов", "Самат Жумабаев", "Улан Мамытов", "Айбек Сыдыков")

# article, comments, smallest and largest amount, how many times a week
EXPENSES = (
    ("STAFF_FOOD", ("хлеб на кухню", "продукты на кухню", "мясо на кухню", "газ баллон на кухню", "овощи на кухню"), 1500, 12000, 5),
    ("BAGGERS", ("выбойщикам за смену",), 3000, 15000, 4),
    ("MILLERS", ("мельникам за ночную смену",), 3000, 10000, 3),
    ("PIECEWORK", ("грузчикам погрузка муки", "охрана за неделю"), 3000, 15000, 1),
    ("SPARE_MILL", ("подшипник на мельницу", "сито на рассев"), 2000, 60000, 1),
    ("SPARE_ELEVATOR", ("ремень на норию", "сварка на элеваторе"), 2000, 60000, 1),
    ("SPARE_PARTS", ("кабель электрику",), 2000, 20000, 0.3),
    ("FUEL", ("солярка на погрузчик", "бензин на портер", "масло моторное"), 3000, 25000, 2),
    ("VEHICLE_REPAIR", ("ремонт портера", "шины на погрузчик", "мойка машины"), 1500, 30000, 1),
    ("TRANSPORT", ("перевозка муки в Ош", "перевозка мешков", "выгрузка вагона"), 5000, 40000, 2),
    ("RAIL", ("пломбы на вагоны", "оформление вагонов"), 2000, 15000, 1),
    ("OFFICE", ("бумага для кассы", "канцтовары", "картридж для принтера"), 500, 6000, 1),
    ("UTILITIES", ("интернет", "связь"), 1000, 5000, 0.3),
    ("HOUSEHOLD", ("хозтовары", "вывоз мусора", "уборка территории"), 1000, 8000, 1),
    ("GRAIN_CARE", ("фосфин", "газация склада"), 10000, 40000, 0.3),
    ("HOSPITALITY", ("чай для комиссии", "гости из района"), 3000, 25000, 0.3),
    ("LEGAL", ("нотариус", "справка СЭС"), 1000, 8000, 0.3),
    ("STAFF_AID", ("помощь работнику на лечение",), 5000, 20000, 0.2),
)


def _round(value, step=50):
    return D(int(value) // step * step or step)


class Command(BaseCommand):
    help = "Добавляет тестовые кассовые операции за последние два с половиной месяца (только для пробной базы)."

    def add_arguments(self, parser):
        parser.add_argument("--second-cash", default="", help="Вторая касса, которая сдаёт деньги в первую, например «Касса масла».")
        parser.add_argument("--days", type=int, default=75, help="Сколько дней назад начать. По умолчанию 75.")

    def handle(self, *args, **options):
        if Document.objects.filter(kind=Document.Kind.OPENING, note=OPENING_NOTE).exists():
            self.stdout.write("Тестовые данные кассы уже есть. Повторно не добавляю.")
            return
        if not Organization.objects.exists():
            company = settings.ERP_COMPANY
            Organization.objects.create(legal_name=company.name if company else "Тестовое предприятие")
        self.rng = random.Random(2026)
        end = timezone.localdate()
        start = end - timedelta(days=options["days"])
        try:
            with transaction.atomic():
                counts = self._load(start, end, options["second_cash"].strip())
        except ValidationError as exc:
            raise CommandError("; ".join(exc.messages)) from exc
        self.stdout.write(
            self.style.SUCCESS(
                f"Тестовые данные кассы добавлены с {start:%d/%m/%Y} по {end:%d/%m/%Y}: документов {counts}."
            )
        )

    # ---------- setup ----------

    def _account(self, kind, name):
        account = MoneyAccount.objects.filter(kind=kind, currency="KGS", active=True).order_by("pk").first()
        return account or MoneyAccount.objects.create(name=name, kind=kind)

    def _party(self, name, **flags):
        party = Party.objects.filter(name=name).first()
        if party is None:
            return Party.objects.create(name=name, note=MARK, **flags)
        changed = [key for key, value in flags.items() if value and not getattr(party, key)]
        for key in changed:
            setattr(party, key, True)
        if changed:
            party.save()
        return party

    def _load(self, start, end, second_cash):
        self.user = get_user_model().objects.filter(is_superuser=True).order_by("pk").first()
        self.cash = self._account(MoneyAccount.Kind.CASH, "Касса")
        self.bank = self._account(MoneyAccount.Kind.BANK, "Мбанк")
        self.second = None
        if second_cash:
            self.second = MoneyAccount.objects.filter(name=second_cash).first() or MoneyAccount.objects.create(
                name=second_cash, kind=MoneyAccount.Kind.CASH
            )
        own = settings.ERP_COMPANY.code if settings.ERP_COMPANY else ""
        names = [company.name for company in settings.ERP_COMPANIES if company.code != own] + ["Орто-Азия"]
        self.groups = [self._party(name, is_group=True) for name in names]
        self.customers = [self._party(name, is_customer=True) for name in CUSTOMERS]
        self.employees = [self._party(name, is_employee=True) for name in EMPLOYEES]
        self.reserve = self._party("Госматрезерв", is_supplier=True)
        self.ops = {operation.code: operation for operation in CashOperation.objects.all()}
        self.articles = {article.code: article for article in ExpenseCategory.objects.all()}
        self.count = 0
        opening_day = start - timedelta(days=1)
        money = [{"account": self.cash, "amount": "1500000"}, {"account": self.bank, "amount": "3000000"}]
        if self.second is not None:
            money.append({"account": self.second, "amount": "40000"})
        parties = [
            {"party": self.groups[0], "side": OpenItem.Side.THEY_OWE, "lane": OpenItem.Lane.GROUP, "amount": "2400000"},
            {"party": self.employees[0], "side": OpenItem.Side.THEY_OWE, "lane": OpenItem.Lane.LOAN, "amount": "20000"},
        ]
        record_opening(effective_date=opening_day, money=money, parties=parties, note=OPENING_NOTE, actor=self.user)
        self.count += 1
        day = start
        while day <= end:
            if day.weekday() != 6:
                self._day(day)
            day += timedelta(days=1)
        return self.count

    # ---------- one day ----------

    def _post(self, code, amount, day, account=None, **extra):
        record_money(
            operation=self.ops[code],
            account=account or self.cash,
            amount=amount,
            effective_date=day,
            actor=self.user,
            **extra,
        )
        self.count += 1

    def _spend(self, code, amount, day, account=None, **extra):
        """Spend only what the cash desk has on that day."""
        account = account or self.cash
        if money_balance(account) - amount < D("50000"):
            return False
        self._post(code, amount, day, account=account, **extra)
        return True

    def _day(self, day):
        rng = self.rng
        for _ in range(rng.randint(2, 4)):
            self._post("receive-customer", _round(rng.uniform(20000, 350000), 500), day, party=rng.choice(self.customers))
        if self.second is not None:
            for _ in range(rng.randint(1, 3)):
                self._post("receive-customer", _round(rng.uniform(5000, 40000), 100), day, account=self.second, party=rng.choice(self.customers))
            if day.weekday() == 5:
                amount = _round(money_balance(self.second) - D("20000"), 1000)
                if amount > 0:
                    self._post("transfer-cash", amount, day, account=self.second, counter_account=self.cash, note="сдали выручку за неделю")
        for code, notes, low, high, per_week in EXPENSES:
            rate = per_week / 6
            times = int(rate) + (1 if rng.random() < rate - int(rate) else 0)
            for _ in range(times):
                self._spend(
                    "expense",
                    _round(rng.uniform(low, high)),
                    day,
                    expense_category=self.articles[code],
                    note=rng.choice(notes),
                )
        self._weekly(day)
        self._monthly(day)
        balance = money_balance(self.cash)
        if balance > D("1800000"):
            self._post(
                "deposit-to-bank",
                _round(balance - D("600000"), 10000),
                day,
                counter_account=self.bank,
                counterparty=rng.choice(self.employees).name,
            )

    def _weekly(self, day):
        rng = self.rng
        if day.weekday() == 0 and self.groups[:-1]:
            self._spend("group-out", _round(rng.uniform(300000, 900000), 10000), day, party=self.groups[0], counterparty=rng.choice(self.employees).name, note="наличные в кассу")
        if day.weekday() == 2:
            self._spend("expense", _round(rng.uniform(80000, 250000), 1000), day, expense_category=self.articles["OWNER_HOME"], note="на дом")
        if day.weekday() == 4 and day.day % 2:
            self._spend("expense", _round(rng.uniform(50000, 150000), 1000), day, expense_category=self.articles["OWNER_CASH"], counterparty="Дастан")
        if day.weekday() == 3 and len(self.groups) > 2 and day.day <= 14:
            self._spend("group-out", _round(rng.uniform(200000, 600000), 10000), day, party=self.groups[-2], note="на стройку")

    def _monthly(self, day):
        rng = self.rng
        if day.day == 5:
            self._post("income", D("15000"), day, expense_category=self.articles["RENT_INCOME"], counterparty="Альфа Телеком", note="аренда места под антенну")
        if day.day == 7:
            self._spend("group-out", _round(rng.uniform(50000, 150000), 5000), day, party=self.groups[-1], note="на гостиницу")
        if day.day == 10:
            self._spend("expense", D("180000"), day, expense_category=self.articles["SALARY"], counterparty="ведомость", note="аванс за месяц")
        if day.day in (3, 18):
            person = rng.choice(self.employees)
            self._spend("loan-give", _round(rng.uniform(10000, 50000), 1000), day, party=person, note="в долг")
        if day.day == 12:
            person = self.employees[1]
            self._spend("accountable-advance", D("20000"), day, party=person, note="на запчасти в Бишкеке")
            item = OpenItem.objects.filter(party=person, lane=OpenItem.Lane.ACCOUNTABLE, side=OpenItem.Side.THEY_OWE).order_by("-pk").first()
            if item is not None and item_remaining(item) >= D("15000"):
                recognize_accountable(advance=item, operation=self.ops["expense"], amount=D("15000"), effective_date=day, expense_category=self.articles["SPARE_PARTS"], note="чеки на запчасти", actor=self.user)
                self.count += 1
                self._post("accountable-return", D("5000"), day, party=person, note="вернул остаток")
        if day.day == 15:
            self._spend("pay-supplier", _round(rng.uniform(300000, 700000), 10000), day, party=self.reserve, note="выручка за отруби, сдали в банк Госматрезерва")
        if day.day == 20 and len(self.groups) > 1:
            self._post("group-in", _round(rng.uniform(100000, 300000), 10000), day, party=self.groups[1], note="вернули долг")
        if day.day == 25:
            withheld = D("0")
            for person in self.employees:
                owed = loan_balance(person)
                if owed > 0:
                    amount = min(owed, D("5000"))
                    self._post("loan-withhold", amount, day, party=person, expense_category=self.articles["SALARY"], note="удержали из зарплаты")
                    withheld += amount
            self._spend("expense", D("350000") - withheld, day, expense_category=self.articles["SALARY"], counterparty="ведомость", note="зарплата за месяц, на руки")
        if day.day == 28:
            person = next((p for p in self.employees if loan_balance(p) > D("10000")), None)
            if person is not None:
                self._post("loan-return", D("10000"), day, party=person, note="вернул часть долга")
        if day.day == 22 and rng.random() < 0.5:
            self._spend("expense", _round(rng.uniform(50000, 150000), 1000), day, expense_category=self.articles["OTHER"], counterparty="ЗАО «Жалал-Абад Нан»")
