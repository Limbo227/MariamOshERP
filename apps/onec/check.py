"""The check of a loaded year against 1C: what 1C shows and what the program has, line by line.

Every section compares the base with a 1C report the company exported: the cash desk with «Денежный поток»
(the end of every month, and a month sheet line by line), the bank with its turnover only, customers and
other settlements with «Дебиторская задолженность», the stock with «Движение запасов». The last table says
which of our operation and article every 1C article became.
"""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Sum

from apps.onec import readers
from apps.onec.loader import BANK, CURRENCY_SIGN, figure, month_end
from apps.onec.rules import OPERATIONS, our_name

ZERO = Decimal("0")
CASH_IN = ("receive-customer", "group-in", "income", "loan-return")
QR_MOVED = "qr-via-cash"


def money(value):
    return f"{value:,.2f}".replace(",", " ")


def mark(difference, explained=""):
    if not difference:
        return "сходится"
    return f"РАЗНИЦА {money(difference)}" + (f" — {explained}" if explained else "")


def table(head, rows):
    lines = ["| " + " | ".join(head) + " |", "|" + "|".join(" --- " for _ in head) + "|"]
    lines.extend("| " + " | ".join(str(cell) for cell in row) + " |" for row in rows)
    return lines


class Base:
    """What the program holds, read once."""

    def __init__(self, plan):
        from apps.finance.models import MoneyAccount, MoneyDocument, MoneyMove, OpenItem

        self.plan = plan
        self.cash = MoneyAccount.objects.get(name="Основная касса")
        self.bank = MoneyAccount.objects.get(name="Мбанк, сом")
        self.moves = MoneyMove
        self.documents = list(
            MoneyDocument.objects.filter(document__reverses__isnull=True, document__reversal__isnull=True).values(
                "account_id",
                "counter_account_id",
                "operation__code",
                "party__name",
                "counterparty",
                "amount",
                "document__effective_date",
            )
        )
        self.items = list(
            OpenItem.objects.filter(lane=OpenItem.Lane.RECEIVABLE, currency="KGS").values(
                "party__name", "side", "amount", "effective_date", "document__kind"
            )
        )
        self.payables = list(
            OpenItem.objects.filter(lane=OpenItem.Lane.PAYABLE, currency="KGS").values("party__name", "side", "amount", "effective_date")
        )

    def balance(self, account, when):
        rows = self.moves.objects.filter(account=account, effective_date__lte=when)
        return rows.aggregate(total=Sum("amount_delta"))["total"] or ZERO

    def opening(self, account, day):
        """Money at the start of a day: the day before, and the opening balances entered on that day."""
        rows = self.moves.objects.filter(account=account, effective_date=day, document__kind="OPENING")
        return self.balance(account, day - timedelta(days=1)) + (rows.aggregate(total=Sum("amount_delta"))["total"] or ZERO)

    def docs(self, start, end, **match):
        for row in self.documents:
            if not start <= row["document__effective_date"] <= end:
                continue
            if all(row[key] == value for key, value in match.items()):
                yield row

    def receivable(self, name, when):
        """Net debt of a party as a customer at the end of a day: + they owe us, − we owe."""
        return _net(self.items, name, when)

    def payable(self, name, when):
        """Net debt of a party as a supplier, in som, at the end of a day: + our advance, − we owe for goods."""
        return _net(self.payables, name, when)


def _net(items, name, when):
    total = ZERO
    for item in items:
        if item["party__name"] == name and item["effective_date"] <= when:
            total += item["amount"] if item["side"] == "THEY_OWE" else -item["amount"]
    return total


def who(row):
    return row["party__name"] or row["counterparty"] or ""


def item_who(item):
    return item.party or item.counterparty or item.decision.row.party


def reconcile(plan):
    base = Base(plan)
    out = []
    out += _cash(plan, base)
    out += _bank(plan, base)
    out += _customers(plan, base)
    out += _others(plan, base)
    out += _groups()
    out += _stock(plan)
    out += _articles(plan)
    return "\n".join(out)


# ---------- the cash desk ----------


def _cash(plan, base):
    out = ["## Касса", "", "Конец каждого месяца: остаток по строкам 1С (начальный остаток, приходы и расходы кассы) и у нас."]
    by_day = defaultdict(lambda: ZERO)
    for decision in plan.decisions:
        row = decision.row
        if row.source == "приход":
            by_day[row.date] += row.amount
        elif row.source == "расход":
            by_day[row.date] -= row.amount
    rows = []
    for month in range(1, plan.until.month + 1):
        last = month_end(plan.year, month, plan.until)
        expected = plan.cash_opening + sum((v for d, v in by_day.items() if d <= last), ZERO)
        ours = base.balance(base.cash, last)
        rows.append((f"{last:%d.%m.%Y}", money(expected), money(ours), mark(ours - expected)))
    out += [""] + table(("На конец дня", "1С", "У нас", ""), rows)
    low_day, low = None, None
    running = defaultdict(lambda: ZERO)
    for move in base.moves.objects.filter(account=base.cash).values("effective_date").annotate(total=Sum("amount_delta")):
        running[move["effective_date"]] += move["total"]
    balance = ZERO
    for day in sorted(running):
        balance += running[day]
        if low is None or balance < low:
            low_day, low = day, balance
    if low is not None:
        out.append(f"\nНаименьший остаток кассы на конец дня: {money(low)} ({low_day:%d.%m.%Y}).")
        if low < 0:
            from apps.onec.loader import cash_by_day_1c

            theirs = cash_by_day_1c(plan).get(low_day)
            if theirs == low:
                out.append(
                    "В 1С на конец этого дня касса тоже в минусе на ту же сумму (вечерний взнос в банк больше остатка, "
                    "приход на следующий день): так в данных 1С."
                )
            else:
                out.append(f"В 1С на конец этого дня {money(theirs or ZERO)}: МИНУС ПОЯВИЛСЯ ПРИ ЗАГРУЗКЕ.")
    year = readers.flow_sheet(plan.flow, bank=False)
    if year is not None and year.accounts:
        out += _cash_period(plan, base, year.accounts[0], date(plan.year, 1, 1), plan.until, lines=False)
    for month in range(1, 13):
        sheet = readers.flow_sheet(plan.flow, bank=False, month=month)
        if sheet is not None and sheet.accounts:
            start = date(plan.year, month, 1)
            out += _cash_period(plan, base, sheet.accounts[0], start, month_end(plan.year, month, plan.until), lines=True)
    return out


def _names_of_period(plan, start, end):
    """1C name of a cash line → whose money it is in the program."""
    names = {}
    for item in plan.money:
        row = item.decision.row
        if row.source == "приход" and start <= row.date <= end and row.party:
            names.setdefault(row.party, item_who(item))
    return names


def _moved_to_bank(plan, start, end):
    """Cash receipts of 1C that the program keeps on the bank account as QR: by whose money, and the lines."""
    by_who = defaultdict(lambda: ZERO)
    lines = []
    for item in plan.money:
        if item.account == BANK and item.decision.row.source == "приход" and start <= item.date <= end:
            by_who[item_who(item)] += item.amount
            lines.append(item)
    return by_who, lines


def _cash_period(plan, base, account, start, end, *, lines):
    title = f"{start:%d.%m}–{end:%d.%m.%Y}"
    out = [f"\n### {'Построчно' if lines else 'Обороты'} за {title} против листа «Денежного потока»", ""]
    rows = []
    if account.opening:
        ours = base.opening(base.cash, start)
        rows.append((f"Остаток на {account.opening[0]:%d.%m.%Y}", money(account.opening[1]), money(ours), "", mark(ours - account.opening[1])))
    moved, moved_lines = _moved_to_bank(plan, start, end)
    deposits_moved = sum(
        (d.row.amount for d in plan.decisions if d.operation == QR_MOVED and start <= d.row.date <= end), ZERO
    )
    received = defaultdict(lambda: ZERO)
    for row in base.docs(start, end, account_id=base.cash.pk):
        if row["operation__code"] in CASH_IN:
            received[who(row)] += row["amount"]
    for row in base.docs(start, end, counter_account_id=base.cash.pk, operation__code="withdraw-from-bank"):
        received["Снятие со счёта"] += row["amount"]
    total_in = sum(received.values(), ZERO)
    total_moved = sum(moved.values(), ZERO)
    expected_in = account.totals.get("Поступления", ZERO)
    rows.append(
        (
            "Поступления",
            money(expected_in),
            money(total_in),
            money(total_moved) if total_moved else "",
            mark(total_in + total_moved - expected_in),
        )
    )
    if lines:
        names = _names_of_period(plan, start, end)
        expected = defaultdict(lambda: ZERO)
        origin = defaultdict(list)
        for direction, operation, name, amount in account.lines:
            if direction != "Поступления":
                continue
            key = names.get(name, our_name(plan.names, name))
            expected[key] += amount
            origin[key].append(f"{operation}: {name}")
        for key in sorted(set(expected) | set(received) | set(moved), key=lambda k: -expected.get(k, ZERO)):
            ours = received.get(key, ZERO)
            shifted = moved.get(key, ZERO)
            label = key if origin.get(key) == [f"Прочие расчеты: {key}"] else f"{key} ({'; '.join(origin.get(key, ['нет в 1С']))})"
            rows.append(
                (f"— {label}", money(expected.get(key, ZERO)), money(ours), money(shifted) if shifted else "", mark(ours + shifted - expected.get(key, ZERO)))
            )
    paid = defaultdict(lambda: ZERO)
    for row in base.docs(start, end, account_id=base.cash.pk):
        code = row["operation__code"]
        if code not in CASH_IN and code != "deposit-to-bank":
            paid[OPERATIONS.get(code, code)] += row["amount"]
    deposits = sum((row["amount"] for row in base.docs(start, end, account_id=base.cash.pk, operation__code="deposit-to-bank")), ZERO)
    expenses_1c = account.operations.get(("Платежи", "На расходы"), ZERO)
    deposits_1c = account.operations.get(("Платежи", "Взнос наличными в банк"), ZERO)
    total_paid = sum(paid.values(), ZERO)
    rows.append(("Платежи «На расходы»", money(expenses_1c), money(total_paid), "", mark(total_paid - expenses_1c)))
    if lines:
        for name, amount in sorted(paid.items(), key=lambda pair: -pair[1]):
            rows.append((f"— у нас: {name}", "", money(amount), "", ""))
    rows.append(
        (
            "Взнос наличных в банк",
            money(deposits_1c),
            money(deposits),
            f"−{money(deposits_moved)}" if deposits_moved else "",
            mark(deposits + deposits_moved - deposits_1c, ""),
        )
    )
    if account.closing:
        ours = base.balance(base.cash, end)
        rows.append((f"Остаток на {account.closing[0]:%d.%m.%Y}", money(account.closing[1]), money(ours), "", mark(ours - account.closing[1])))
    out += table(("Строка", "1С", "У нас в кассе", "Перенесено на счёт как QR", ""), rows)
    if deposits_moved:
        out.append(
            f"\nВзносы «кюар» на {money(deposits_moved)}: в 1С оплата QR прошла через кассу и взнос; у нас эти деньги сразу на счёте, "
            "поэтому и приход в кассу, и взнос у нас меньше на ту же сумму."
        )
    if lines and moved_lines:
        out.append("\nПриходы 1С, которые у нас на счёте как QR:")
        for item in sorted(moved_lines, key=lambda item: (item.date, item.decision.row.line)):
            out.append(f"- {item.date:%d.%m} {item_who(item)}: {money(item.amount)} (строка 1С {item.decision.row.key})")
    return out


# ---------- the bank: turnover only ----------


def _bank(plan, base):
    out = ["\n## Банк «Мбанк, сом»: только обороты", ""]
    out.append(
        "Остатки банка не сверяются: списаний со счёта в файлах нет. В 1С два счёта, у нас один. "
        "Оплата QR, которую 1С провела через кассу и взнос «кюар», у нас сразу на счёте: взносов у нас меньше, QR больше на ту же сумму."
    )
    periods = [(None, date(plan.year, 1, 1), plan.until)]
    periods += [(m, date(plan.year, m, 1), month_end(plan.year, m, plan.until)) for m in range(1, 13) if readers.flow_sheet(plan.flow, bank=True, month=m)]
    rows = []
    for month, start, end in periods:
        sheet = readers.flow_sheet(plan.flow, bank=True, month=month)
        if sheet is None:
            continue
        deposits_1c = sum((a.operations.get(("Поступления", "Взнос наличными в банк"), ZERO) for a in sheet.accounts), ZERO)
        qr_1c = sum((a.operations.get(("Поступления", "От покупателя"), ZERO) for a in sheet.accounts), ZERO)
        deposits = sum((r["amount"] for r in base.docs(start, end, counter_account_id=base.bank.pk, operation__code="deposit-to-bank")), ZERO)
        qr = sum((r["amount"] for r in base.docs(start, end, account_id=base.bank.pk, operation__code="receive-customer")), ZERO)
        other = sum(
            (r["amount"] for r in base.docs(start, end, account_id=base.bank.pk) if r["operation__code"] in ("group-in", "income", "loan-return")),
            ZERO,
        )
        moved = sum((d.row.amount for d in plan.decisions if d.operation == QR_MOVED and start <= d.row.date <= end), ZERO)
        label = "год" if month is None else readers.MONTHS[month - 1].lower()
        rows.append((f"Взносы, {label}", money(deposits_1c), money(deposits), f"−{money(moved)}" if moved else "", mark(deposits + moved - deposits_1c)))
        rows.append(
            (
                f"QR от покупателей, {label}",
                money(qr_1c),
                money(qr) + (f" (и ещё {money(other)} от предприятий группы)" if other else ""),
                f"+{money(moved)}" if moved else "",
                mark(qr + other - moved - qr_1c),
            )
        )
    out += [""] + table(("Оборот", "1С (оба счёта)", "У нас", "«Кюар»", ""), rows)
    for month, start, end in periods[1:]:
        sheet = readers.flow_sheet(plan.flow, bank=True, month=month)
        by_party = defaultdict(lambda: ZERO)
        for account in sheet.accounts:
            for direction, operation, name, amount in account.lines:
                if operation == "От покупателя":
                    by_party[our_name(plan.names, name)] += amount
        ours = defaultdict(lambda: ZERO)
        for row in base.docs(start, end, account_id=base.bank.pk, operation__code="receive-customer"):
            ours[who(row)] += row["amount"]
        out.append(f"\nQR за {readers.MONTHS[month - 1].lower()} по покупателям:")
        for name in sorted(set(by_party) | set(ours)):
            out.append(f"- {name}: 1С {money(by_party[name])}, у нас {money(ours[name])} — {mark(ours[name] - by_party[name])}")
    return out


# ---------- customers and other settlements ----------


def _other_names(plan):
    names = set()
    for (kind, _month), rows in [((readers.OTHERS, None), plan.others), *plan.debt_months.items()]:
        if kind == readers.OTHERS:
            names |= {our_name(plan.names, name) for name in rows}
    return names


def _customers(plan, base):
    from apps.core.models import Party

    out = ["\n## Покупатели"]
    others = _other_names(plan)
    customers = {p.name for p in Party.objects.filter(is_customer=True)} - others
    for (kind, month), sheet in sorted(plan.debt_months.items(), key=lambda pair: pair[0][1]):
        if kind != readers.CUSTOMERS:
            continue
        start = date(plan.year, month, 1)
        before = start - timedelta(days=1)
        end = month_end(plan.year, month, plan.until)
        expected = defaultdict(lambda: [ZERO, ZERO])
        for name, row in sheet.items():
            key = our_name(plan.names, name)
            expected[key][0] += row.opening
            expected[key][1] += row.closing
        rows = []
        same = 0
        for name in sorted(set(expected) | customers):
            if name in others:
                continue
            ours_before, ours_end = base.receivable(name, before), base.receivable(name, end)
            want_before, want_end = expected[name] if name in expected else (ZERO, ZERO)
            if not any((ours_before, ours_end, want_before, want_end)):
                continue
            if ours_before == want_before and ours_end == want_end:
                same += 1
            rows.append(
                (
                    name,
                    money(want_before),
                    money(ours_before),
                    money(want_end),
                    money(ours_end),
                    mark((ours_before - want_before) or (ours_end - want_end)),
                )
            )
        total = [sum((expected[n][i] for n in expected if n not in others), ZERO) for i in (0, 1)]
        ours_total = [sum((base.receivable(n, d) for n in customers), ZERO) for d in (before, end)]
        rows.append(("**Итого**", money(total[0]), money(ours_total[0]), money(total[1]), money(ours_total[1]), mark((ours_total[0] - total[0]) or (ours_total[1] - total[1]))))
        out += [
            "",
            f"Против листа «Дебитор-Клиенты» за {readers.MONTHS[month - 1].lower()} (+ нам должны, − аванс у нас). "
            f"Покупателей с долгом: {len(rows) - 1}, из них сходятся {same}.",
            "",
        ]
        out += table(("Покупатель", f"1С на {before:%d.%m}", f"У нас на {before:%d.%m}", f"1С на {end:%d.%m}", f"У нас на {end:%d.%m}", ""), rows)
    out += ["", "За год, итоги против листа «Дебитор-Клиенты»:", ""]
    year = [sum((row[i] for name, row in plan.debtors.items() if our_name(plan.names, name) not in others), ZERO) for i in range(4)]
    opening = increase = decrease = ZERO
    for item in base.items:
        if item["party__name"] not in customers or item["effective_date"] > plan.until:
            continue
        signed = item["amount"] if item["side"] == "THEY_OWE" else -item["amount"]
        if item["document__kind"] == "OPENING":
            opening += signed
        elif item["side"] == "THEY_OWE":
            increase += item["amount"]
        else:
            decrease += item["amount"]
    closing = opening + increase - decrease
    out += table(
        ("", "1С", "У нас", ""),
        [
            ("На 01.01", money(year[0]), money(opening), mark(opening - year[0])),
            ("Увеличение (продажи)", money(year[1]), money(increase), mark(increase - year[1])),
            ("Уменьшение (оплаты)", money(year[2]), money(decrease), mark(decrease - year[2])),
            (f"На {plan.until:%d.%m}", money(year[3]), money(closing), mark(closing - year[3])),
        ],
    )
    return out


def _others(plan, base):
    if not plan.others:
        return []
    out = ["\n## Прочие расчёты 1С (лист «Дебитор-Прочее»): + нам должны, − мы должны", ""]
    out.append(
        "Начальный долг на 01.01 загружен в расчёты с покупателем, продажа закрывает его сама; товар, пришедший "
        "от них по приходной накладной, — долг поставщику. «У нас» — сумма обоих расчётов в сомах. "
        "Деньги «от учредителя» и «на расходы» в этот отчёт 1С не входят: они в расчётах с предприятиями группы."
    )
    month_sheets = {month: rows for (kind, month), rows in plan.debt_months.items() if kind == readers.OTHERS}
    rows = []
    for name, year in plan.others.items():
        ours_name = our_name(plan.names, name)
        points = [(date(plan.year, 1, 1), year.opening)]
        for month, sheet in sorted(month_sheets.items()):
            if name in sheet:
                points.append((date(plan.year, month, 1) - timedelta(days=1), sheet[name].opening))
        points.append((plan.until, year.closing))
        for when, want in points:
            ours = base.receivable(ours_name, when) + base.payable(ours_name, when)
            rows.append((name, f"{when:%d.%m.%Y}", money(want), money(ours), mark(ours - want)))
    out += [""] + table(("Контрагент 1С", "На дату", "1С", "У нас", ""), rows)
    return out


def _groups():
    from apps.core.models import Party
    from apps.finance.queries import party_position

    out = ["\n## Расчёты с предприятиями группы на конец (+ передали больше, чем получили; − получили больше)", ""]
    for party in Party.objects.filter(is_group=True).order_by("name"):
        position = party_position(party)
        lane = position["group"].get("KGS", {})
        if not lane:
            continue
        out.append(f"- {party.name}: {money(lane.get('they_owe', ZERO) - lane.get('we_owe', ZERO))}")
    loans = [p for p in Party.objects.all() if party_position(p)["loan"]]
    if loans:
        out.append("\n## Займы на конец")
        for party in loans:
            lane = party_position(party)["loan"].get("KGS", {})
            out.append(f"- {party.name}: должен {money(lane.get('they_owe', ZERO) - lane.get('we_owe', ZERO))}")
    suppliers = [p for p in Party.objects.filter(is_supplier=True).order_by("name") if party_position(p)["payable"]]
    if suppliers:
        out.append(
            "\n## Поставщики на конец: мы должны за принятый товар или аванс у поставщика. Оплаты за пшеницу и мешки "
            "идут через банк, а из банка загружены только QR: долг за них остаётся"
        )
        for party in suppliers:
            parts = []
            for currency, lane in sorted(party_position(party)["payable"].items()):
                owe, advance = lane.get("we_owe", ZERO), lane.get("they_owe", ZERO)
                if owe:
                    parts.append(f"мы должны {money(owe)} {CURRENCY_SIGN[currency]}")
                if advance:
                    parts.append(f"аванс {money(advance)} {CURRENCY_SIGN[currency]}")
            out.append(f"- {party.name}: {', '.join(parts)}")
    return out


# ---------- stock ----------


def _stock(plan):
    from apps.inventory.models import Product, StockMove

    out = ["\n## Склад на конец месяца"]
    if plan.shift:
        out.append(
            "Приход по своду: товар пришёл по датам прибытия вагонов и в объёмах свода, а не по приходным 1С "
            "(их кассир вводит позже). Разница с 1С, равная разнице приходов, отмечена «по своду»."
        )
    differences = explained = 0
    for month in range(1, plan.until.month + 1):
        last = month_end(plan.year, month, plan.until)
        rows = {row.product: row for row in plan.stock_months.get(month, [])}
        for name in sorted(plan.scope):
            product = Product.objects.get(name=name)
            ours = StockMove.objects.filter(product=product, effective_date__lte=last).aggregate(t=Sum("qty_delta"))["t"] or ZERO
            theirs = rows[name].closing if name in rows else ZERO
            if ours == theirs:
                continue
            shift = sum((value for m, value in plan.shift.get(name, {}).items() if m <= month), ZERO)
            line = f"- {last:%d.%m}: {name}: 1С {figure(theirs)}, у нас {figure(ours)}"
            if shift and ours - theirs == shift:
                explained += 1
                line += f" — по своду: приход у нас против приходных 1С {'+' if shift > 0 else '−'}{figure(abs(shift))}"
            else:
                differences += 1
            out.append(line)
    if not differences:
        out.append(
            f"- Все товары ({len(plan.scope)}) на конец каждого месяца совпадают с «Движением запасов»"
            + (f", кроме разниц по своду ({explained})." if explained else ".")
        )
    return out


# ---------- articles ----------


def _articles(plan):
    from apps.finance.models import ExpenseCategory

    names = dict(ExpenseCategory.objects.values_list("code", "name"))
    groups = defaultdict(lambda: [0, ZERO])
    for decision in plan.decisions:
        row = decision.row
        target = OPERATIONS.get(decision.operation, decision.operation)
        if decision.article:
            target += f" / {names.get(decision.article, decision.article)}"
        elif decision.party and decision.operation != "receive-customer":
            target += f" / {decision.party}"
        key = (row.source, row.operation, row.article or "—", target)
        groups[key][0] += 1
        groups[key][1] += row.amount
    rows = [
        (source, operation, article, target, count, money(total))
        for (source, operation, article, target), (count, total) in sorted(groups.items(), key=lambda pair: (pair[0][0], -pair[1][1]))
    ]
    out = ["\n## Статьи: что стало у нас из каждой статьи 1С", ""]
    out += table(("Где", "Операция 1С", "Статья 1С", "У нас: операция / статья или контрагент", "Строк", "Сумма"), rows)
    return out
