"""Posting a plan (apps.onec.loader) into a company base with no documents, and the check against 1C."""

import math
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction

from apps.onec import readers
from apps.onec.loader import (
    BANK,
    CASH,
    OTHER_OUT_PARTY,
    month_end,
    product_category,
    product_unit,
    sale_note,
)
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
        self.sale_of_invoice = {}  # invoice line → the sale it became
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
        for name, row in plan.others.items():
            # Other settlements of 1C (a company of the group buying and selling goods with us): as a customer.
            if row.opening:
                debts[our_name(plan.names, name)] += row.opening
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
            note="Начальные остатки на 01.01 по 1С: касса, долги покупателей и прочие расчёты, склад",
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
                f"Приход товара за {readers.MONTHS[month - 1].lower()} по 1С без приходной накладной (возврат, "
                "перемещение, «Сборка»): приход «Движения запасов» минус выпуск и приходные накладные"
            ),
            actor=self.actor,
        )
        self.posted["Приход товара за месяц"] += 1

    def purchases(self, month):
        """The goods that came in that month: a purchase with its receipt (a debt to the supplier), or goods only."""
        from apps.core.services import record_opening
        from apps.inventory.services import record_receipt
        from apps.procurement.services import record_purchase

        for purchase in self.plan.purchases:
            if purchase.date.month != month:
                continue
            if not purchase.priced:
                record_opening(
                    effective_date=purchase.date,
                    stock=[
                        {"product": self.products[name], "location": self.place(name)[1], "quantity": quantity}
                        for name, quantity, _price in purchase.lines
                    ],
                    note=purchase.note,
                    actor=self.actor,
                )
                self.posted["Приход товара без цены"] += 1
                continue
            supplier = self.parties[purchase.supplier]
            try:
                order = record_purchase(
                    supplier=supplier,
                    effective_date=purchase.date,
                    lines=[
                        {"product": self.products[name], "quantity": quantity, "price": price, "bags": None}
                        for name, quantity, price in purchase.lines
                    ],
                    note=purchase.note,
                    actor=self.actor,
                    currency=purchase.currency,
                )
                by_place = defaultdict(list)
                for line in order.lines.select_related("product").order_by("pk"):
                    warehouse, location = self.place(line.product.name)
                    by_place[warehouse].append(
                        {"product": line.product, "location": location, "quantity": line.quantity, "purchase_line": line}
                    )
                for warehouse, rows in by_place.items():
                    record_receipt(
                        supplier=supplier,
                        warehouse=warehouse,
                        effective_date=purchase.date,
                        lines=rows,
                        note=f"Приёмка по закупке {order.document.number}. {purchase.note}",
                        actor=self.actor,
                    )
            except ValidationError as error:
                raise LoadError(f"{purchase.date:%d.%m.%Y} {purchase.supplier}: {error} ({purchase.note[:80]}…)") from error
            self.posted["Закупка и приёмка"] += 1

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
                # The import already carries the historical consumption. Current recipes must not add to it.
                use_recipes=False,
                effective_date=output.date,
                outputs=outputs,
                inputs=inputs,
                note=f"1С: выпуск (строка {output.line})" + (". Расход пшеницы распределён по дням месяца" if inputs else ""),
                actor=self.actor,
            )
            self.posted["Выпуск"] += 1

    def sales(self, day):
        """Every invoice of the day as a sale with its goods from «Продажи», shipped the same day."""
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
                note=sale_note(
                    invoice,
                    self.plan.uneven.get(invoice.line, ()),
                    self.plan.averaged.get(invoice.line, ()),
                    paid=self.plan.paid_at_sale.get(invoice.line, Decimal("0")),
                    later=self.plan.paid_later.get(invoice.line),
                ),
                actor=self.actor,
                paid_now=self.plan.paid_at_sale.get(invoice.line),
            )
            total = sum((line.amount for line in sale.lines.all()), ZERO)
            if total != invoice.amount:
                raise LoadError(f"Продажа {sale.document.number}: сумма {total}, в 1С {invoice.amount}.")
            self.sale_of_invoice[invoice.line] = sale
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
            if item.counterparty:
                kwargs["counterparty"] = item.counterparty
            if item.operation == "receive-customer":
                kwargs["payment_method"] = "QR" if item.account == BANK else ""
                if item.sale_line is not None:
                    kwargs["sale"] = self.sale_of_invoice[item.sale_line]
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
                self.purchases(month)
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
