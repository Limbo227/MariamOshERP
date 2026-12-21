from apps.ui.access import has_right, user_can_use_erp


class _Pages:
    """{% if can.cash_in %}: the page is on in this company and open to this person."""

    def __init__(self, user):
        self.user = user

    def __getitem__(self, url_name):
        from apps.ui.sections import page_allowed

        return page_allowed(url_name, self.user)


class _Rights:
    """{% if right.purchase_prices %}: the person has this right (apps/ui/roles.py)."""

    def __init__(self, user):
        self.user = user

    def __getitem__(self, code):
        return has_right(self.user, code)


def workspace(request):
    user = getattr(request, "user", None)
    return {
        "can_use_erp": user_can_use_erp(user) if user is not None else False,
        "can": _Pages(user),
        "right": _Rights(user),
    }
