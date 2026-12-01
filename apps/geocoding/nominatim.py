"""
Minimal client for the free OpenStreetMap Nominatim geocoder.

Only used as a fallback for inputs the offline gazetteer cannot resolve (street addresses,
landmarks, ambiguous city names without a state). Results are cached, so repeated queries
never hit the network twice.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

import requests
from django.conf import settings
from django.core.cache import cache

from apps.core.exceptions import UpstreamServiceError
from apps.core.http import external_get

_MISS = "__miss__"


@dataclass(frozen=True)
class NominatimResult:
    latitude: float
    longitude: float
    display_name: str
    country_code: str


def search(
    query: str | None = None, *, city: str | None = None, state: str | None = None, us_only: bool = True
) -> NominatimResult | None:
    """
    ``us_only=False`` searches worldwide so that e.g. "Toronto, ON" resolves to Canada and can be
    rejected with a clear error, instead of silently matching some "Toronto Ct" in the USA.
    """
    params: dict[str, str | int] = {"format": "jsonv2", "limit": 1, "addressdetails": 1}
    if us_only:
        params["countrycodes"] = "us"
    if query:
        params["q"] = query
    else:
        params.update({"city": city or "", "state": state or "", "country": "USA"})

    cache_key = "geocode:nominatim:" + hashlib.sha1(repr(sorted(params.items())).lower().encode()).hexdigest()
    cached = cache.get(cache_key)
    if cached is not None:
        return None if cached == _MISS else NominatimResult(**cached)

    try:
        response = external_get(f"{settings.NOMINATIM_BASE_URL.rstrip('/')}/search", service="nominatim", params=params)
    except requests.RequestException as exc:
        raise UpstreamServiceError("Geocoding service is unreachable.", details={"service": "nominatim"}) from exc
    if response.status_code != 200:
        raise UpstreamServiceError(
            "Geocoding service returned an error.", details={"service": "nominatim", "status": response.status_code}
        )

    results = response.json()
    if not results:
        cache.set(cache_key, _MISS, 60 * 60)
        return None

    top = results[0]
    result = NominatimResult(
        latitude=float(top["lat"]),
        longitude=float(top["lon"]),
        display_name=top.get("display_name", ""),
        country_code=(top.get("address") or {}).get("country_code", ""),
    )
    cache.set(cache_key, result.__dict__, settings.GEOCODE_CACHE_TTL_SECONDS)
    return result
