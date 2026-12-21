"""«Избранное»: the pages a person keeps at hand on the left of the workplace, like in 1C.

Any workplace page may be added: a list, a report, a new document, one document. The star in the
page's title and the stars in the panels of the top bar add and remove it.

The list is kept per person (ui.Workplace). Until the person changes it, it is the favorites of
their roles (apps/ui/roles.py). A page the person may not open here is never shown, so the list
follows their rights and the company's sections.
"""

import re
from urllib.parse import parse_qsl, urlencode, urlsplit

from django.db import transaction
from django.http import JsonResponse
from django.urls import NoReverseMatch, Resolver404, resolve, reverse
from django.views.decorators.http import require_POST

from apps.ui.access import user_roles
from apps.ui.http import erp_page
from apps.ui.models import Workplace
from apps.ui.navigation import CREATE_NAMES, menu_label
from apps.ui.roles import ROLES
from apps.ui.sections import page_allowed, page_info

LIMIT = 40
TITLE_LENGTH = 100
URL_LENGTH = 500
# Pages that are never a favorite: the workplace, its pinned home tab, and what the buttons call.
NOT_FAVORITE = {"workspace", "dashboard", "favorite_toggle", "favorite_order", "check_as", "check_back"}
# Query keys that only say where to come back to.
DROPPED_KEYS = {"next"}


def _url_name(path):
    try:
        return resolve(path).url_name
    except Resolver404:
        return None


def clean_url(url):
    """A workplace page's address as kept in the list, or None if it cannot be a favorite."""
    if not isinstance(url, str) or not url.startswith("/") or url.startswith("//"):
        return None
    parts = urlsplit(url)
    if parts.scheme or parts.netloc:
        return None
    name = _url_name(parts.path)
    if not name or name not in page_info() or name in NOT_FAVORITE:
        return None
    query = urlencode([(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if key not in DROPPED_KEYS])
    cleaned = parts.path + (f"?{query}" if query else "")
    return cleaned if len(cleaned) <= URL_LENGTH else None


def _title(url, title, user):
    """The menu's name for a menu page; otherwise the page's own title."""
    path, _, query = url.partition("?")
    name = _url_name(path)
    if name and not query:
        try:
            if reverse(name) == path:
                label = menu_label(name, user)
                if label:
                    return label
        except NoReverseMatch:
            pass
    title = re.sub(r"\s+", " ", str(title or "")).strip()
    return title[:TITLE_LENGTH] or "Без названия"


def role_favorites(user):
    """The favorites of the person's roles, in the order the roles list them."""
    roles = user_roles(user) or ([ROLES["boss"]] if user.is_superuser else [])
    items, seen = [], set()
    for role in roles:
        for name in role.favorites:
            if name in seen or not page_allowed(name, user):
                continue
            seen.add(name)
            try:
                url = reverse(name)
            except NoReverseMatch:
                continue
            items.append({"url": url, "title": menu_label(name, user) or name})
    return items


def _stored(user):
    return Workplace.objects.filter(user=user).values_list("favorites", flat=True).first()


def _visible(user, items):
    """Only pages this person may open here; a menu page under the name the menu gives it now."""
    shown = []
    for item in items:
        url = clean_url(item.get("url")) if isinstance(item, dict) else None
        if url is None:
            continue
        name = _url_name(url.partition("?")[0])
        if page_allowed(name, user):
            shown.append({"url": url, "title": _title(url, item.get("title"), user), "create": name in CREATE_NAMES})
    return shown


def favorites(user):
    """What the person sees in «Избранное»."""
    stored = _stored(user)
    return _visible(user, role_favorites(user) if stored is None else stored)


def favorite_urls(user):
    return {item["url"] for item in favorites(user)}


def _save(user, items):
    kept = [{"url": item["url"], "title": item["title"]} for item in items]
    Workplace.objects.update_or_create(user=user, defaults={"favorites": kept})


def toggle(user, url, title):
    """Add the page, or remove it if it is there. Returns (is it a favorite now, the list shown)."""
    url = clean_url(url)
    if url is None or not page_allowed(_url_name(url.partition("?")[0]), user):
        raise ValueError("Эту страницу нельзя добавить в избранное.")
    with transaction.atomic():
        Workplace.objects.select_for_update().filter(user=user).first()
        items = favorites(user)
        if any(item["url"] == url for item in items):
            items = [item for item in items if item["url"] != url]
            on = False
        else:
            if len(items) >= LIMIT:
                raise ValueError(f"В избранном уже {LIMIT} страниц. Уберите ненужные, затем добавьте эту.")
            items.append({"url": url, "title": _title(url, title, user), "create": _url_name(url.partition("?")[0]) in CREATE_NAMES})
            on = True
        _save(user, items)
    return on, items


def reorder(user, urls):
    """Keep the list in the order given. Pages not named keep their place after the named ones."""
    with transaction.atomic():
        Workplace.objects.select_for_update().filter(user=user).first()
        items = favorites(user)
        by_url = {item["url"]: item for item in items}
        order = []
        for url in urls:
            url = clean_url(url)
            if url in by_url and by_url[url] not in order:
                order.append(by_url[url])
        order += [item for item in items if item not in order]
        _save(user, order)
    return order


# ---- pages: called by the star buttons (static/js/favorites.js, static/js/workspace.js) ----


@erp_page
@require_POST
def favorite_toggle(request):
    try:
        on, items = toggle(request.user, request.POST.get("url"), request.POST.get("title"))
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({"on": on, "items": items})


@erp_page
@require_POST
def favorite_order(request):
    return JsonResponse({"items": reorder(request.user, request.POST.getlist("url"))})


def star(request):
    """For the page's title: may this page be a favorite, and is it one? None: no star here."""
    match = getattr(request, "resolver_match", None)
    if match is None or match.url_name in NOT_FAVORITE or not request.user.is_authenticated:
        return None
    if not page_allowed(match.url_name, request.user):
        return None
    url = clean_url(request.get_full_path())
    if url is None:
        return None
    return {"url": url, "on": url in favorite_urls(request.user)}
