"""
Resolve free-form user input to a US location.

Resolution order (cheapest first):

1. ``"lat,lon"`` coordinates                      -> no lookup at all
2. 5-digit ZIP code                               -> offline Census ZCTA centroids
3. ``"City, ST"`` / ``"City, State"`` / ``"City ST"`` -> offline Census gazetteer
4. Anything else (street address, landmark...)   -> Nominatim (cached)

Steps 1-3 cover typical inputs with zero network calls, which keeps the whole request
down to a single external call: the route itself.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from apps.core.exceptions import LocationNotFound, LocationOutsideUSA
from apps.core.geo import is_within_usa

from . import nominatim
from .gazetteer import get_gazetteer
from .normalize import normalize_state

_LATLON = re.compile(r"^\s*(-?\d{1,3}(?:\.\d+)?)\s*[,\s]\s*(-?\d{1,3}(?:\.\d+)?)\s*$")
_ZIP = re.compile(r"^\s*(\d{5})(?:-\d{4})?\s*$")
_STATE_WITH_ZIP = re.compile(r"^(.*?)(?:\s+(\d{5})(?:-\d{4})?)?$")


@dataclass(frozen=True)
class Location:
    query: str
    name: str
    latitude: float
    longitude: float
    source: str  # coordinates | zip_code | gazetteer | nominatim

    def as_dict(self) -> dict:
        data = asdict(self)
        data["latitude"] = round(self.latitude, 6)
        data["longitude"] = round(self.longitude, 6)
        return data


@dataclass(frozen=True)
class ParsedAddress:
    city: str
    state: str
    has_street: bool
    zip_code: str | None


def parse_city_state(query: str) -> ParsedAddress | None:
    """Split ``"[street, ]City, ST[ ZIP]"`` or ``"City ST"`` into components."""
    parts = [p.strip() for p in query.split(",") if p.strip()]
    if parts and parts[-1].lower() in {"usa", "us", "united states", "united states of america"}:
        parts = parts[:-1]

    if len(parts) >= 2:
        state_part, zip_code = _STATE_WITH_ZIP.match(parts[-1]).groups()
        state = normalize_state(state_part)
        if state:
            return ParsedAddress(city=parts[-2], state=state, has_street=len(parts) > 2, zip_code=zip_code)
        return None

    if len(parts) == 1:
        tokens = parts[0].split()
        # "Dallas TX", "Salt Lake City Utah", "Albany New York"
        for width in (1, 2, 3):
            if len(tokens) > width:
                state = normalize_state(" ".join(tokens[-width:]))
                if state:
                    return ParsedAddress(city=" ".join(tokens[:-width]), state=state, has_street=False, zip_code=None)
    return None


def _validated(location: Location) -> Location:
    if not is_within_usa(location.latitude, location.longitude):
        raise LocationOutsideUSA(
            f"'{location.query}' resolves to a point outside the USA.",
            details={"query": location.query, "latitude": location.latitude, "longitude": location.longitude},
        )
    return location


def _from_nominatim(query: str) -> Location | None:
    result = nominatim.search(query, us_only=False)
    if result is None:
        return None
    if result.country_code != "us":
        raise LocationOutsideUSA(
            f"'{query}' resolves to '{result.display_name}', which is outside the USA. "
            "Both locations must be in the USA; if you meant a US place, add its state (e.g. 'Paris, TX').",
            details={"query": query, "resolved_to": result.display_name},
        )
    return Location(query, result.display_name, result.latitude, result.longitude, "nominatim")


def geocode(raw_query: str) -> Location:
    query = " ".join((raw_query or "").split())
    if not query:
        raise LocationNotFound("Location must not be empty.")

    if match := _LATLON.match(query):
        lat, lon = float(match.group(1)), float(match.group(2))
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise LocationNotFound(f"'{query}' is not a valid latitude,longitude pair.", details={"query": query})
        return _validated(Location(query, f"{lat:.5f}, {lon:.5f}", lat, lon, "coordinates"))

    gazetteer = get_gazetteer()

    if match := _ZIP.match(query):
        point = gazetteer.lookup_zip(match.group(1))
        if point:
            return _validated(Location(query, f"ZIP {match.group(1)}", point[0], point[1], "zip_code"))

    parsed = parse_city_state(query)
    if parsed and not parsed.has_street:
        if entry := gazetteer.lookup(parsed.city, parsed.state):
            return _validated(Location(query, entry.label, entry.latitude, entry.longitude, "gazetteer"))
        if parsed.zip_code and (point := gazetteer.lookup_zip(parsed.zip_code)):
            return _validated(Location(query, f"{parsed.city}, {parsed.state} {parsed.zip_code}", *point, "zip_code"))
    elif parsed is None and "," not in query:
        # Bare city name: answer offline only when it is unambiguous nationally.
        matches = gazetteer.lookup_any_state(query)
        if len(matches) == 1:
            entry = matches[0]
            return _validated(Location(query, entry.label, entry.latitude, entry.longitude, "gazetteer"))

    # Network fallback (street addresses, landmarks, ambiguous names).
    location = _from_nominatim(query)
    if location is None and parsed is not None and (entry := gazetteer.lookup(parsed.city, parsed.state)):
        location = Location(query, entry.label, entry.latitude, entry.longitude, "gazetteer")
    if location is None:
        raise LocationNotFound(
            f"Could not find '{query}'. Try 'City, ST', a ZIP code, or 'lat,lon'.", details={"query": query}
        )
    return _validated(location)
