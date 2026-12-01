"""Place-name normalisation shared by the gazetteer builder, the station importer and geocoding."""

from __future__ import annotations

import re

US_STATES: dict[str, str] = {
    "AL": "Alabama",
    "AK": "Alaska",
    "AZ": "Arizona",
    "AR": "Arkansas",
    "CA": "California",
    "CO": "Colorado",
    "CT": "Connecticut",
    "DE": "Delaware",
    "DC": "District of Columbia",
    "FL": "Florida",
    "GA": "Georgia",
    "HI": "Hawaii",
    "ID": "Idaho",
    "IL": "Illinois",
    "IN": "Indiana",
    "IA": "Iowa",
    "KS": "Kansas",
    "KY": "Kentucky",
    "LA": "Louisiana",
    "ME": "Maine",
    "MD": "Maryland",
    "MA": "Massachusetts",
    "MI": "Michigan",
    "MN": "Minnesota",
    "MS": "Mississippi",
    "MO": "Missouri",
    "MT": "Montana",
    "NE": "Nebraska",
    "NV": "Nevada",
    "NH": "New Hampshire",
    "NJ": "New Jersey",
    "NM": "New Mexico",
    "NY": "New York",
    "NC": "North Carolina",
    "ND": "North Dakota",
    "OH": "Ohio",
    "OK": "Oklahoma",
    "OR": "Oregon",
    "PA": "Pennsylvania",
    "RI": "Rhode Island",
    "SC": "South Carolina",
    "SD": "South Dakota",
    "TN": "Tennessee",
    "TX": "Texas",
    "UT": "Utah",
    "VT": "Vermont",
    "VA": "Virginia",
    "WA": "Washington",
    "WV": "West Virginia",
    "WI": "Wisconsin",
    "WY": "Wyoming",
}

_STATE_BY_NAME = {name.lower(): abbr for abbr, name in US_STATES.items()}

_TOKEN_EXPANSIONS = {"st": "saint", "ste": "sainte", "ft": "fort", "mt": "mount"}
_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_PARENS = re.compile(r"\(.*?\)")


def place_key(name: str) -> str:
    """
    Canonical lookup key for a place name.

    ``"St. Louis"``, ``"Saint Louis"`` and ``"ST LOUIS"`` -> ``"saintlouis"``;
    ``"Mc Calla"`` / ``"McCalla"`` -> ``"mccalla"``; ``"De Forest"`` / ``"DeForest"`` -> ``"deforest"``.
    """
    text = _PARENS.sub(" ", name.lower()).replace("&", " and ")
    tokens = [_TOKEN_EXPANSIONS.get(tok, tok) for tok in _NON_ALNUM.split(text) if tok]
    return "".join(tokens)


def normalize_state(value: str) -> str | None:
    """Return the USPS abbreviation for a state code or full state name, else ``None``."""
    cleaned = " ".join(value.replace(".", " ").split()).strip()
    if not cleaned:
        return None
    upper = cleaned.upper()
    if upper in US_STATES:
        return upper
    return _STATE_BY_NAME.get(cleaned.lower())
