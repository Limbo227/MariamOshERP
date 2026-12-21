from django.contrib.auth.views import LoginView
from django.shortcuts import redirect, render

from apps.ui.access import has_right, own_accounts, user_roles
from apps.ui.companies import switcher
from apps.ui.forms import WorkplaceAuthenticationForm
from apps.ui.http import erp_page
from apps.ui.queries import dashboard_context
from apps.ui.roles import OVERVIEW

# Open windows of the workplace (static/js/workspace.js): at most WINDOW_LIMIT, of which only the
# WINDOWS_LOADED most recently used keep their page in the browser's memory; an older one loads its
# page again, at the same address and scroll, when opened. A form being filled in is never unloaded.
WINDOW_LIMIT = 15
WINDOWS_LOADED = 8


class WorkplaceLoginView(LoginView):
    template_name = "registration/login.html"
    authentication_form = WorkplaceAuthenticationForm
    redirect_authenticated_user = True


@erp_page
def workspace(request):
    """The working window, like 1C: blocks on top, «Избранное» and the open windows on the left,
    one frame of the site per open window."""
    if request.embedded:
        return redirect("dashboard")
    from apps.ui.checking import checking_menu
    from apps.ui.favorites import favorites
    from apps.ui.navigation import blocks

    kept = favorites(request.user)
    starred = {item["url"] for item in kept}
    menu = blocks(request.user)
    for block in menu:
        for group in block["groups"]:
            for link in group["items"] + group["create"]:
                link["starred"] = link["url"] in starred
    return render(
        request,
        "ui/workspace.html",
        {
            "tab_limit": WINDOW_LIMIT,
            "tab_live": WINDOWS_LOADED,
            "company_switcher": switcher(request),
            "blocks": menu,
            "favorites": kept,
            "checking": checking_menu(request),
        },
    )


@erp_page
def dashboard(request):
    """Home: the boss's overview of the whole company; for anyone else, their own work."""
    if has_right(request.user, OVERVIEW):
        return render(request, "ui/dashboard.html", dashboard_context())
    return render(request, "ui/home.html", _own_home(request))


def _own_home(request):
    """A cashier's or an operator's home: their cash desks or bank accounts with today's money,
    and what they may create. The sections are on the top bar, their pages in «Избранное»."""
    from django.db.models import Q, Sum
    from django.utils import timezone

    from apps.finance.models import MoneyAccount, MoneyMove
    from apps.finance.queries import money_balance
    from apps.ui.navigation import blocks

    today = timezone.localdate()
    accounts = list(own_accounts(request.user, MoneyAccount.objects.filter(active=True).order_by("kind", "name")))
    moves = {
        row["account"]: row
        for row in MoneyMove.objects.filter(account__in=accounts, effective_date=today)
        .values("account")
        .annotate(came=Sum("amount_delta", filter=Q(amount_delta__gt=0)), went=Sum("amount_delta", filter=Q(amount_delta__lt=0)))
    }
    for account in accounts:
        row = moves.get(account.pk, {})
        account.current_balance = money_balance(account)
        account.came_today = row.get("came") or 0
        account.went_today = -(row.get("went") or 0)
    # «Создать», block by block, as on the top bar; a page offered by two blocks only once.
    create, seen = [], set()
    for block in blocks(request.user):
        links = []
        for group in block["groups"]:
            for link in group["create"]:
                if link["url"] not in seen:
                    seen.add(link["url"])
                    links.append(link)
        if links:
            create.append({"label": block["label"], "icon": block["icon"], "links": links})
    return {
        "roles": [role.name for role in user_roles(request.user)],
        "accounts": accounts,
        "create": create,
        "today": today,
    }
