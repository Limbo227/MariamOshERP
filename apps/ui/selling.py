"""Продажа: the cashier sells, ships and takes money in one screen. Debt is shown, never blocked."""

from decimal import Decimal

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Prefetch, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.core.models import Currency, Party
from apps.finance.models import CashOperation, MoneyAccount, MoneyDocument, PaymentMethod
from apps.finance.queries import party_amount
from apps.inventory.models import Product
from apps.sales.models import Sale, SaleLine
from apps.sales.services import (
    delete_sale,
    sale_change_blocker,
    sale_issues,
    sale_payments,
    sell_and_ship,
    update_sale,
)
from apps.ui.fields import parse_day
from apps.ui.formatting import format_money, format_price, format_qty
from apps.ui.http import erp_page, error_text, pager
from apps.ui.lines import Catalog, blank_rows, finished_products, read_rows, to_number


def _catalog():
    return Catalog(finished_products(), with_prices=True)


def _method_of(account):
    return PaymentMethod.CASH if account.kind == MoneyAccount.Kind.CASH else PaymentMethod.TRANSFER


def _default_account(accounts, method):
    kind = MoneyAccount.Kind.CASH if method == PaymentMethod.CASH else MoneyAccount.Kind.BANK
    return next((a.pk for a in accounts if a.kind == kind), "")


def _account_for(accounts, method, chosen):
    """Cash goes to a cash desk, QR and transfer to a bank account in soms."""
    kind = MoneyAccount.Kind.CASH if method == PaymentMethod.CASH else MoneyAccount.Kind.BANK
    fitting = [a for a in accounts if a.kind == kind]
    return next((a for a in fitting if str(a.pk) == str(chosen)), fitting[0] if fitting else None)


def _accounts():
    return MoneyAccount.objects.filter(active=True, currency=Currency.KGS).order_by("kind", "name")


def customer_position(customer):
    """Debt, advance and the last dates the cashier wants to see before selling on credit."""
    if customer is None:
        return None
    debt = party_amount(customer, "receivable", "they_owe", Currency.KGS)
    advance = party_amount(customer, "receivable", "we_owe", Currency.KGS)
    last_sale = (
        Sale.objects.filter(customer=customer, document__reversal__isnull=True)
        .order_by("-document__effective_date", "-pk")
        .values_list("document__effective_date", flat=True)
        .first()
    )
    last_payment = (
        MoneyDocument.objects.filter(
            party=customer,
            operation__effect=CashOperation.Effect.RECEIVE_FROM_PARTY,
            document__reversal__isnull=True,
        )
        .order_by("-document__effective_date", "-pk")
        .values_list("document__effective_date", flat=True)
        .first()
    )
    days = (timezone.localdate() - last_payment).days if last_payment else None
    return {
        "customer": customer,
        "debt": debt,
        "advance": advance,
        "last_sale": last_sale,
        "last_payment": last_payment,
        "days_since_payment": days,
    }


def sale_figures(sale):
    lines = list(sale.lines.select_related("product").order_by("pk"))
    total = sum((line.amount for line in lines), Decimal("0"))
    paid = sum((money.amount for money in sale_payments(sale)), Decimal("0"))
    shown = []
    for line in lines:
        product = line.product
        if product.unit == Product.Unit.KG and product.package_kg and line.bags:
            count, unit, price = line.bags, "меш.", (line.price * product.package_kg).quantize(Decimal("0.01"))
            weight = line.quantity
        elif product.unit == Product.Unit.BAG:
            count, unit, price = line.quantity, "меш.", line.price
            weight = line.quantity * (product.unit_weight_kg or 0)
        else:
            count, unit, price = line.quantity, product.get_unit_display(), line.price
            weight = line.quantity if product.unit == Product.Unit.KG else None
        shown.append({"line": line, "count": count, "unit": unit, "price": price, "weight": weight})
    sacks = sum((int(row["count"]) for row in shown if row["unit"] == "меш."), 0)
    weight = sum((row["weight"] for row in shown if row["weight"] is not None), Decimal("0"))
    return {"lines": shown, "total": total, "paid": paid, "credit": total - paid, "sacks": sacks, "weight": weight}


@erp_page
def sale_list(request):
    day = request.GET.get("day") or ""
    customer_id = request.GET.get("customer") or ""
    sales = (
        Sale.objects.select_related("document", "document__reversal", "customer")
        .prefetch_related(Prefetch("lines", queryset=SaleLine.objects.select_related("product")))
        .order_by("-document__effective_date", "-pk")
    )
    if day:
        if parse_day(day) is not None:
            sales = sales.filter(document__effective_date=parse_day(day))
        else:
            day = ""
    if customer_id.isdigit():
        sales = sales.filter(customer_id=customer_id)
    page, query = pager(request, sales, per_page=30)
    paid = {
        row["sale_id"]: row["paid"]
        for row in MoneyDocument.objects.filter(sale__in=list(page), document__reversal__isnull=True)
        .values("sale_id")
        .annotate(paid=Sum("amount"))
    }
    methods = {}
    for sale_id, method in MoneyDocument.objects.filter(sale__in=list(page), document__reversal__isnull=True).values_list(
        "sale_id", "payment_method"
    ):
        methods.setdefault(sale_id, set()).add(PaymentMethod(method).label if method else "")
    from apps.inventory.models import IssueLine

    shipped = set(
        IssueLine.objects.filter(sale_line__sale__in=list(page), issue__document__reversal__isnull=True).values_list(
            "sale_line__sale_id", flat=True
        )
    )
    rows = []
    totals = {"total": Decimal("0"), "paid": Decimal("0"), "credit": Decimal("0")}
    for sale in page:
        total = sum((line.amount for line in sale.lines.all()), Decimal("0"))
        got = paid.get(sale.pk, Decimal("0"))
        cancelled = hasattr(sale.document, "reversal")
        rows.append(
            {
                "sale": sale,
                "total": total,
                "paid": got,
                "credit": total - got,
                "cancelled": cancelled,
                "shipped": sale.pk in shipped,
                "method": ", ".join(sorted(label for label in methods.get(sale.pk, ()) if label)),
                "products": ", ".join(line.product.name for line in sale.lines.all()),
            }
        )
        if not cancelled:
            totals["total"] += total
            totals["paid"] += got
            totals["credit"] += total - got
    customers = Party.objects.filter(is_customer=True, active=True).order_by("name")
    return render(
        request,
        "ui/sale_list.html",
        {
            "rows": rows,
            "page": page,
            "query": query,
            "totals": totals,
            "day": day,
            "customer_id": customer_id,
            "customers": customers,
        },
    )


@erp_page
def sale_customer(request):
    """HTMX: the debt box under the customer field."""
    customer_id = request.GET.get("customer") or ""
    customer = Party.objects.filter(pk=customer_id, is_customer=True).first() if customer_id.isdigit() else None
    return render(request, "ui/_customer_position.html", {"position": customer_position(customer)})


def _form_from_sale(sale, accounts):
    """The sale as the cashier typed it: sacks and price per sack, the money taken with it."""
    figures = sale_figures(sale)
    payments = list(sale_payments(sale))
    default_account = _default_account(accounts, PaymentMethod.CASH)
    form = {
        "effective_date": sale.document.effective_date,
        "customer": str(sale.customer_id),
        "paid": format_money(figures["paid"]) if figures["paid"] else "",
        "account": str(payments[0].account_id if payments else default_account),
        "method": (payments[0].payment_method or _method_of(payments[0].account)) if payments else PaymentMethod.CASH,
        "driver": sale.driver,
        "vehicle": sale.vehicle,
        "note": sale.document.note,
    }
    rows = [
        {
            "product": row["line"].product.name,
            "count": format_qty(row["count"]),
            "price": format_price(row["price"]),
            "error": "",
        }
        for row in figures["lines"]
    ]
    return form, rows


def _sale_menu(sale):
    return [
        {"label": "Накладная (печать)", "url": reverse("sale_print", args=[sale.pk])},
        {"label": "Новая продажа", "url": reverse("sale_create")},
        {
            "label": "Удалить",
            "url": reverse("sale_delete", args=[sale.pk]),
            "post": True,
            "danger": True,
            "confirm": "Удалить продажу? Товар вернётся на склад, оплата уйдёт из кассы, долг покупателя по ней снимется.",
        },
    ]


def _sale_page(request, sale=None):
    """One form for a new sale and for an existing one (1C style: open, change, post again)."""
    catalog = _catalog()
    accounts = list(_accounts())
    customers = Party.objects.filter(is_customer=True, active=True).order_by("name")
    if sale is not None:
        customers = Party.objects.filter(Q(is_customer=True, active=True) | Q(pk=sale.customer_id)).order_by("name")
        form, shown = _form_from_sale(sale, accounts)
        while len(shown) < 4:
            shown.extend(blank_rows(1))
    else:
        form = {
            "effective_date": timezone.localdate(),
            "customer": request.GET.get("customer") or "",
            "paid": "",
            "account": str(_default_account(accounts, PaymentMethod.CASH)),
            "method": PaymentMethod.CASH,
            "driver": "",
            "vehicle": "",
            "note": "",
        }
        shown = blank_rows(6)
    locked = sale_change_blocker(sale) if sale is not None else ""
    # A sale paid in several ways (cash and QR) does not fit the one payment of the form: its
    # payments are shown as a list and written again as they were.
    kept_payments = list(sale_payments(sale)) if sale is not None else []
    if len(kept_payments) < 2:
        kept_payments = []
    error = ""
    if request.method == "POST" and not locked:
        for key in ("customer", "paid", "account", "method", "driver", "vehicle", "note"):
            form[key] = (request.POST.get(key) or "").strip()
        problems = []
        typed = parse_day(request.POST.get("effective_date"))
        if typed is None:
            problems.append("Укажите дату в виде ДД/ММ/ГГГГ.")
        else:
            form["effective_date"] = typed
        customer = customers.filter(pk=form["customer"]).first() if form["customer"].isdigit() else None
        if customer is None:
            problems.append("Выберите покупателя.")
        try:
            paid = to_number(form["paid"]) or Decimal("0")
        except ValueError:
            paid = Decimal("0")
            problems.append("Оплата: введите число.")
        if form["method"] not in PaymentMethod.values:
            form["method"] = PaymentMethod.CASH
        account = _account_for(accounts, form["method"], form["account"])
        if kept_payments:
            paid, account = Decimal("0"), None
        if paid > 0 and account is None:
            if form["method"] == PaymentMethod.CASH:
                problems.append("Нет кассы для наличных. Заведите её: Финансы → Кассы → Добавить кассу.")
            else:
                problems.append("Нет банковского счёта в сомах (Мбанк). Заведите его: Финансы → Банковские счета.")
        rows, shown, bad = read_rows(request, catalog, with_price=True)
        if bad:
            problems.append("Проверьте строки товаров, отмеченные красным.")
        if not problems:
            values = dict(
                customer=customer,
                effective_date=form["effective_date"],
                lines=rows,
                paid=paid,
                account=account,
                payment_method=form["method"],
                driver=form["driver"],
                vehicle=form["vehicle"],
                note=form["note"],
                actor=request.user,
            )
            try:
                if sale is not None:
                    saved = update_sale(sale, **values, keep_payments=bool(kept_payments))
                else:
                    saved = sell_and_ship(**values)
            except ValidationError as exc:
                problems.append(error_text(exc))
            else:
                figures = sale_figures(saved)
                verb = "изменена и проведена заново" if sale is not None else "проведена"
                text = f"Продажа {saved.document.number} {verb}: товар отгружен"
                if figures["paid"]:
                    text += f", оплачено {format_money(figures['paid'])} сом"
                if figures["credit"]:
                    text += f", в долг {format_money(figures['credit'])} сом"
                messages.success(request, text + ".")
                if sale is not None:
                    return redirect("sale_list")
                return redirect("sale_print", saved.pk)
        error = " ".join(problems)
        while len(shown) < (4 if sale is not None else 6):
            shown.extend(blank_rows(1))
    selected = customers.filter(pk=form["customer"]).first() if str(form["customer"]).isdigit() else None
    context = {
        "catalog": catalog,
        "catalog_info": catalog.info,
        "rows": shown,
        "form": form,
        "customers": customers,
        "accounts": accounts,
        "methods": PaymentMethod.choices,
        "has_cash": any(a.kind == MoneyAccount.Kind.CASH for a in accounts),
        "has_bank": any(a.kind == MoneyAccount.Kind.BANK for a in accounts),
        "position": customer_position(selected),
        "error": error,
        "sale": sale,
        "kept_payments": kept_payments,
    }
    if sale is not None:
        from apps.finance.queries import item_remaining

        own = sum((item_remaining(item) for item in sale.document.open_items.all()), Decimal("0"))
        position = context["position"]
        context.update(
            {
                "debt_base": (position["debt"] - own) if position and selected and selected.pk == sale.customer_id else None,
                "state": "cancelled" if locked else "posted",
                "unshipped": not sale_issues(sale).exists(),

                "locked": locked,
                "doc_menu": [] if locked else _sale_menu(sale),
                "print_url": reverse("sale_print", args=[sale.pk]),
            }
        )
    return render(request, "ui/sale_form.html", context)


@erp_page
def sale_create(request):
    return _sale_page(request)


@erp_page
def sale_detail(request, pk):
    """The sale opened from the journal: the same form it was made in."""
    sale = get_object_or_404(Sale.objects.select_related("document", "customer"), pk=pk)
    return _sale_page(request, sale)


@erp_page
def sale_print(request, pk):
    """Накладная — the printed form of the sale."""
    sale = get_object_or_404(Sale.objects.select_related("document", "document__actor", "customer"), pk=pk)
    reversal = getattr(sale.document, "reversal", None)
    figures = sale_figures(sale)
    return render(
        request,
        "ui/sale_detail.html",
        {
            "sale": sale,
            "figures": figures,
            "issues": sale_issues(sale).select_related("document", "warehouse"),
            "payments": sale_payments(sale),
            "position": customer_position(sale.customer),
            "reversal": reversal,
            "amount_words": amount_in_words(figures["total"]),
            "today": timezone.localdate(),
            "organization": _organization(),
        },
    )


def _organization():
    from apps.core.models import Organization

    return Organization.objects.first()


@erp_page
@require_POST
def sale_delete(request, pk):
    sale = get_object_or_404(Sale.objects.select_related("document"), pk=pk)
    number = sale.document.number
    try:
        delete_sale(sale, actor=request.user)
    except ValidationError as exc:
        messages.error(request, error_text(exc))
        return redirect("sale_detail", pk)
    messages.success(request, f"Продажа {number} удалена: товар вернулся на склад, оплата и долг сняты.")
    return redirect("sale_list")


def amount_in_words(amount):
    """405000.00 → «Четыреста пять тысяч сом 00 тыйын»."""
    amount = Decimal(amount).quantize(Decimal("0.01"))
    whole = int(amount)
    cents = int((amount - whole) * 100)
    units = ["", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять"]
    units_f = ["", "одна", "две", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять"]
    teens = ["десять", "одиннадцать", "двенадцать", "тринадцать", "четырнадцать", "пятнадцать",
             "шестнадцать", "семнадцать", "восемнадцать", "девятнадцать"]
    tens = ["", "", "двадцать", "тридцать", "сорок", "пятьдесят", "шестьдесят", "семьдесят", "восемьдесят", "девяносто"]
    hundreds = ["", "сто", "двести", "триста", "четыреста", "пятьсот", "шестьсот", "семьсот", "восемьсот", "девятьсот"]

    def form(n, forms):
        if 10 < n % 100 < 20:
            return forms[2]
        if n % 10 == 1:
            return forms[0]
        if 2 <= n % 10 <= 4:
            return forms[1]
        return forms[2]

    def three(n, feminine=False):
        words = [hundreds[n // 100]]
        rest = n % 100
        if 10 <= rest < 20:
            words.append(teens[rest - 10])
        else:
            words.append(tens[rest // 10])
            words.append((units_f if feminine else units)[rest % 10])
        return " ".join(w for w in words if w)

    parts = []
    millions, thousands, rest = whole // 1_000_000, (whole // 1000) % 1000, whole % 1000
    if millions:
        parts.append(f"{three(millions)} {form(millions, ['миллион', 'миллиона', 'миллионов'])}")
    if thousands:
        parts.append(f"{three(thousands, True)} {form(thousands, ['тысяча', 'тысячи', 'тысяч'])}")
    if rest or not parts:
        parts.append(three(rest) or "ноль")
    text = " ".join(parts)
    return f"{text[0].upper()}{text[1:]} сом {cents:02d} тыйын"

