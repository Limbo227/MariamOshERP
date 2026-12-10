"""Norms and the plain status of each lab record. Only for display: nothing here blocks posting.

Norms are the ones agreed in the prototype (wheat of the 3rd class; flour в/с and 1 с).
"""

from decimal import Decimal

from apps.quality.models import FlourCheck, ShipmentPassport, WagonAnalysis

D = Decimal

# key, short name, unit, min, max, allowed drift from the passport, decimals
WHEAT = (
    ("moisture", "Влажность", "%", None, D("14.0"), D("0.5"), 1),
    ("weed", "Сорная", "%", None, D("2.0"), D("0.5"), 1),
    ("grain_admixture", "Зерновая", "%", None, D("5.0"), D("0.5"), 1),
    ("nature", "Натура", "г/л", D("730"), None, D("10"), 0),
    ("vitreousness", "Стекловидность", "%", D("40"), None, D("5"), 0),
    ("gluten", "Клейковина", "%", D("23.0"), None, D("1.0"), 1),
    ("idk", "ИДК", "ед.", D("45"), D("100"), D("8"), 0),
)

FLOUR = (
    ("moisture", "Влажность", "%", 1),
    ("ash", "Зольность", "%", 2),
    ("whiteness", "Белизна", "ед. РЗ-БПЛ", 0),
    ("gluten", "Клейковина", "%", 1),
    ("idk", "ИДК", "ед.", 0),
)
FLOUR_NORMS = {
    FlourCheck.Grade.TOP: {
        "moisture": (None, D("15.0")),
        "ash": (None, D("0.55")),
        "whiteness": (D("54"), None),
        "gluten": (D("28"), None),
        "idk": (D("45"), D("100")),
    },
    FlourCheck.Grade.FIRST: {
        "moisture": (None, D("15.0")),
        "ash": (None, D("0.75")),
        "whiteness": (D("36"), None),
        "gluten": (D("30"), None),
        "idk": (D("45"), D("100")),
    },
}

WAITING = {"label": "Ждёт анализа", "kind": "warn", "code": "waiting"}
IN_PROGRESS = {"label": "На анализе", "kind": "accent", "code": "progress"}
BAD = {"label": "Ниже нормы", "kind": "bad", "code": "bad"}
DRIFT = {"label": "Расхождение с паспортом", "kind": "warn", "code": "drift"}
OK = {"label": "В норме", "kind": "ok", "code": "ok"}
STATUSES = (WAITING, IN_PROGRESS, DRIFT, BAD, OK)


def norm_text(low, high, places):
    def show(value):
        return f"{value:.{places}f}".replace(".", ",")

    if low is not None and high is not None:
        return f"{show(low)}–{show(high)}"
    if high is not None:
        return f"≤ {show(high)}"
    if low is not None:
        return f"≥ {show(low)}"
    return ""


def in_norm(value, low, high):
    if value is None:
        return True
    if low is not None and value < low:
        return False
    if high is not None and value > high:
        return False
    return True


def wheat_columns():
    return [
        {"key": key, "name": name, "unit": unit, "norm": norm_text(low, high, places), "places": places}
        for key, name, unit, low, high, _drift, places in WHEAT
    ]


def wheat_cells(analysis, passport):
    """One cell per indicator: our value, the passport value and whether it is outside the norm or drifts."""
    cells = []
    for key, _name, _unit, low, high, drift, places in WHEAT:
        value = getattr(analysis, key) if analysis else None
        given = getattr(passport, key) if passport else None
        mark = ""
        if value is not None:
            if not in_norm(value, low, high):
                mark = "bad"
            elif given is not None and abs(value - given) > drift:
                mark = "warn"
        cells.append({"key": key, "value": value, "passport": given, "mark": mark, "places": places})
    return cells


def wagon_status(analysis, passport):
    if analysis is None:
        return WAITING
    values = [getattr(analysis, key) for key, *_rest in WHEAT]
    if any(value is None for value in values):
        return IN_PROGRESS
    marks = {cell["mark"] for cell in wheat_cells(analysis, passport)}
    if "bad" in marks:
        return BAD
    if "warn" in marks:
        return DRIFT
    return OK


def passport_of(shipment):
    return ShipmentPassport.objects.filter(shipment=shipment).first()


def wagon_states(shipment):
    """Status of every wagon typed in the delivery, by wagon number."""
    passport = passport_of(shipment)
    analyses = {a.wagon_number: a for a in WagonAnalysis.objects.filter(shipment=shipment)}
    return {
        wagon.wagon_number: wagon_status(analyses.get(wagon.wagon_number), passport) for wagon in shipment.wagons.all()
    }


def flour_columns(grade=None):
    norms = FLOUR_NORMS.get(grade) if grade else None
    return [
        {
            "key": key,
            "name": name,
            "unit": unit,
            "places": places,
            "norm": norm_text(*norms[key], places) if norms else "",
        }
        for key, name, unit, places in FLOUR
    ]


def flour_cells(check):
    norms = FLOUR_NORMS[check.grade]
    cells = []
    for key, _name, _unit, places in FLOUR:
        value = getattr(check, key)
        low, high = norms[key]
        cells.append({"key": key, "value": value, "places": places, "mark": "" if in_norm(value, low, high) else "bad"})
    return cells


def flour_status(check):
    values = [getattr(check, key) for key, *_rest in FLOUR]
    if all(value is None for value in values):
        return {"label": "Ждёт пробы", "kind": "warn"}
    if any(cell["mark"] for cell in flour_cells(check)):
        return {"label": "Отклонение", "kind": "bad"}
    return {"label": "В норме", "kind": "ok"}
