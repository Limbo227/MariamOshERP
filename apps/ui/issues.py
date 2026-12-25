"""Warehouse issue journal, its three operations and the write-off directory."""

from decimal import Decimal
from uuid import uuid4

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.forms import formset_factory
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.core.audit import write_audit
from apps.core.models import AuditEntry, Currency, Document, Party
from apps.core.quantities import line_amount
from apps.inventory import issues
from apps.inventory.issues import Op
from apps.inventory.models import Product, StorageLocation, Warehouse, WriteOffArticle
from apps.ui.fields import (
    StyledForm,
    StyledModelForm,
    date_field,
    parse_day,
    price_field,
    qty_field,
)
from apps.ui.formatting import format_price, unit_label
from apps.ui.http import (
    cancel_request,
    erp_page,
    error_text,
    pager,
    remove_or_disable,
    show_cancelled,
    without_cancelled,
)


class Header(StyledForm):
    operation = forms.ChoiceField(label="Вид операции")
    effective_date = date_field("Дата")
    warehouse = forms.ModelChoiceField(
        label="Склад отправления", queryset=Warehouse.objects.filter(active=True)
    )
    customer = forms.ModelChoiceField(
        label="Предприятие группы",
        required=False,
        queryset=Party.objects.filter(active=True, is_group=True),
    )
    currency = forms.ChoiceField(
        label="Валюта", choices=Currency.choices, initial=Currency.KGS, required=False
    )
    source_number = forms.CharField(
        label="Номер документа элеватора", required=False, max_length=64
    )
    article = forms.ModelChoiceField(
        label="Статья списания",
        required=False,
        queryset=WriteOffArticle.objects.filter(active=True),
    )
    recipient = forms.CharField(label="Получатель (необязательно)", required=False, max_length=160)
    note = forms.CharField(label="Комментарий", required=False, max_length=1000)
    submission = forms.UUIDField(widget=forms.HiddenInput, initial=uuid4)
    revision = forms.IntegerField(widget=forms.HiddenInput, initial=0)

    def __init__(self, *args, previous=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["operation"].choices = issues.operations()
        if previous:
            self.fields["operation"].disabled = True
            self.fields["customer"].disabled = True

    def clean(self):
        values = super().clean()
        op = values.get("operation")
        for field, kind in (
            ("customer", Op.GROUP),
            ("currency", Op.GROUP),
            ("article", Op.WRITE_OFF),
            ("source_number", Op.MILL),
        ):
            if kind != op:
                values.pop(field, None)
            elif not values.get(field) and field not in self.errors:
                self.add_error(field, "Обязательное поле.")
        if op != Op.WRITE_OFF:
            values.pop("recipient", None)
        return values


class Row(StyledForm):
    product = forms.ModelChoiceField(label="Товар", queryset=Product.objects.none())
    location = forms.ModelChoiceField(
        label="Место хранения",
        queryset=StorageLocation.objects.none(),
        required=False,
        empty_label="Автоматически",
    )
    quantity = qty_field("Количество")
    price = price_field("Цена")

    def __init__(self, *args, products, places, commercial, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["product"].queryset = products
        self.fields["product"].label_from_instance = lambda p: f"{p.name} · {p.sku}"
        self.fields["location"].queryset = places
        # The form offers only the chosen warehouse, so its name would just push the place out of sight.
        self.fields["location"].label_from_instance = lambda loc: loc.name
        self.fields["price"].required = commercial
        self.fields["price"].disabled = not commercial and self.is_bound


Lines = formset_factory(
    Row, min_num=1, validate_min=True, max_num=100, validate_max=True, extra=0, can_delete=True
)


def _journal():
    return (
        issues.standalone()
        .select_related(
            "document", "document__actor", "document__reversal", "warehouse", "article", "customer"
        )
        .prefetch_related("lines")
    )


def _summarize(issue):
    issue.cancelled = hasattr(issue.document, "reversal")
    issue.posted = issue.document.state == Document.State.POSTED
    issue.total = (
        sum((line.amount for line in issue.lines.all()), Decimal(0)) if issue.currency else None
    )
    return issue


@erp_page
def issue_list(request):
    qs = _journal().order_by("-document__effective_date", "-pk")
    if not show_cancelled(request):
        qs = without_cancelled(qs)
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(
            Q(document__number__icontains=q)
            | Q(source_number__icontains=q)
            | Q(recipient__icontains=q)
            | Q(lines__product_name__icontains=q)
            | Q(lines__product__sku__icontains=q)
            | Q(article_name__icontains=q)
        ).distinct()
    for key in ("warehouse", "article", "customer"):
        value = request.GET.get(key, "")
        if value.isdecimal() and len(value) < 19:
            qs = qs.filter(**{key + "_id": value})
    op = request.GET.get("operation")
    if op:
        qs = qs.filter(operation=op)
    for key, lookup in (("date_from", "gte"), ("date_to", "lte")):
        day = parse_day(request.GET.get(key))
        if day:
            qs = qs.filter(**{"document__effective_date__" + lookup: day})
    page, query = pager(request, qs)
    return render(
        request,
        "ui/issue_list.html",
        {
            "page": page,
            "rows": [_summarize(i) for i in page],
            "query": query,
            "filters": request.GET,
            "operations": issues.operations(),
            "warehouses": Warehouse.objects.all(),
            "articles": WriteOffArticle.objects.all(),
            "customers": Party.objects.filter(is_group=True),
        },
    )


@erp_page
def balances(request):
    day = parse_day(request.GET.get("day"))
    warehouse = request.GET.get("warehouse", "")
    previous = request.GET.get("previous", "")
    if not day or not warehouse.isdecimal() or len(warehouse) > 18:
        return JsonResponse({"stock": {}})
    store = get_object_or_404(Warehouse, pk=warehouse, active=True)
    old = None
    if previous.isdecimal() and len(previous) <= 18:
        old = get_object_or_404(issues.standalone(), pk=previous, document__reversal__isnull=True)
    stock = {}
    for (product, loc), qty in issues.stock_at(store, day, old).items():
        stock.setdefault(product, {})[loc] = qty
    return JsonResponse({"stock": stock})


@erp_page
def issue_edit(request, pk=None):
    previous, initial, rows = None, {}, []
    data = request.POST if request.method == "POST" else None
    if pk:
        previous = get_object_or_404(_journal(), pk=pk, document__reversal__isnull=True)
        initial = dict(
            operation=previous.operation,
            warehouse=previous.warehouse_id,
            customer=previous.customer_id,
            currency=previous.currency,
            article=previous.article_id,
            source_number=previous.source_number,
            recipient=previous.recipient,
            effective_date=previous.document.effective_date,
            note=previous.document.note,
            revision=previous.revision,
            submission=previous.submission,
        )
        rows = [
            dict(
                product=r.product_id,
                quantity=r.quantity,
                price=r.invoice_price,
                location=r.location_id,
            )
            for r in previous.lines.all()
        ]
    elif request.GET.get("operation") in dict(issues.operations()):
        initial["operation"] = request.GET["operation"]
    form = Header(data, initial=initial, previous=previous)
    products = Product.objects.filter(active=True).order_by("name", "pk")
    places = StorageLocation.objects.filter(active=True, warehouse__active=True).select_related(
        "warehouse"
    )
    commercial = form["operation"].value() == Op.GROUP
    lines = Lines(
        data,
        initial=rows,
        prefix="lines",
        form_kwargs={"products": products, "places": places, "commercial": commercial},
    )
    total = None
    if data is not None and form.is_valid() and lines.is_valid():
        items = [row for row in lines.cleaned_data if row and not row.get("DELETE")]
        if commercial:
            total = sum(line_amount(r["quantity"], r["price"]) for r in items)
        action = data.get("action")
        if action in ("draft", "post"):
            try:
                issue = issues.save_issue(
                    **form.cleaned_data,
                    actor=request.user,
                    previous=previous,
                    lines=items,
                    post=action == "post",
                )
            except ValidationError as exc:
                form.add_error(None, error_text(exc))
            else:
                messages.success(
                    request, "Накладная проведена." if action == "post" else "Черновик записан."
                )
                return redirect("issue_detail", issue.pk)
    return render(
        request,
        "ui/issue_form.html",
        {
            "form": form,
            "lines": lines,
            "previous": previous,
            "total": total,
            "catalog": {
                p.pk: {
                    "unit": unit_label(p.unit),
                    "grain": p.kind == Product.Kind.GRAIN,
                    "pack": p.package_kg,
                }
                for p in products
            },
            "places": {loc.pk: loc.warehouse_id for loc in places},
        },
    )


@erp_page
def issue_detail(request, pk):
    issue = _summarize(get_object_or_404(_journal(), pk=pk))
    rows = list(issue.lines.select_related("location").order_by("pk"))
    for row in rows:
        row.price_text = format_price(row.invoice_price)
    return render(
        request, "ui/issue_detail.html", {"issue": issue, "doc": issue.document, "rows": rows}
    )


@erp_page
@require_POST
def issue_action(request, pk):
    issue = get_object_or_404(issues.standalone(), pk=pk)
    action = request.POST.get("action")
    day, note = None, ""
    if action == "reverse":
        day, note = cancel_request(request)
        if not day:
            return redirect("issue_detail", pk)
    try:
        issues.issue_action(
            issue,
            action,
            actor=request.user,
            revision=int(request.POST.get("revision", "")),
            day=day,
            note=note,
        )
    except ValueError:
        messages.error(request, "Обновите страницу накладной.")
    except ValidationError as exc:
        messages.error(request, error_text(exc))
    else:
        messages.success(
            request,
            {
                "post": "Проведено.",
                "unpost": "Накладная возвращена в черновик.",
                "reverse": "Накладная отменена с записью в журнале.",
                "delete": "Накладная удалена.",
            }[action],
        )
        if action == "delete":
            return redirect("issue_list")
    return redirect("issue_detail", pk)


class ArticleForm(StyledModelForm):
    class Meta:
        model = WriteOffArticle
        fields = ["name", "description", "active"]

    def clean_name(self):
        name = self.cleaned_data["name"]
        others = WriteOffArticle.objects.exclude(pk=self.instance.pk)
        if any(v.casefold() == name.casefold() for v in others.values_list("name", flat=True)):
            raise ValidationError("Такая статья уже есть.")
        return name


@erp_page
def article_list(request):
    return render(request, "ui/article_list.html", {"articles": WriteOffArticle.objects.all()})


@erp_page
@transaction.atomic
def article_edit(request, pk=None):
    article = get_object_or_404(WriteOffArticle, pk=pk) if pk else None
    form = ArticleForm(request.POST if request.method == "POST" else None, instance=article)
    if form.is_valid():
        article = form.save()
        write_audit(
            action=AuditEntry.Action.UPDATED if pk else AuditEntry.Action.CREATED,
            actor=request.user,
            target_type="write_off_article",
            target_id=article.pk,
            snapshot=form.cleaned_data,
        )
        messages.success(request, "Статья списания сохранена.")
        return redirect("article_list")
    return render(
        request,
        "ui/directory_form.html",
        {
            "form": form,
            "heading": "Статья списания" if pk else "Новая статья списания",
            "cancel": "article_list",
            "delete_url": reverse("article_delete", args=[pk]) if pk else "",
            "delete_confirm": "Удалить статью списания?",
            "note": "Снимите отметку «Активна», чтобы скрыть статью в новых накладных. Старые документы сохранят название.",
        },
    )


@erp_page
@require_POST
@transaction.atomic
def article_delete(request, pk):
    article = get_object_or_404(WriteOffArticle, pk=pk)
    response = remove_or_disable(request, article, name=article.name, back="article_list")
    if article.pk is None:
        write_audit(
            action=AuditEntry.Action.DELETED,
            actor=request.user,
            target_type="write_off_article",
            target_id=pk,
            detail=article.name,
        )
    return response
