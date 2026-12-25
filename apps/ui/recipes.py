"""One row per finished product. Users only enter what is used for a single unit."""
import re
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.forms import formset_factory
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.inventory.checks import counts_in_sacks, ensure_whole
from apps.inventory.models import Product
from apps.inventory.queries import on_hand
from apps.production.recipes import latest_recipes, materials, save_recipe, versions
from apps.ui.fields import StyledForm, qty_field
from apps.ui.formatting import format_qty, unit_label
from apps.ui.http import erp_page, error_text
from apps.ui.lines import finished_products


def _key(value):
    return " ".join(value.casefold().split())


def _match_key(name):
    # Only suggest exact matches after removing the generic words, punctuation and spaces.
    name = re.sub(r"\b(?:мешок|мука)\b", "", name.casefold().replace("c", "с"))
    return re.sub(r"[^а-яёa-z0-9]+", "", name)


def _unit(product):
    return "мешок" if counts_in_sacks(product) else unit_label(product.unit)


def _label(item):
    return f"{item.name} · {item.sku}"


def _legacy(product):
    return product.sack if counts_in_sacks(product) and product.sack_id else None


@erp_page
def recipe_list(request):
    products = list(finished_products().select_related("sack", "category"))
    mapping = latest_recipes([p.pk for p in products])
    rows = []
    counts = {"active": 0, "missing": 0, "disabled": 0}
    for product in products:
        version = mapping.get(product.pk)
        legacy = _legacy(product) if not version else None
        status = "active" if legacy or (version and version.enabled) else "disabled" if version else "missing"
        counts[status] += 1
        rows.append({"product": product, "unit": _unit(product), "version": version, "legacy": legacy, "status": status})
    return render(request, "ui/recipe_list.html", {"rows": rows, "counts": counts})


class MaterialLine(StyledForm):
    material = forms.CharField(label="Материал", max_length=220)
    quantity = qty_field("Расход")
    unit = forms.CharField(required=False)

    def __init__(self, *args, lookup, **kwargs):
        super().__init__(*args, **kwargs)
        self.lookup = lookup
        self.fields["material"].widget.attrs.update({
            "list": "materials", "autocomplete": "off", "placeholder": "Название или код", "aria-label": "Материал",
        })
        self.fields["quantity"].widget.attrs.update({"aria-label": "Расход на единицу", "placeholder": "1"})

    def clean_material(self):
        item = self.lookup.get(_key(self.cleaned_data["material"]))
        if not item:
            raise forms.ValidationError("Выберите материал из подсказок или введите его точный код.")
        return item

    def clean(self):
        data = super().clean()
        item, qty = data.get("material"), data.get("quantity")
        if not item or qty is None:
            return data
        unit = data.get("unit") or item.unit
        if (item.unit, unit) in (("KG", "G"), ("L", "ML")):
            qty /= 1000
        elif unit != item.unit:
            self.add_error("material", "Проверьте единицу измерения материала.")
        if qty != qty.quantize(Decimal("0.001")):
            self.add_error("quantity", "Укажите целое количество граммов или миллилитров.")
        try:
            ensure_whole(item, qty)
        except ValidationError as exc:
            self.add_error("quantity", exc)
        if "quantity" not in self.errors:
            data["quantity"] = qty
        return data


class MaterialSet(forms.BaseFormSet):
    def clean(self):
        super().clean()
        seen = set()
        for form in self.forms:
            if self._should_delete_form(form):
                continue
            product = form.cleaned_data.get("material")
            if product and product.pk in seen:
                form.add_error("material", "Материал повторяется. Объедините расход в одной строке.")
            if product:
                seen.add(product.pk)


MaterialForms = formset_factory(MaterialLine, formset=MaterialSet, extra=0, min_num=1, validate_min=True, can_delete=True)


def _options(items):
    lookup, info = {}, {}
    balances = on_hand(items)
    for item in items:
        label = _label(item)
        for value in (item.name, item.sku, label):
            key = _key(value)
            lookup[key] = item if key not in lookup or lookup[key] == item else None
        info[label] = {
            "name": item.name, "sku": item.sku, "unit": item.unit, "label": unit_label(item.unit),
            "stock": format_qty(balances.get(item.pk, (0,))[0]),
        }
    return lookup, info


def _initial(product, current, items):
    if current:
        return [
            {"material": _label(r.product), "quantity": format_qty(r.quantity), "unit": r.product.unit}
            for r in current.materials.all()
        ], ""
    item = _legacy(product)
    hint = "Подставлена прежняя привязка мешка. После сохранения расход будет идти только по рецепту."
    if not item and counts_in_sacks(product):
        matches = [m for m in items if m.kind == Product.Kind.PACKAGING and _match_key(m.name) == _match_key(product.name)]
        if len(matches) == 1:
            item = matches[0]
            hint = "Нашли похожий мешок по названию. Проверьте сорт, марку и вес перед сохранением."
    if item:
        return [{"material": _label(item), "quantity": 1, "unit": item.unit}], hint
    return [], ""


@erp_page
def recipe_detail(request, pk):
    product = get_object_or_404(finished_products().select_related("sack"), pk=pk)
    history = list(versions().filter(product=product))
    current = history[0] if history else None
    return render(request, "ui/recipe_detail.html", {
        "product": product, "unit": _unit(product), "current": current, "history": history,
        "legacy": _legacy(product) if not current else None,
    })


@erp_page
def recipe_edit(request, pk):
    product = get_object_or_404(finished_products().select_related("sack"), pk=pk)
    current = versions().filter(product=product).first()
    items = list(materials())
    lookup, info = _options(items)
    initial, hint = _initial(product, current, items)
    data = request.POST if request.method == "POST" else None
    lines = MaterialForms(data, prefix="lines", initial=initial, form_kwargs={"lookup": lookup})
    number = current.number if current else 0
    error = ""
    if data is not None:
        if data.get("version") != str(number):
            error = "Рецепт уже изменён. Откройте актуальную версию перед сохранением."
        elif lines.is_valid():
            values = [(row["material"], row["quantity"]) for row in lines.cleaned_data if row and not row.get("DELETE")]
            try:
                saved = save_recipe(product=product, lines=values, author=request.user, expected_version=number)
            except ValidationError as exc:
                error = error_text(exc)
            else:
                messages.success(request, f"Рецепт «{product.name}» сохранён. Версия {saved.number} действует для новых выпусков.")
                return redirect("recipe_list")
    return render(request, "ui/recipe_edit.html", {
        "product": product, "unit": _unit(product), "current": current, "lines": lines, "items": info,
        "hint": hint if data is None else "", "error": error, "version": data.get("version", "") if data is not None else number,
    })


@erp_page
@require_POST
def recipe_disable(request, pk):
    product = get_object_or_404(finished_products(), pk=pk)
    try:
        save_recipe(product=product, lines=[], enabled=False, author=request.user,
                    expected_version=int(request.POST.get("version", "")))
    except (ValueError, ValidationError):
        messages.error(request, "Не удалось отключить рецепт. Проверьте его текущую версию.")
    else:
        messages.success(request, "Рецепт отключён. Для новых выпусков материалы по нему списываться не будут.")
    return redirect("recipe_detail", pk)
