from django.contrib.auth.views import LoginView
from django.shortcuts import redirect, render

from apps.ui.access import has_right, own_accounts, user_roles
from apps.ui.companies import switcher
from apps.ui.forms import WorkplaceAuthenticationForm
from apps.ui.http import erp_page
from apps.ui.queries import dashboard_context
from apps.ui.roles import OVERVIEW


class WorkplaceLoginView(LoginView):
    template_name = "registration/login.html"
    authentication_form = WorkplaceAuthenticationForm
    redirect_authenticated_user = True


@erp_page
def workspace(request):
    """The working window: sidebar, a bar of tabs, and one frame of the site per tab."""
    if request.embedded:
        return redirect("dashboard")
    return render(request, "ui/workspace.html", {"tab_limit": 10, "company_switcher": switcher(request)})


@erp_page
def dashboard(request):
    """Home: the boss's overview of the whole company; for anyone else, their own work."""
    if has_right(request.user, OVERVIEW):
        return render(request, "ui/dashboard.html", dashboard_context())
    return render(request, "ui/home.html", _own_home(request))


def _own_home(request):
    """A cashier's or an operator's home: their cash desks or bank accounts, and their sections."""
    from apps.finance.models import MoneyAccount
    from apps.finance.queries import money_balance
    from apps.ui.navigation import sidebar

    accounts = []
    for account in own_accounts(request.user, MoneyAccount.objects.filter(active=True).order_by("kind", "name")):
        account.current_balance = money_balance(account)
        accounts.append(account)
    sections = [section for section in sidebar(None, "dashboard", request.user) if section["key"] != "dashboard"]
    return {"roles": [role.name for role in user_roles(request.user)], "accounts": accounts, "sections": sections}
