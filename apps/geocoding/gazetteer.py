"""
Offline US gazetteer built from US Census Bureau Gazetteer files (public domain).

It resolves "City, ST" and ZIP codes to coordinates in microseconds and without any
network call. That is what lets the API answer with a single external request (the route)
for the vast majority of inputs, and lets us geocode all ~7,000 fuel stations offline.
"""

from __future__ import annotations

import csv
import gzip
import threading
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings

from .normalize import place_key


@dataclass(frozen=True, slots=True)
class GazetteerEntry:
    name: str
    state: str
    latitude: float
    longitude: float
    area_sq_mi: float = 0.0

    @property
    def label(self) -> str:
        return f"{self.name}, {self.state}"


class Gazetteer:
    def __init__(self, places_path: Path, zip_path: Path | None = None):
        self._by_state: dict[tuple[str, str], GazetteerEntry] = {}
        self._by_key: dict[str, list[GazetteerEntry]] = {}
        self._zips: dict[str, tuple[float, float]] = {}
        self._load_places(places_path)
        if zip_path and Path(zip_path).exists():
            self._load_zips(zip_path)

    def _load_places(self, path: Path) -> None:
        with gzip.open(path, "rt", encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                entry = GazetteerEntry(
                    name=row["name"],
                    state=row["state"],
                    latitude=float(row["lat"]),
                    longitude=float(row["lon"]),
                    area_sq_mi=float(row["area"]),
                )
                key = row["key"]
                # Rows are pre-sorted by priority; keep the first (best) per (state, key).
                if (entry.state, key) not in self._by_state:
                    self._by_state[(entry.state, key)] = entry
                    if row["alias"] == "0":
                        self._by_key.setdefault(key, []).append(entry)

    def _load_zips(self, path: Path) -> None:
        with gzip.open(path, "rt", encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                self._zips[row["zip"]] = (float(row["lat"]), float(row["lon"]))

    def __len__(self) -> int:
        return len(self._by_state)

    def lookup(self, city: str, state: str) -> GazetteerEntry | None:
        return self._by_state.get((state.upper(), place_key(city)))

    def lookup_any_state(self, city: str) -> list[GazetteerEntry]:
        return list(self._by_key.get(place_key(city), ()))

    def lookup_zip(self, zip_code: str) -> tuple[float, float] | None:
        return self._zips.get(zip_code[:5])


_instance: Gazetteer | None = None
_lock = threading.Lock()


def get_gazetteer() -> Gazetteer:
    """Process-wide singleton, loaded lazily on first use (~100 ms)."""
    global _instance
    if _instance is None:
        with _lock:
            if _instance is None:
                _instance = Gazetteer(settings.GAZETTEER_PLACES_FILE, settings.GAZETTEER_ZIP_FILE)
    return _instance
