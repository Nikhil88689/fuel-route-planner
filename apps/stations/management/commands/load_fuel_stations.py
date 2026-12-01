from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.stations.importer import import_stations
from apps.stations.index import reset_station_index
from apps.stations.models import FuelStation


class Command(BaseCommand):
    help = "Import (or re-import) fuel stations and prices from the OPIS CSV file. Runs fully offline."

    def add_arguments(self, parser):
        parser.add_argument(
            "--csv", dest="csv_path", type=Path, default=settings.FUEL_PRICES_CSV, help="Path to the fuel price CSV"
        )
        parser.add_argument("--overrides", type=Path, default=settings.STATION_GEOCODE_OVERRIDES_FILE)
        parser.add_argument("--if-empty", action="store_true", help="Skip the import when stations already exist")

    def handle(self, *args, csv_path: Path, overrides: Path, if_empty: bool, **options):
        if if_empty and FuelStation.objects.exists():
            self.stdout.write("Fuel stations already loaded; skipping import (--if-empty).")
            return
        if not csv_path.exists():
            raise CommandError(f"CSV not found: {csv_path}")

        report = import_stations(csv_path, overrides)
        reset_station_index()

        merged = report.rows_read - report.rows_skipped_non_us - report.rows_invalid - report.stations
        self.stdout.write(self.style.SUCCESS(f"Imported {report.stations:,} US fuel stations from {csv_path.name}"))
        self.stdout.write(f"  rows read ............... {report.rows_read:,}")
        self.stdout.write(f"  non-US rows skipped ..... {report.rows_skipped_non_us:,}")
        self.stdout.write(f"  invalid rows skipped .... {report.rows_invalid:,}")
        self.stdout.write(f"  duplicate rows merged ... {merged:,}")
        self.stdout.write(f"  geocoded (Census) ....... {report.geocoded_gazetteer:,}")
        self.stdout.write(f"  geocoded (overrides) .... {report.geocoded_override:,}")
        if report.unresolved:
            self.stdout.write(
                self.style.WARNING(
                    f"  unresolved .............. {report.unresolved:,} stations in "
                    f"{len(report.unresolved_cities)} cities (run `python manage.py geocode_station_cities`)"
                )
            )
        else:
            self.stdout.write(self.style.SUCCESS("  unresolved .............. 0"))
