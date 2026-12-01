"""
In-memory spatial index of fuel stations.

All ~7,000 geocoded stations are loaded once per process into numpy arrays. Matching
stations to a route is then a single KD-tree query (a few milliseconds) instead of thousands
of SQL distance computations or calls to an external "places" API.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

import numpy as np
from scipy.spatial import cKDTree

from apps.core.geo import chord_to_miles, miles_to_chord, to_unit_vectors

from .models import FuelStation


@dataclass(frozen=True, slots=True)
class StationRecord:
    pk: int
    opis_id: int
    name: str
    address: str
    city: str
    state: str
    price: float
    latitude: float
    longitude: float


@dataclass(frozen=True, slots=True)
class RouteStation:
    """A station matched to a route: where along the route it is, and how far off the road."""

    station: StationRecord
    route_mile: float
    offset_miles: float

    @property
    def price(self) -> float:
        return self.station.price


class StationIndex:
    def __init__(self, records: list[StationRecord]):
        self.records = records
        if records:
            self.lat = np.fromiter((r.latitude for r in records), dtype=float, count=len(records))
            self.lon = np.fromiter((r.longitude for r in records), dtype=float, count=len(records))
            self.xyz = to_unit_vectors(self.lat, self.lon)
        else:
            self.lat = self.lon = np.zeros(0)
            self.xyz = np.zeros((0, 3))

    def __len__(self) -> int:
        return len(self.records)

    @classmethod
    def from_database(cls) -> StationIndex:
        rows = (
            FuelStation.objects.filter(latitude__isnull=False, longitude__isnull=False)
            .order_by("pk")
            .values_list("pk", "opis_id", "name", "address", "city", "state", "retail_price", "latitude", "longitude")
        )
        return cls(
            [StationRecord(pk, oid, n, a, c, s, float(p), lat, lon) for pk, oid, n, a, c, s, p, lat, lon in rows]
        )

    def match_route(
        self, route_coords: np.ndarray, cumulative_miles: np.ndarray, corridor_miles: float
    ) -> list[RouteStation]:
        """
        Find stations within ``corridor_miles`` of the route.

        ``route_coords`` must be densified (vertices every ~0.5 mi) so that the distance to the
        nearest vertex approximates the distance to the road itself.
        """
        if not len(self.records) or len(route_coords) == 0:
            return []

        # Cheap bounding-box pre-filter (1 degree latitude ~ 69 mi) before the KD-tree query.
        pad = corridor_miles / 69.0 + 0.1
        margin = np.array((pad, pad * 2))
        lat_min, lon_min = route_coords.min(axis=0) - margin
        lat_max, lon_max = route_coords.max(axis=0) + margin
        candidates = np.flatnonzero(
            (self.lat >= lat_min) & (self.lat <= lat_max) & (self.lon >= lon_min) & (self.lon <= lon_max)
        )
        if candidates.size == 0:
            return []

        route_tree = cKDTree(to_unit_vectors(route_coords[:, 0], route_coords[:, 1]))
        chord, vertex = route_tree.query(self.xyz[candidates], distance_upper_bound=miles_to_chord(corridor_miles))
        hit = np.isfinite(chord)
        offsets = chord_to_miles(chord[hit])
        route_miles = cumulative_miles[vertex[hit]]

        return [
            RouteStation(self.records[i], float(mile), float(off))
            for i, mile, off in zip(candidates[hit], route_miles, offsets, strict=False)
        ]


_index: StationIndex | None = None
_lock = threading.Lock()


def get_station_index() -> StationIndex:
    global _index
    if _index is None:
        with _lock:
            if _index is None:
                _index = StationIndex.from_database()
    return _index


def reset_station_index() -> None:
    """Drop the cached index (called after re-importing stations)."""
    global _index
    with _lock:
        _index = None
