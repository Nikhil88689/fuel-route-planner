"""
Routing through the free, key-less public OSRM API (OpenStreetMap data).

Exactly **one** HTTP request per uncached trip: ``overview=full`` returns the complete road
geometry in the same response as distance and duration, and ``polyline6`` keeps the payload
~5x smaller than GeoJSON. Results are cached, so repeating a trip costs zero external calls.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import requests
from django.conf import settings
from django.core.cache import cache

from apps.core.exceptions import RouteNotFound, UpstreamServiceError
from apps.core.geo import METERS_PER_MILE, decode_polyline
from apps.core.http import external_get
from apps.geocoding.service import Location


@dataclass(frozen=True)
class Route:
    coordinates: np.ndarray  # (N, 2) of (lat, lon), full resolution
    distance_miles: float
    duration_seconds: float
    provider: str
    from_cache: bool = False


class OSRMRoutingClient:
    provider = "OSRM"
    CACHE_VERSION = 1

    def __init__(self, base_url: str | None = None):
        self.base_url = (base_url or settings.OSRM_BASE_URL).rstrip("/")

    def _cache_key(self, start: Location, finish: Location) -> str:
        return (
            f"route:osrm:v{self.CACHE_VERSION}:{start.latitude:.5f},{start.longitude:.5f}:"
            f"{finish.latitude:.5f},{finish.longitude:.5f}"
        )

    def route(self, start: Location, finish: Location) -> Route:
        key = self._cache_key(start, finish)
        cached = cache.get(key)
        if cached:
            return self._to_route(cached, from_cache=True)

        url = (
            f"{self.base_url}/route/v1/driving/"
            f"{start.longitude:.6f},{start.latitude:.6f};{finish.longitude:.6f},{finish.latitude:.6f}"
        )
        params = {"overview": "full", "geometries": "polyline6", "alternatives": "false", "steps": "false"}
        try:
            response = external_get(url, service="osrm", params=params)
        except requests.RequestException as exc:
            raise UpstreamServiceError("Routing service is unreachable.", details={"service": "osrm"}) from exc

        try:
            payload = response.json()
        except ValueError:
            payload = {}

        code = payload.get("code")
        if code in {"NoRoute", "NoSegment"}:
            raise RouteNotFound(
                "No drivable route found between these locations.",
                details={"start": start.name, "finish": finish.name, "provider_code": code},
            )
        if response.status_code != 200 or code != "Ok" or not payload.get("routes"):
            raise UpstreamServiceError(
                "Routing service returned an unexpected response.",
                details={"service": "osrm", "status": response.status_code, "provider_code": code},
            )

        best = payload["routes"][0]
        data = {"polyline6": best["geometry"], "distance_m": best["distance"], "duration_s": best["duration"]}
        cache.set(key, data, settings.ROUTE_CACHE_TTL_SECONDS)
        return self._to_route(data, from_cache=False)

    def _to_route(self, data: dict, *, from_cache: bool) -> Route:
        return Route(
            coordinates=decode_polyline(data["polyline6"], precision=6),
            distance_miles=data["distance_m"] / METERS_PER_MILE,
            duration_seconds=data["duration_s"],
            provider=self.provider,
            from_cache=from_cache,
        )


def get_routing_client() -> OSRMRoutingClient:
    return OSRMRoutingClient()
