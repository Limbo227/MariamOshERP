"""Posting a plan (apps.onec.loader) into a company base with no documents, and the check against 1C."""

import math
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum

from apps.onec import readers
from apps.onec.loader import BANK, CASH, OTHER_OUT_PARTY, month_end, product_category, product_unit
from apps.onec.rules import OPERATIONS, our_name

ZERO = Decimal("0")


class LoadError(RuntimeError):
    pass


def _posting_order(item):
    return (item.date, item.order, item.decision.row.source, item.decision.row.line)


def _flow_floor(plan, account):
    """The lowest balance the account reaches in posting order: how much minus the posting needs."""
    balance = plan.cash_opening if account == CASH else ZERO
    lowest = balance
    for item in sorted(plan.money, key=_posting_order):
        if item.operation == "deposit-to-bank":
            moves = {CASH: -item.amount, BANK: item.amount}
        elif item.operation == "withdraw-from-bank":
            moves = {BANK: -item.amount, CASH: item.amount}
        else:
            moves = {item.account: item.amount if item.order < 2 else -item.amount}
        if account in moves:
            balance += moves[account]
            lowest = min(lowest, balance)
    return lowest


class Loader:
    def __init__(self, plan, *, actor=None, log=print):
        self.plan = plan
        self.actor = actor
        self.log = log
        self.problems = list(plan.problems)
        self.sales_of_day = {}
        self.posted = defaultdict(int)

    # ---------- setup ----------

    def setup(self):
        from apps.core.models import Document, Organization, Party
        from apps.finance.models import CashOperation, ExpenseCategory, ExpenseGroup, MoneyAccount
        from apps.finance.reference_data import seed_cash_operations, seed_expense_categories
        from apps.inventory.models import Product, ProductCategory, Warehouse
        from apps.inventory.products import ensure_reference_units
        from apps.inventory.services import ensure_default_location

        if Document.objects.exists():
            raise LoadError("В базе уже есть документы. Загрузка из 1С идёт только в чистую базу.")
        if not Organization.objects.exists():
            company = getattr(settings, "ERP_COMPANY", None)
            Organization.objects.create(legal_name=company.name if company else "Предприятие")
        ensure_reference_units()
        seed_expense_categories(ExpenseCategory, ExpenseGroup)
        seed_cash_operations(CashOperation)
        self.operations = {row.code: row for row in CashOperation.objects.all()}
        self.articles = {row.code: row for row in ExpenseCategory.objects.all()}
        self.cash, _ = MoneyAccount.objects.get_or_create(
            name="Основная касса", defaults={"kind": MoneyAccount.Kind.CASH, "currency": "KGS"}
        )
        self.bank, _ = MoneyAccount.objects.get_or_create(
            name="Мбанк, сом", defaults={"kind": MoneyAccount.Kind.BANK, "currency": "KGS"}
        )
        self.accounts = {CASH: self.cash, BANK: self.bank}
        self.warehouses = {}
        for name in sorted(set(self.plan.scope.values())):
            finished = "готов" in name.lower()
            warehouse, _ = Warehouse.objects.get_or_create(
                name=name,
                defaults={"code": "gp" if finished else "raw", "kind": Warehouse.Kind.FINISHED if finished else Warehouse.Kind.RAW},
            )
            self.warehouses[name] = (warehouse, ensure_default_location(warehouse))
        categories = {row.code: row for row in ProductCategory.objects.all()}
        self.products = {}
        for index, name in enumerate(sorted(self.plan.scope), start=1):
            unit, package = product_unit(name)
            product = Product.objects.filter(name=name).first()
            if product is None:
                product = Product(sku=f"1C-{index:03d}", name=name, category=categories[product_category(name)], unit=unit)
                if unit == "BAG":
                    product.unit_weight_kg = package
                product.save()
            self.products[name] = product
        self.parties = {}
        for name, flags in sorted(self.plan.party_roles().items()):
            party = Party.objects.filter(name=name).first() or Party(name=name, note="Из 1С")
            for flag in flags or {"is_customer"}:
                setattr(party, flag, True)
            party.save()
            self.parties[name] = party
        for code in {item.article for item in self.plan.money if item.article}:
            if code not in self.articles:
                raise LoadError(f"Нет статьи с кодом {code}.")

    def place(self, product_name):
        return self.warehouses[self.plan.scope[product_name]]

    # ---------- documents ----------

    def opening(self):
        from apps.core.services import record_opening
        from apps.finance.models import OpenItem

        plan = self.plan
        stock = []
        for row in plan.stock_year:
            if row.product in plan.scope and row.opening > 0:
                stock.append({"product": self.products[row.product], "location": self.place(row.product)[1], "quantity": row.opening})
        debts = defaultdict(lambda: ZERO)
        for name, (opening, _inc, _dec, _close) in plan.debtors.items():
            if opening:
                debts[our_name(plan.names, name)] += opening
        parties = []
        for name, amount in sorted(debts.items()):
            side = OpenItem.Side.THEY_OWE if amount > 0 else OpenItem.Side.WE_OWE
            parties.append({"party": self.parties[name], "side": side, "lane": OpenItem.Lane.RECEIVABLE, "amount": abs(amount)})
        money = [{"account": self.cash, "amount": plan.cash_opening}] if plan.cash_opening else []
        record_opening(
            effective_date=date(plan.year, 1, 1),
            stock=stock,
            money=money,
            parties=parties,
            note="Начальные остатки на 01.01 по 1С: касса, долги покупателей, склад",
            actor=self.actor,
        )
        self.posted["Начальные остатки"] += 1

    def goods_in(self, month):
        from apps.core.services import record_opening

        rows = self.plan.other_in.get(month) or {}
        if not rows:
            return
        record_opening(
            effective_date=date(self.plan.year, month, 1),
            stock=[
                {"product": self.products[name], "location": self.place(name)[1], "quantity": quantity}
                for name, quantity in sorted(rows.items())
            ],
            note=(
                f"Приход товара за {readers.MONTHS[month - 1].lower()} по 1С (покупка, возврат, перемещение): "
                "приходных накладных пока нет, приход взят из «Движения запасов» минус выпуск"
            ),
            actor=self.actor,
        )
        self.posted["Приход товара за месяц"] += 1

    def production(self, month):
        from apps.production.services import record_production

        wheat = next((name for name in self.plan.scope if product_category(name) == "WHEAT"), None)
        for output in self.plan.outputs:
            if output.date.month != month:
                continue
            outputs = []
            for name, quantity, _unit in output.items:
                warehouse, location = self.place(name)
                outputs.append({"product": self.products[name], "location": location, "quantity": quantity})
            inputs = []
            milled = self.plan.wheat_use.get(output.line)
            if milled and wheat:
                inputs.append({"product": self.products[wheat], "location": self.place(wheat)[1], "quantity": milled})
            record_production(
                effective_date=output.date,
                outputs=outputs,
                inputs=inputs,
                note=f"1С: выпуск (строка {output.line})" + (". Расход пшеницы распределён по дням месяца" if inputs else ""),
                actor=self.actor,
            )
            self.posted["Выпуск"] += 1

    def sales(self, day):
        from apps.sales.services import record_sale

        for invoice in sorted((i for i in self.plan.invoices if i.date == day), key=lambda i: i.line):
            customer = self.parties[our_name(self.plan.names, invoice.customer)]
            lines = self.plan.sale_lines.get(invoice.line) or []
            if not lines:
                self.problems.append(f"{day:%d.%m}: накладная {invoice.customer} на {invoice.amount} без товаров.")
                continue
            sale = record_sale(
                customer=customer,
                effective_date=day,
                lines=[
                    {"product": self.products[name], "quantity": quantity, "price": price, "bags": None}
                    for name, quantity, price, _amount in lines
                ],
                note=f"1С: расходная накладная (строка {invoice.line})"
                + (f", оплачено {invoice.paid_percent}%" if invoice.paid_percent is not None else ""),
                actor=self.actor,
            )
            total = sum((line.amount for line in sale.lines.all()), ZERO)
            if total != invoice.amount:
                raise LoadError(f"Продажа {sale.document.number}: сумма {total}, в 1С {invoice.amount}.")
            self.sales_of_day.setdefault((customer.pk, day), sale)
            self.posted["Продажа"] += 1
            self._ship(sale, customer, day)

    def _ship(self, sale, customer, day):
        from apps.inventory.services import record_issue

        by_place = defaultdict(list)
        for line in sale.lines.select_related("product").order_by("pk"):
            warehouse, location = self.place(line.product.name)
            by_place[warehouse].append({"product": line.product, "location": location, "quantity": line.quantity, "sale_line": line})
        for warehouse, rows in by_place.items():
            note = f"Отгрузка по продаже {sale.document.number}"
            try:
                record_issue(customer=customer, warehouse=warehouse, effective_date=day, lines=rows, note=note, actor=self.actor)
                self.posted["Отгрузка в день продажи"] += 1
            except ValidationError:
                late = month_end(day.year, day.month, self.plan.until)
                record_issue(
                    customer=customer,
                    warehouse=warehouse,
                    effective_date=late,
                    lines=rows,
                    note=f"{note}. В день продажи товара на складе не было: в 1С товар по накладным не виден, "
                    "отгрузка поставлена на конец месяца",
                    actor=self.actor,
                )
                self.posted["Отгрузка в конце месяца"] += 1

    def money(self, day):
        from apps.finance.services import record_money

        items = sorted((item for item in self.plan.money if item.date == day), key=_posting_order)
        for item in items:
            account = self.accounts[item.account]
            kwargs = {
                "operation": self.operations[item.operation],
                "account": account,
                "amount": item.amount,
                "effective_date": day,
                "note": item.note,
                "actor": self.actor,
            }
            if item.operation == "deposit-to-bank":
                kwargs.update(account=self.cash, counter_account=self.bank)
            elif item.operation == "withdraw-from-bank":
                kwargs.update(account=self.bank, counter_account=self.cash)
            if item.party:
                kwargs["party"] = self.parties[item.party]
            if item.article:
                kwargs["expense_category"] = self.articles[item.article]
            if item.operation == "income":
                kwargs["counterparty"] = item.decision.row.party or ""
            if item.operation == "receive-customer":
                kwargs["payment_method"] = "QR" if item.account == BANK else ""
                if item.sale_link:
                    sale = self.sales_of_day.get((kwargs["party"].pk, day))
                    if sale is not None:
                        kwargs["sale"] = sale
            try:
                record_money(**kwargs)
            except ValidationError as error:
                raise LoadError(f"{item.decision.row.key} {day:%d.%m.%Y} {OPERATIONS[item.operation]} {item.amount}: {error}") from error
            self.posted[OPERATIONS[item.operation]] += 1

    def goods_out(self, month):
        from apps.inventory.services import record_issue

        rows = self.plan.other_out.get(month) or {}
        if not rows:
            return
        party = self.parties[OTHER_OUT_PARTY]
        when = month_end(self.plan.year, month, self.plan.until)
        by_place = defaultdict(list)
        for name, quantity in sorted(rows.items()):
            warehouse, location = self.place(name)
            by_place[warehouse].append({"product": self.products[name], "location": location, "quantity": quantity})
        for warehouse, lines in by_place.items():
            try:
                record_issue(
                    customer=party,
                    warehouse=warehouse,
                    effective_date=when,
                    lines=lines,
                    note=f"Расход товара за {readers.MONTHS[month - 1].lower()} по 1С кроме продаж и помола "
                    "(перемещение, списание): разница «Движения запасов» и «Продаж»",
                    actor=self.actor,
                )
                self.posted["Прочий расход товара за месяц"] += 1
            except ValidationError as error:
                self.problems.append(f"{readers.MONTHS[month - 1]}: прочий расход {warehouse.name} не проведён: {error}")

    # ---------- the whole year ----------

    def run(self):
        from apps.finance.models import MoneyAccount

        plan = self.plan
        with transaction.atomic():
            self.setup()
            limits = {}
            for key, account in self.accounts.items():
                floor = _flow_floor(plan, key)
                if floor < 0:
                    limits[key] = Decimal(math.ceil(-floor))
                    MoneyAccount.objects.filter(pk=account.pk).update(overdraft_limit=limits[key])
                    account.refresh_from_db()
                    self.problems.append(
                        f"{account.name}: по 1С остаток уходит в минус до {floor:,.2f}. На время загрузки разрешён минус "
                        f"{limits[key]:,.0f}, после загрузки снова 0.".replace(",", " ")
                    )
            self.opening()
            for month in range(1, plan.until.month + 1):
                self.log(f"{readers.MONTHS[month - 1]}…")
                self.goods_in(month)
                self.production(month)
                first = date(plan.year, month, 1)
                last = month_end(plan.year, month, plan.until)
                day = first
                while day <= last:
                    self.sales(day)
                    self.money(day)
                    day += timedelta(days=1)
                self.goods_out(month)
            for account in self.accounts.values():
                MoneyAccount.objects.filter(pk=account.pk).update(overdraft_limit=0)
        return self.posted


# ---------- the check against 1C ----------


def reconcile(plan):
    """Lines of the check: cash, customers and stock at the end, as in 1C and as in the program."""
    from apps.core.models import Party
    from apps.finance.models import MoneyAccount, MoneyMove
    from apps.finance.queries import party_position
    from apps.inventory.models import Product, StockMove

    out = []
    cash = MoneyAccount.objects.get(name="Основная касса")
    bank = MoneyAccount.objects.get(name="Мбанк, сом")

    def money_at(account, when):
        return MoneyMove.objects.filter(account=account, effective_date__lte=when).aggregate(t=Sum("amount_delta"))["t"] or ZERO

    out.append("## Касса")
    expected = plan.cash_opening
    by_day = defaultdict(lambda: ZERO)
    for decision in plan.decisions:
        row = decision.row
        if row.source == "приход":
            by_day[row.date] += row.amount
        elif row.source == "расход":
            by_day[row.date] -= row.amount
    ok = True
    for month in range(1, plan.until.month + 1):
        last = month_end(plan.year, month, plan.until)
        expected_month = expected + sum((v for d, v in by_day.items() if d <= last), ZERO)
        ours = money_at(cash, last)
        mark = "сходится" if ours == expected_month else f"РАЗНИЦА {ours - expected_month:,.2f}"
        ok = ok and ours == expected_month
        out.append(f"- {last:%d.%m.%Y}: 1С {expected_month:,.2f}, у нас {ours:,.2f} — {mark}")
    if plan.cash_closing is not None:
        out.append(f"- Денежный поток 1С на {plan.until:%d.%m.%Y}: {plan.cash_closing:,.2f}")
    out.append(f"\nБанк «{bank.name}» на {plan.until:%d.%m.%Y}: {money_at(bank, plan.until):,.2f} "
               "(только взносы, QR и прочие поступления; списаний со счёта в файлах нет)")

    out.append("\n## Долги покупателей на конец")
    expected_debt = defaultdict(lambda: ZERO)
    for name, (_o, _i, _d, closing) in plan.debtors.items():
        expected_debt[our_name(plan.names, name)] += closing
    names = set(expected_debt) | {p.name for p in Party.objects.filter(is_customer=True)}
    differences = 0
    total_ours = total_1c = ZERO
    for name in sorted(names):
        party = Party.objects.filter(name=name).first()
        lane = party_position(party)["receivable"].get("KGS", {}) if party else {}
        ours = lane.get("they_owe", ZERO) - lane.get("we_owe", ZERO)
        theirs = expected_debt.get(name, ZERO)
        total_ours += ours
        total_1c += theirs
        if ours != theirs:
            differences += 1
            out.append(f"- {name}: 1С {theirs:,.2f}, у нас {ours:,.2f}, разница {ours - theirs:,.2f}")
    out.append(f"- Итого: 1С {total_1c:,.2f}, у нас {total_ours:,.2f}. Покупателей с разницей: {differences}.")

    out.append("\n## Склад на конец месяца")
    stock_diff = 0
    for month in range(1, plan.until.month + 1):
        last = month_end(plan.year, month, plan.until)
        rows = {row.product: row for row in plan.stock_months.get(month, [])}
        for name in sorted(plan.scope):
            product = Product.objects.get(name=name)
            ours = StockMove.objects.filter(product=product, effective_date__lte=last).aggregate(t=Sum("qty_delta"))["t"] or ZERO
            theirs = rows[name].closing if name in rows else ZERO
            if ours != theirs:
                stock_diff += 1
                out.append(f"- {last:%d.%m}: {name}: 1С {theirs:,}, у нас {ours:,}")
    if not stock_diff:
        out.append("- Все товары на конец каждого месяца совпадают с «Движением запасов».")

    out.append("\n## Расчёты с предприятиями группы на конец (+ нам должны, − мы должны)")
    for party in Party.objects.filter(is_group=True).order_by("name"):
        lane = party_position(party)["group"].get("KGS", {})
        out.append(f"- {party.name}: {lane.get('they_owe', ZERO) - lane.get('we_owe', ZERO):,.2f}")
    loans = [p for p in Party.objects.all() if party_position(p)["loan"]]
    if loans:
        out.append("\n## Займы на конец")
        for party in loans:
            lane = party_position(party)["loan"].get("KGS", {})
            out.append(f"- {party.name}: должен {lane.get('they_owe', ZERO) - lane.get('we_owe', ZERO):,.2f}")
    suppliers = [p for p in Party.objects.filter(is_supplier=True) if party_position(p)["payable"]]
    if suppliers:
        out.append("\n## Поставщики на конец (приходных накладных ещё нет, поэтому видны только оплаты: аванс)")
        for party in suppliers:
            lane = party_position(party)["payable"].get("KGS", {})
            out.append(f"- {party.name}: аванс {lane.get('they_owe', ZERO):,.2f}")
    return "\n".join(out).replace(",", " ")
