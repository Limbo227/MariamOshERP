"""Forms of the cash desk: articles by group, money with our own companies, loans, other income."""

from django import forms
from django.db.models import Exists, OuterRef, Q
from django.forms.models import ModelChoiceIterator
from django.utils.http import url_has_allowed_host_and_scheme

from apps.core.models import Party
from apps.finance.models import (
    ExpenseCategory,
    ExpenseGroup,
    MoneyAccount,
    OpeningPartyLine,
    OpenItem,
)
from apps.finance.services import group_balance, loan_balance
from apps.ui.fields import INPUT, StyledForm, date_field, money_field
from apps.ui.formatting import format_money


class _ByGroup(ModelChoiceIterator):
    """Articles under their group, like the article tree in 1C."""

    def __iter__(self):
        if self.field.empty_label is not None:
            yield ("", self.field.empty_label)
        groups = {}
        for article in self.queryset:
            name = article.group.name if article.group_id else "Без группы"
            groups.setdefault(name, []).append(self.choice(article))
        yield from groups.items()


class ArticleField(forms.ModelChoiceField):
    iterator = _ByGroup


def articles(*, income=False, section=None):
    """Active articles of money spent, or with ``income`` of money received, in the order of their groups."""
    rows = ExpenseCategory.objects.filter(active=True).select_related("group").order_by("group__position", "name")
    if income:
        rows = rows.filter(group__section=ExpenseGroup.Section.INCOME)
    else:
        rows = rows.exclude(group__section=ExpenseGroup.Section.INCOME)
    if section:
        rows = rows.filter(group__section=section)
    return rows


def article_field(label="Статья", **kwargs):
    field = ArticleField(label=label, queryset=articles(**kwargs))
    field.widget.attrs["class"] = INPUT
    return field


def next_url(request, fallback):
    """Where to go after saving: back to the journal the form was opened from, when it says so."""
    url = request.GET.get("next") or ""
    if url and url_has_allowed_host_and_scheme(url, allowed_hosts={request.get_host()}):
        return url
    return fallback


def _accounts():
    return MoneyAccount.objects.filter(active=True).order_by("kind", "name")


def _account_label(account):
    return f"{account.name} — {account.get_kind_display()} {account.currency}"


def group_parties():
    return Party.objects.filter(is_group=True, active=True).order_by("name")


def loan_parties():
    """Employees and anyone who has ever had a loan."""
    with_loans = OpenItem.objects.filter(party=OuterRef("pk"), lane=OpenItem.Lane.LOAN)
    return Party.objects.filter(Q(Exists(with_loans)) | Q(is_employee=True), active=True).order_by("name")


def _group_label(party):
    balance = group_balance(party)
    if balance > 0:
        return f"{party.name} — должен нам {format_money(balance)}"
    if balance < 0:
        return f"{party.name} — мы должны {format_money(-balance)}"
    return party.name


def _loan_label(party):
    balance = loan_balance(party)
    return f"{party.name} — должен {format_money(balance)}" if balance > 0 else party.name


class _MoneyForm(StyledForm):
    account = forms.ModelChoiceField(label="Касса или счёт", queryset=MoneyAccount.objects.none())
    amount = money_field("Сумма")
    effective_date = date_field("Дата")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["account"].queryset = _accounts()
        self.fields["account"].label_from_instance = _account_label


class GroupOutForm(_MoneyForm):
    """Cash handed to one of our own companies: not an expense, the company owes it back or settles it."""

    party = forms.ModelChoiceField(label="Предприятие группы", queryset=Party.objects.none())
    counterparty = forms.CharField(label="Кто отвёз", required=False, max_length=200)
    note = forms.CharField(label="Комментарий", required=False, widget=forms.Textarea)
    field_order = ["party", "account", "amount", "effective_date", "counterparty", "note"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["party"].queryset = group_parties()
        self.fields["party"].label_from_instance = _group_label
        self.fields["party"].help_text = "Нет в списке — отметьте «Предприятие группы» в карточке контрагента."
        self.fields["account"].label = "Из кассы или со счёта"


class GroupInForm(GroupOutForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["account"].label = "В кассу или на счёт"
        self.fields["counterparty"].label = "Кто привёз"


class LoanGiveForm(_MoneyForm):
    """A loan to a person at 0 %. It is not «под отчёт»: it comes back in cash or from salary."""

    party = forms.ModelChoiceField(label="Кому", queryset=Party.objects.none())
    note = forms.CharField(label="Комментарий", required=False, widget=forms.Textarea)
    field_order = ["party", "account", "amount", "effective_date", "note"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["party"].queryset = loan_parties()
        self.fields["party"].label_from_instance = _loan_label
        self.fields["party"].help_text = "Сотрудники и те, кто уже брал займ. Нового человека добавьте в Справочники → Контрагенты."
        self.fields["account"].label = "Из кассы или со счёта"


class LoanReturnForm(LoanGiveForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["party"].label = "Кто вернул"
        self.fields["account"].label = "В кассу или на счёт"


class WithholdForm(_MoneyForm):
    """Part of the salary kept to close a loan. No cash moves: the loan closes, the salary expense grows."""

    party = forms.ModelChoiceField(label="У кого удержали", queryset=Party.objects.none())
    article = article_field("Статья расхода")
    note = forms.CharField(label="Комментарий", required=False, widget=forms.Textarea)
    field_order = ["party", "amount", "account", "article", "effective_date", "note"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["party"].queryset = loan_parties()
        self.fields["party"].label_from_instance = _loan_label
        self.fields["account"].label = "Касса, из которой выдают зарплату"
        self.fields["account"].help_text = "Деньги не двигаются. Касса нужна, чтобы удержание попало в её отчёт."
        self.fields["article"].queryset = articles()
        salary = ExpenseCategory.objects.filter(code="SALARY", active=True).first()
        if salary is not None and not self.initial.get("article"):
            self.initial["article"] = salary.pk


class IncomeForm(_MoneyForm):
    """Money that came in and is not from a customer, a company of the group or a loan."""

    article = article_field("Статья поступления", income=True)
    counterparty = forms.CharField(label="От кого", required=False, max_length=200)
    note = forms.CharField(label="Комментарий", required=False, widget=forms.Textarea)
    field_order = ["article", "account", "amount", "effective_date", "counterparty", "note"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["article"].queryset = articles(income=True)
        self.fields["account"].label = "В кассу или на счёт"
        self.fields["counterparty"].widget.attrs["placeholder"] = "Например: Альфа Телеком, арендатор склада"


class OpeningDebtForm(StyledForm):
    """A balance with a company of the group or a person's loan on the day the program starts."""

    LANES = [
        (OpeningPartyLine.Lane.GROUP, "Предприятие группы"),
        (OpeningPartyLine.Lane.LOAN, "Займ"),
    ]
    SIDES = [
        (OpeningPartyLine.Side.THEY_OWE, "Нам должны"),
        (OpeningPartyLine.Side.WE_OWE, "Мы должны"),
    ]
    lane = forms.ChoiceField(label="Что это", choices=LANES)
    party = forms.ModelChoiceField(label="Предприятие или человек", queryset=Party.objects.none())
    side = forms.ChoiceField(label="Кто кому должен", choices=SIDES)
    amount = money_field("Сумма")
    effective_date = date_field("На дату")
    note = forms.CharField(label="Комментарий", required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["party"].queryset = Party.objects.filter(active=True).order_by("-is_group", "name")
        self.fields["party"].label_from_instance = lambda party: (
            f"{party.name} — предприятие группы" if party.is_group else party.name
        )

    def clean(self):
        cleaned = super().clean()
        party, lane = cleaned.get("party"), cleaned.get("lane")
        if party is not None and lane == OpeningPartyLine.Lane.GROUP and not party.is_group:
            self.add_error("party", "Это не предприятие группы. Отметка ставится в карточке контрагента.")
        return cleaned
