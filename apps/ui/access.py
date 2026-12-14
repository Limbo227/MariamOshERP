"""A person's rights, read from the roles they have (apps/ui/roles.py).

Two locks, both on the server:
- the page: every page names its right, and apps/ui/sections.page() refuses it to a person
  without that right (403), even by a direct link;
- the money: the right CASH works with cash desks, BANK with bank accounts. Money is paid out only
  from an account of your kind. Money coming in may go to any account: a QR payment taken at the
  cash desk lands in the bank. A transfer is yours if either end is.
"""

from django.contrib.auth.models import Group

from apps.ui.roles import BANK, CASH, EVERYONE, RIGHTS, ROLES, needed

BOSS_GROUP = "boss"


def ensure_boss_group():
    group, _created = Group.objects.get_or_create(name=BOSS_GROUP)
    return group


def ensure_role_groups(using="default"):
    """One Django group per role. Runs after every migrate (apps/ui/apps.py)."""
    for code in ROLES:
        Group.objects.using(using).get_or_create(name=code)


def _active(user):
    return user is not None and getattr(user, "is_authenticated", False) and user.is_active


def _role_codes(user):
    """Codes of the person's roles, read once per request."""
    codes = getattr(user, "_erp_role_codes", None)
    if codes is None:
        codes = frozenset(user.groups.filter(name__in=ROLES).values_list("name", flat=True))
        user._erp_role_codes = codes
    return codes


def user_roles(user):
    """The roles of an active signed-in person, in the order of ROLES."""
    if not _active(user):
        return []
    codes = _role_codes(user)
    return [role for code, role in ROLES.items() if code in codes]


def user_rights(user):
    if not _active(user):
        return frozenset()
    if user.is_superuser:
        return frozenset(RIGHTS)
    return frozenset().union(*(role.rights for role in user_roles(user)))


def has_right(user, right):
    return right in user_rights(user)


def user_can_use_erp(user):
    """Active superusers and anyone with a role may open the workplace."""
    return _active(user) and (user.is_superuser or bool(user_roles(user)))


def allows(user, right):
    """May this person open a page that needs `right`: one right, MONEY (either) or EVERYONE?"""
    if not user_can_use_erp(user):
        return False
    wanted = needed(right)
    return wanted == EVERYONE or bool(wanted & user_rights(user))


def can_switch_company(user):
    """The company switcher. Each company has its own users, so only the boss moves between them."""
    return _active(user) and (user.is_superuser or BOSS_GROUP in _role_codes(user))


# ---- money ----


def money_kinds(user):
    """Which accounts the person works with: cash desks, bank accounts, both or none."""
    from apps.finance.models import MoneyAccount

    rights = user_rights(user)
    pairs = ((CASH, MoneyAccount.Kind.CASH), (BANK, MoneyAccount.Kind.BANK))
    return {kind for right, kind in pairs if right in rights}


def own_accounts(user, accounts):
    """Keep the cash desks or bank accounts of the person's kind. A list or a queryset."""
    kinds = money_kinds(user)
    if hasattr(accounts, "filter"):
        return accounts.filter(kind__in=kinds)
    return [account for account in accounts if account.kind in kinds]


def default_account(user):
    """The account a new money form starts with: the first cash desk, for the bank the first bank account."""
    from apps.finance.models import MoneyAccount

    kinds = money_kinds(user)
    for kind in (MoneyAccount.Kind.CASH, MoneyAccount.Kind.BANK):
        if kind in kinds:
            account = MoneyAccount.objects.filter(active=True, kind=kind).order_by("pk").first()
            if account is not None:
                return account
    return None


def fit_accounts(form, user, effect):
    """Money paid out: the form offers only the person's own accounts and refuses any other.

    Money coming in and transfers keep every account; a transfer is checked with may_move().
    """
    from apps.finance.models import MONEY_OUT_EFFECTS

    if effect in MONEY_OUT_EFFECTS and "account" in form.fields:
        form.fields["account"].queryset = own_accounts(user, form.fields["account"].queryset)
    return form


def may_move(user, effect, account, counter_account=None):
    """May the person record or change money of this kind between these accounts?"""
    from apps.finance.models import MONEY_OUT_EFFECTS, CashOperation

    kinds = money_kinds(user)
    if not kinds:
        return False
    if effect in MONEY_OUT_EFFECTS:
        return account.kind in kinds
    if effect in (CashOperation.Effect.TRANSFER, CashOperation.Effect.CONVERT):
        return account.kind in kinds or (counter_account is not None and counter_account.kind in kinds)
    return True


def may_handle_money(user, money):
    """May the person open, change, cancel or delete this money document?"""
    return may_move(user, money.operation.effect, money.account, money.counter_account)
