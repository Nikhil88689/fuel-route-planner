"""
One-off data curation: resolve station cities that are missing from the Census gazetteer
(unincorporated communities, postal names) through Nominatim and append them to
``data/station_city_overrides.csv``.

The overrides file is committed, so normal installs never need to run this. It respects
Nominatim's usage policy (max 1 request/second).
"""

import csv
import time
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from apps.geocoding import nominatim
from apps.geocoding.gazetteer import get_gazetteer
from apps.geocoding.normalize import place_key
from apps.stations.importer import ImportReport, load_overrides, read_station_rows

FIELDS = ["state", "city", "lat", "lon", "source"]


class Command(BaseCommand):
    help = "Geocode station cities that the offline gazetteer cannot resolve and store them as overrides."

    def add_arguments(self, parser):
        parser.add_argument("--csv", dest="csv_path", type=Path, default=settings.FUEL_PRICES_CSV)
        parser.add_argument("--overrides", type=Path, default=settings.STATION_GEOCODE_OVERRIDES_FILE)
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, csv_path: Path, overrides: Path, dry_run: bool, **options):
        known = load_overrides(overrides)
        gazetteer = get_gazetteer()
        rows = read_station_rows(csv_path, ImportReport())

        missing = sorted(
            {
                (r["state"], r["city"])
                for r in rows.values()
                if (r["state"], place_key(r["city"])) not in known and gazetteer.lookup(r["city"], r["state"]) is None
            }
        )
        self.stdout.write(f"{len(missing)} cities need geocoding")
        if dry_run or not missing:
            for state, city in missing:
                self.stdout.write(f"  {city}, {state}")
            return

        new_file = not overrides.exists()
        resolved = 0
        with open(overrides, "a", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=FIELDS)
            if new_file:
                writer.writeheader()
            for state, city in missing:
                result = nominatim.search(city=city, state=state)
                if result is None:
                    result = nominatim.search(f"{city}, {state}, USA")
                if result is not None:
                    writer.writerow(
                        {
                            "state": state,
                            "city": city,
                            "lat": f"{result.latitude:.5f}",
                            "lon": f"{result.longitude:.5f}",
                            "source": "nominatim",
                        }
                    )
                    resolved += 1
                    self.stdout.write(f"  ok    {city}, {state}")
                else:
                    self.stdout.write(self.style.WARNING(f"  miss  {city}, {state}"))
                fh.flush()
                time.sleep(1.1)  # Nominatim usage policy: <= 1 request / second

        self.stdout.write(self.style.SUCCESS(f"Resolved {resolved}/{len(missing)} cities -> {overrides}"))
