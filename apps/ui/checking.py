"""«Войти как»: a superuser sees the workplace through a cashier's or an operator's eyes.

For checking on this computer only. It works only while the program runs with DJANGO_DEBUG=true
(local work, scripts\\run-local.ps1); on the server DJANGO_DEBUG is false and these pages answer 404.
No password is asked or changed: the session passes to the other person, and «Вернуться» gives it
back to the superuser who started.

Each role has its own trial person «test-<role code>», made on first use without a password, so
nobody can sign in as them the usual way. Real people with a role are offered too.
"""

from django.conf import settings
from django.contrib.auth import get_user_model, login
from django.contrib.auth.models import Group
from django.http import Http404
from django.shortcuts import redirect
from django.views.decorators.http import require_POST

from apps.ui.access import ensure_role_groups, user_roles
from apps.ui.http import erp_page
from apps.ui.roles import ROLES

SESSION_KEY = "erp_checking_from"
TRIAL_PREFIX = "test-"
BACKEND = "django.contrib.auth.backends.ModelBackend"


def _origin(request):
    """The superuser who checks: the one signed in, or the one who passed the session on."""
    if not settings.DEBUG or not request.user.is_authenticated:
        return None
    if request.user.is_superuser:
        return request.user
    pk = request.session.get(SESSION_KEY)
    if pk is None:
        return None
    return get_user_model().objects.filter(pk=pk, is_active=True, is_superuser=True).first()


def _label(user):
    roles = ", ".join(role.name for role in user_roles(user))
    name = user.get_full_name() or user.get_username()
    return f"{name} — {roles}" if roles else name


def checking_menu(request):
    """For the top bar: whom one may enter as, and whether this is someone else's session now."""
    origin = _origin(request)
    if origin is None:
        return None
    me = request.user
    trial = {f"{TRIAL_PREFIX}{code}" for code in ROLES}
    people = (
        get_user_model()
        .objects.filter(is_active=True, is_superuser=False, groups__name__in=ROLES)
        .exclude(username__in=trial)
        .distinct()
        .order_by("username")
    )
    return {
        "roles": [
            {"code": code, "name": role.name, "current": me.get_username() == f"{TRIAL_PREFIX}{code}"}
            for code, role in ROLES.items()
        ],
        "people": [{"pk": person.pk, "label": _label(person), "current": person.pk == me.pk} for person in people],
        "checking": None if me.pk == origin.pk else _label(me),
        "origin": origin.get_full_name() or origin.get_username(),
    }


def _trial_person(code):
    """The trial person of a role: that role only, no password."""
    if code not in ROLES:
        raise Http404
    ensure_role_groups()
    person, _created = get_user_model().objects.get_or_create(
        username=f"{TRIAL_PREFIX}{code}", defaults={"first_name": ROLES[code].name, "last_name": "(проверка)"}
    )
    if person.has_usable_password():
        person.set_unusable_password()
    person.is_active, person.is_staff, person.is_superuser = True, False, False
    person.save()
    person.groups.set([Group.objects.get(name=code)])
    return person


@erp_page
@require_POST
def check_as(request):
    origin = _origin(request)
    if origin is None:
        raise Http404
    if request.POST.get("role"):
        person = _trial_person(request.POST["role"])
    else:
        pk = request.POST.get("person", "")
        person = (
            get_user_model().objects.filter(pk=pk, is_active=True, is_superuser=False).first() if pk.isdigit() else None
        )
        if person is None:
            raise Http404
    login(request, person, backend=BACKEND)
    request.session[SESSION_KEY] = origin.pk
    return redirect("workspace")


@erp_page
@require_POST
def check_back(request):
    origin = _origin(request)
    if origin is None:
        raise Http404
    if origin.pk != request.user.pk:
        login(request, origin, backend=BACKEND)
    return redirect("workspace")
