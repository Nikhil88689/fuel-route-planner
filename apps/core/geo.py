"""
Vectorised geometry helpers (numpy) used by station matching and route rendering.

Coordinates are handled as ``(lat, lon)`` numpy arrays of shape ``(N, 2)`` internally.
GeoJSON output converts to ``[lon, lat]`` at the edges.
"""

from __future__ import annotations

import math

import numpy as np

EARTH_RADIUS_MILES = 3958.7613
METERS_PER_MILE = 1609.344


def haversine_miles(lat1, lon1, lat2, lon2):
    """Great-circle distance in miles. Works with scalars or numpy arrays."""
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = np.sin(dlat / 2.0) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin(dlon / 2.0) ** 2
    return 2.0 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(np.clip(a, 0.0, 1.0)))


def to_unit_vectors(lat, lon) -> np.ndarray:
    """Project lat/lon (degrees) onto the unit sphere -> (N, 3) array for KD-tree lookups."""
    lat_r = np.radians(np.asarray(lat, dtype=float))
    lon_r = np.radians(np.asarray(lon, dtype=float))
    cos_lat = np.cos(lat_r)
    return np.column_stack((cos_lat * np.cos(lon_r), cos_lat * np.sin(lon_r), np.sin(lat_r)))


def miles_to_chord(miles: float) -> float:
    """Straight-line (chord) distance on the unit sphere for a surface distance in miles."""
    return 2.0 * math.sin(miles / (2.0 * EARTH_RADIUS_MILES))


def chord_to_miles(chord):
    """Inverse of :func:`miles_to_chord` (vectorised)."""
    return 2.0 * EARTH_RADIUS_MILES * np.arcsin(np.clip(np.asarray(chord) / 2.0, 0.0, 1.0))


def segment_lengths_miles(coords: np.ndarray) -> np.ndarray:
    if len(coords) < 2:
        return np.zeros(0)
    return haversine_miles(coords[:-1, 0], coords[:-1, 1], coords[1:, 0], coords[1:, 1])


def cumulative_distance_miles(coords: np.ndarray) -> np.ndarray:
    """Distance along the polyline (miles) at every vertex; first value is 0."""
    return np.concatenate(([0.0], np.cumsum(segment_lengths_miles(coords))))


def densify(coords: np.ndarray, max_step_miles: float) -> np.ndarray:
    """
    Insert interpolated vertices so that no segment is longer than ``max_step_miles``.

    Routing engines emit very few vertices on long straight interstate stretches; densifying
    guarantees that "nearest route vertex" is a good approximation of "nearest point on the
    route" when we measure how far a station is from the road.
    """
    if len(coords) < 2:
        return coords
    seg = segment_lengths_miles(coords)
    pieces = np.maximum(1, np.ceil(seg / max_step_miles).astype(int))
    if np.all(pieces == 1):
        return coords
    starts = np.repeat(coords[:-1], pieces, axis=0)
    ends = np.repeat(coords[1:], pieces, axis=0)
    # Fraction along each segment for each generated point: 0, 1/n, ..., (n-1)/n
    offsets = np.arange(pieces.sum()) - np.repeat(np.cumsum(pieces) - pieces, pieces)
    frac = (offsets / np.repeat(pieces, pieces))[:, None]
    dense = starts + (ends - starts) * frac
    return np.vstack((dense, coords[-1:]))


def simplify(coords: np.ndarray, tolerance_deg: float) -> np.ndarray:
    """
    Ramer-Douglas-Peucker line simplification (iterative, vectorised per segment).

    Used only to shrink the geometry returned to clients; all distance maths runs on the
    full-resolution route.
    """
    n = len(coords)
    if n < 3:
        return coords
    keep = np.zeros(n, dtype=bool)
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        start, end = stack.pop()
        if end <= start + 1:
            continue
        a, b = coords[start], coords[end]
        pts = coords[start + 1 : end]
        ab = b - a
        norm = math.hypot(ab[0], ab[1])
        if norm == 0.0:
            dists = np.hypot(pts[:, 0] - a[0], pts[:, 1] - a[1])
        else:
            dists = np.abs(ab[0] * (pts[:, 1] - a[1]) - ab[1] * (pts[:, 0] - a[0])) / norm
        idx = int(np.argmax(dists))
        if dists[idx] > tolerance_deg:
            split = start + 1 + idx
            keep[split] = True
            stack.append((start, split))
            stack.append((split, end))
    return coords[keep]


# --------------------------------------------------------------------------------------
# Google encoded polyline algorithm
# https://developers.google.com/maps/documentation/utilities/polylinealgorithm
# --------------------------------------------------------------------------------------
def decode_polyline(encoded: str, precision: int = 5) -> np.ndarray:
    """Decode an encoded polyline into an (N, 2) array of (lat, lon)."""
    factor = 10**precision
    coords: list[tuple[float, float]] = []
    index = lat = lon = 0
    length = len(encoded)
    while index < length:
        deltas = []
        for _ in range(2):
            shift = result = 0
            while True:
                byte = ord(encoded[index]) - 63
                index += 1
                result |= (byte & 0x1F) << shift
                shift += 5
                if byte < 0x20:
                    break
            deltas.append(~(result >> 1) if result & 1 else result >> 1)
        lat += deltas[0]
        lon += deltas[1]
        coords.append((lat / factor, lon / factor))
    return np.array(coords, dtype=float).reshape(-1, 2)


def encode_polyline(coords, precision: int = 5) -> str:
    """Encode an iterable of (lat, lon) pairs as a Google encoded polyline string."""
    factor = 10**precision
    output: list[str] = []
    prev_lat = prev_lon = 0
    for lat, lon in coords:
        ilat = round(lat * factor)
        ilon = round(lon * factor)
        for delta in (ilat - prev_lat, ilon - prev_lon):
            value = ~(delta << 1) if delta < 0 else delta << 1
            while value >= 0x20:
                output.append(chr((0x20 | (value & 0x1F)) + 63))
                value >>= 5
            output.append(chr(value + 63))
        prev_lat, prev_lon = ilat, ilon
    return "".join(output)


# --------------------------------------------------------------------------------------
# USA bounds (contiguous states, Alaska, Hawaii) used to validate raw coordinates.
# --------------------------------------------------------------------------------------
US_BOUNDING_BOXES = (
    # (min_lat, max_lat, min_lon, max_lon)
    (24.396308, 49.384358, -125.0, -66.93457),  # contiguous US
    (51.214183, 71.538800, -179.148909, -129.9795),  # Alaska
    (18.910361, 22.235500, -160.2471, -154.806773),  # Hawaii
)


def is_within_usa(lat: float, lon: float) -> bool:
    return any(a <= lat <= b and c <= lon <= d for a, b, c, d in US_BOUNDING_BOXES)
