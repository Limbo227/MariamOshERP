"""A report as a file Excel opens: CSV in UTF-8 with a BOM, «;» between cells, numbers with a decimal comma."""

import csv
from datetime import date
from decimal import Decimal

from django.http import HttpResponse


def cell(value):
    """Numbers with a decimal comma and no trailing zeros, so Russian Excel reads them as numbers."""
    if value is None or value == "":
        return ""
    if isinstance(value, bool):
        return "да" if value else ""
    if isinstance(value, (Decimal, int, float)):
        text = f"{Decimal(value):f}"
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return text.replace(".", ",")
    if isinstance(value, date):
        return value.strftime("%d.%m.%Y")
    return str(value)


def wants_file(request):
    return request.GET.get("export") == "csv"


def csv_response(filename, rows):
    """rows: lists of cells, the first one the heading."""
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}.csv"'
    response.write("﻿")
    writer = csv.writer(response, delimiter=";")
    for row in rows:
        writer.writerow([cell(value) for value in row])
    return response
