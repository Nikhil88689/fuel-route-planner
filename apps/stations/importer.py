"""
Import the OPIS fuel price CSV into the database.

* Keeps US stations only (the file also contains Canadian provinces).
* Collapses duplicate rows for the same OPIS ID (same address, several price rows) into
  a single station priced at the lowest listed retail price.
* Geocodes every station offline: city/state -> Census gazetteer, with a small curated
  override file for unincorporated places the Census does not list (e.g. Breezewood, PA).
"""

from __future__ import annotations

import csv
import logging
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.db import transaction

from apps.geocoding.gazetteer import get_gazetteer
from apps.geocoding.normalize import US_STATES, place_key

from .models import FuelStation

logger = logging.getLogger(__name__)


@dataclass
class ImportReport:
    rows_read: int = 0
    rows_skipped_non_us: int = 0
    rows_invalid: int = 0
    stations: int = 0
    geocoded_gazetteer: int = 0
    geocoded_override: int = 0
    unresolved: int = 0
    unresolved_cities: set[tuple[str, str]] = field(default_factory=set)


def load_overrides(path: Path | None) -> dict[tuple[str, str], tuple[float, float]]:
    if not path or not Path(path).exists():
        return {}
    with open(path, encoding="utf-8", newline="") as fh:
        return {
            (row["state"].strip().upper(), place_key(row["city"])): (float(row["lat"]), float(row["lon"]))
            for row in csv.DictReader(fh)
            if row.get("lat") and row.get("lon")
        }


def read_station_rows(csv_path: Path, report: ImportReport) -> dict[int, dict]:
    """Parse and de-duplicate the CSV. Returns ``{opis_id: row}``."""
    stations: dict[int, dict] = {}
    with open(csv_path, encoding="utf-8-sig", newline="") as fh:
        for raw in csv.DictReader(fh):
            report.rows_read += 1
            state = (raw.get("State") or "").strip().upper()
            if state not in US_STATES:
                report.rows_skipped_non_us += 1
                continue
            try:
                opis_id = int(raw["OPIS Truckstop ID"])
                price = Decimal(raw["Retail Price"].strip())
                rack_id = int(raw["Rack ID"]) if raw.get("Rack ID", "").strip() else None
            except (KeyError, ValueError, InvalidOperation):
                report.rows_invalid += 1
                continue
            if price <= 0:
                report.rows_invalid += 1
                continue

            row = {
                "opis_id": opis_id,
                "name": " ".join(raw["Truckstop Name"].split()),
                "address": " ".join(raw["Address"].split()),
                "city": " ".join(raw["City"].split()),
                "state": state,
                "rack_id": rack_id,
                "retail_price": price,
                "price_listings": 1,
            }
            existing = stations.get(opis_id)
            if existing is None:
                stations[opis_id] = row
            else:
                existing["price_listings"] += 1
                if price < existing["retail_price"]:
                    existing.update(retail_price=price, name=row["name"], rack_id=rack_id)
    return stations


def geocode_city(city: str, state: str, overrides) -> tuple[float | None, float | None, str]:
    key = (state, place_key(city))
    if key in overrides:
        lat, lon = overrides[key]
        return lat, lon, FuelStation.GeocodeSource.OVERRIDE
    entry = get_gazetteer().lookup(city, state)
    if entry:
        return entry.latitude, entry.longitude, FuelStation.GeocodeSource.GAZETTEER
    return None, None, FuelStation.GeocodeSource.UNRESOLVED


@transaction.atomic
def import_stations(csv_path: Path, overrides_path: Path | None = None) -> ImportReport:
    report = ImportReport()
    overrides = load_overrides(overrides_path)
    rows = read_station_rows(csv_path, report)

    objects = []
    for row in rows.values():
        lat, lon, source = geocode_city(row["city"], row["state"], overrides)
        if source == FuelStation.GeocodeSource.GAZETTEER:
            report.geocoded_gazetteer += 1
        elif source == FuelStation.GeocodeSource.OVERRIDE:
            report.geocoded_override += 1
        else:
            report.unresolved += 1
            report.unresolved_cities.add((row["city"], row["state"]))
        objects.append(FuelStation(**row, latitude=lat, longitude=lon, geocode_source=source))

    FuelStation.objects.all().delete()
    FuelStation.objects.bulk_create(objects, batch_size=1000)
    report.stations = len(objects)
    logger.info("Imported %s fuel stations (%s unresolved)", report.stations, report.unresolved)
    return report
