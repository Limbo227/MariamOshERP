"""Put the company's own railway station (config/companies.json, "station") into the directory.

scripts\add-company.ps1 runs it for a new company. Nothing happens when the company has no
station of its own, has the «Сырьё и вагоны» section off, or the station is already there.
"""

from django.conf import settings
from django.core.management.base import BaseCommand

from apps.procurement.models import RailwayStation
from apps.procurement.services import save_station


class Command(BaseCommand):
    help = "Добавляет станцию предприятия из config/companies.json в справочник станций, если её нет."

    def handle(self, *args, **options):
        name = settings.ERP_DEFAULT_STATION
        if not name or "raw" not in settings.ERP_SECTIONS:
            self.stdout.write("У предприятия нет своей станции.")
            return
        if RailwayStation.objects.filter(name__iexact=name).exists():
            self.stdout.write(f"Станция «{name}» уже есть.")
            return
        save_station(name=name)
        self.stdout.write(self.style.SUCCESS(f"Станция «{name}» добавлена."))
