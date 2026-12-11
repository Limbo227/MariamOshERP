from django.contrib.auth.views import LoginView
from django.shortcuts import redirect, render

from apps.ui.companies import switcher
from apps.ui.forms import WorkplaceAuthenticationForm
from apps.ui.http import erp_page
from apps.ui.queries import dashboard_context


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
    return render(request, "ui/dashboard.html", dashboard_context())
