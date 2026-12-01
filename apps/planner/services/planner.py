"""
Trip planning use case: geocode -> route (1 external call) -> match stations -> optimise.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass
from datetime import timedelta

import numpy as np
from django.conf import settings
from django.utils import timezone

from apps.core.exceptions import FuelPlanInfeasible, StationDataMissing
from apps.core.geo import cumulative_distance_miles, densify, encode_polyline, simplify
from apps.core.http import track_external_calls
from apps.geocoding.service import Location, geocode
from apps.stations.index import RouteStation, get_station_index

from ..models import TripPlan
from .fuel_optimizer import FuelPlan, InfeasibleFuelPlan, optimize_balanced, optimize_fuel_stops, price_unaware_plan
from .routing import Route, get_routing_client

logger = logging.getLogger(__name__)

# Bump when planning logic changes so previously stored plans are no longer reused.
PLANNER_VERSION = 2
DENSIFY_STEP_MILES = 0.5
DISPLAY_SIMPLIFY_TOLERANCE_DEG = 0.0008  # ~ 80 m: visually lossless, ~10x fewer vertices
MAX_CORRIDOR_STATIONS_STORED = 1500


STRATEGY_BALANCED = "balanced"
STRATEGY_CHEAPEST = "cheapest"
STRATEGIES = (STRATEGY_BALANCED, STRATEGY_CHEAPEST)


@dataclass(frozen=True)
class PlanOptions:
    start_fuel_percent: float = 100.0
    corridor_miles: float = settings.DEFAULT_CORRIDOR_MILES
    strategy: str = STRATEGY_BALANCED

    def fingerprint(self, start: str, finish: str) -> str:
        payload = json.dumps(
            {
                "version": PLANNER_VERSION,
                "start": " ".join(start.lower().split()),
                "finish": " ".join(finish.lower().split()),
                "start_fuel_percent": round(self.start_fuel_percent, 2),
                "corridor_miles": round(self.corridor_miles, 2),
                "strategy": self.strategy,
                "stop_overhead": settings.FUEL_STOP_OVERHEAD_USD,
                "range": settings.VEHICLE_MAX_RANGE_MILES,
                "mpg": settings.VEHICLE_MILES_PER_GALLON,
            },
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode()).hexdigest()


@dataclass
class PlanOutcome:
    trip: TripPlan
    cached: bool
    external_api_calls: int
    external_calls_detail: list[dict]
    compute_ms: float


def plan_trip(start_query: str, finish_query: str, options: PlanOptions | None = None) -> PlanOutcome:
    options = options or PlanOptions()
    started = time.perf_counter()

    fingerprint = options.fingerprint(start_query, finish_query)
    fresh_after = timezone.now() - timedelta(seconds=settings.PLAN_CACHE_TTL_SECONDS)
    existing = (
        TripPlan.objects.filter(request_fingerprint=fingerprint, created_at__gte=fresh_after)
        .order_by("-created_at")
        .first()
    )
    if existing:
        return PlanOutcome(existing, True, 0, [], _elapsed_ms(started))

    index = get_station_index()
    if not len(index):
        raise StationDataMissing()

    with track_external_calls() as tracker:
        start = geocode(start_query)
        finish = geocode(finish_query)
        route = get_routing_client().route(start, finish)

    coords = densify(route.coordinates, DENSIFY_STEP_MILES)
    cumulative = cumulative_distance_miles(coords)
    if cumulative[-1] > 0:
        # Calibrate polyline length to the routing engine's road distance.
        cumulative *= route.distance_miles / cumulative[-1]

    corridor = index.match_route(coords, cumulative, options.corridor_miles)
    max_range = settings.VEHICLE_MAX_RANGE_MILES
    mpg = settings.VEHICLE_MILES_PER_GALLON
    start_fuel_miles = max_range * options.start_fuel_percent / 100.0

    common = {"max_range_miles": max_range, "miles_per_gallon": mpg, "start_fuel_miles": start_fuel_miles}
    try:
        cheapest = optimize_fuel_stops(route.distance_miles, corridor, **common)
        if options.strategy == STRATEGY_BALANCED:
            plan = optimize_balanced(
                route.distance_miles, corridor, stop_overhead=settings.FUEL_STOP_OVERHEAD_USD, **common
            )
        else:
            plan = cheapest
        baseline = price_unaware_plan(route.distance_miles, corridor, **common)
    except InfeasibleFuelPlan as exc:
        raise FuelPlanInfeasible(
            str(exc),
            details={
                "stranded_at_mile": round(exc.stranded_at_mile, 1),
                "next_fuel_mile": round(exc.next_fuel_mile, 1),
                "max_range_miles": max_range,
                "hint": "Try a wider corridor_miles or a higher start_fuel_percent.",
            },
        ) from exc

    result = build_result(start, finish, route, plan, cheapest, baseline, corridor, options)
    trip = TripPlan.objects.create(
        start_query=start_query[:255],
        finish_query=finish_query[:255],
        request_fingerprint=fingerprint,
        distance_miles=round(route.distance_miles, 2),
        total_fuel_cost=round(plan.total_cost, 2),
        result=result,
        corridor_stations=corridor_payload(corridor),
    )
    compute_ms = _elapsed_ms(started)
    logger.info(
        "planned trip=%s miles=%.0f stops=%d cost=%.2f external_calls=%d ms=%.0f",
        trip.pk,
        route.distance_miles,
        len(plan.stops),
        plan.total_cost,
        tracker.count,
        compute_ms,
    )
    return PlanOutcome(trip, False, tracker.count, tracker.calls, compute_ms)


# --------------------------------------------------------------------------------------
# Response building
# --------------------------------------------------------------------------------------
def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)


def _money(value: float) -> float:
    return round(value + 1e-9, 2)


def format_duration(seconds: float) -> str:
    minutes = round(seconds / 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min" if hours else f"{minutes} min"


def station_payload(rs: RouteStation) -> dict:
    s = rs.station
    return {
        "opis_id": s.opis_id,
        "name": s.name,
        "address": s.address,
        "city": s.city,
        "state": s.state,
        "latitude": round(s.latitude, 5),
        "longitude": round(s.longitude, 5),
    }


def corridor_payload(corridor: list[RouteStation]) -> list[list]:
    """Compact list of every station considered (rendered as a price heat-layer on the map)."""
    ordered = sorted(corridor, key=lambda rs: rs.price)[:MAX_CORRIDOR_STATIONS_STORED]
    return [
        [
            round(rs.station.latitude, 5),
            round(rs.station.longitude, 5),
            round(rs.price, 3),
            rs.station.name,
            rs.station.city,
            rs.station.state,
            round(rs.route_mile, 1),
        ]
        for rs in ordered
    ]


def build_result(
    start: Location,
    finish: Location,
    route: Route,
    plan: FuelPlan,
    cheapest: FuelPlan,
    baseline: FuelPlan,
    corridor: list[RouteStation],
    options: PlanOptions,
) -> dict:
    max_range = settings.VEHICLE_MAX_RANGE_MILES
    mpg = settings.VEHICLE_MILES_PER_GALLON

    display = simplify(route.coordinates, DISPLAY_SIMPLIFY_TOLERANCE_DEG)
    corridor_prices = np.array([rs.price for rs in corridor]) if corridor else np.zeros(0)
    avg_price_paid = plan.average_price_paid

    stops = [
        {
            "stop_number": i,
            "station": station_payload(stop.station),
            "price_per_gallon": round(stop.station.price, 3),
            "route_mile": round(stop.station.route_mile, 1),
            "distance_from_route_miles": round(stop.station.offset_miles, 1),
            "gallons_purchased": round(stop.gallons, 2),
            "cost": _money(stop.cost),
            "fuel_on_arrival_gallons": round(stop.fuel_on_arrival_gallons, 2),
            "fuel_on_departure_gallons": round(stop.fuel_on_departure_gallons, 2),
        }
        for i, stop in enumerate(plan.stops, start=1)
    ]

    savings = baseline.total_cost - plan.total_cost
    return {
        "start": start.as_dict(),
        "finish": finish.as_dict(),
        "route": {
            "distance_miles": round(route.distance_miles, 1),
            "duration_hours": round(route.duration_seconds / 3600, 2),
            "duration_text": format_duration(route.duration_seconds),
            "provider": route.provider,
            "polyline": encode_polyline(display, precision=5),
            "geometry": {
                "type": "LineString",
                "coordinates": [[round(lon, 5), round(lat, 5)] for lat, lon in display],
            },
        },
        "vehicle": {
            "max_range_miles": max_range,
            "miles_per_gallon": mpg,
            "tank_capacity_gallons": round(max_range / mpg, 2),
            "starting_fuel_gallons": round(plan.starting_fuel_gallons, 2),
        },
        "fuel_summary": {
            "total_fuel_cost": _money(plan.total_cost),
            "currency": "USD",
            "strategy": options.strategy,
            "number_of_stops": len(plan.stops),
            "total_gallons_purchased": round(plan.gallons_purchased, 2),
            "total_gallons_consumed": round(plan.gallons_consumed, 2),
            "average_price_paid": round(avg_price_paid, 3) if avg_price_paid is not None else None,
            "stations_considered": len(corridor),
            "corridor_price_min": round(float(corridor_prices.min()), 3) if corridor_prices.size else None,
            "corridor_price_avg": round(float(corridor_prices.mean()), 3) if corridor_prices.size else None,
            "corridor_price_max": round(float(corridor_prices.max()), 3) if corridor_prices.size else None,
            "cheapest_possible_cost": _money(cheapest.total_cost),
            "cheapest_possible_stops": len(cheapest.stops),
            "price_unaware_cost": _money(baseline.total_cost),
            "estimated_savings": _money(max(savings, 0.0)),
        },
        "fuel_stops": stops,
        "request": {
            "start": start.query,
            "finish": finish.query,
            "start_fuel_percent": options.start_fuel_percent,
            "corridor_miles": options.corridor_miles,
            "strategy": options.strategy,
        },
        "assumptions": [
            f"Vehicle range is {max_range:.0f} miles at {mpg:.0f} MPG ({max_range / mpg:.0f} gallon tank).",
            f"The vehicle departs with {options.start_fuel_percent:.0f}% of a tank; that fuel is not charged.",
            "Fuel is bought only where the plan stops; the vehicle arrives with an empty tank (no fuel is wasted).",
            (
                f"Strategy 'balanced' minimises fuel cost + ${settings.FUEL_STOP_OVERHEAD_USD:g} per stop to avoid "
                "pointless micro-stops; 'cheapest' minimises fuel dollars only (see cheapest_possible_cost)."
            ),
            f"Stations within {options.corridor_miles:g} miles of the route are considered on-route.",
            "Station coordinates are city-level (the price file has no coordinates); duplicate price rows for one "
            "station use the lowest listed price.",
            "price_unaware_cost is what a driver who refuels at the last station before running dry would pay "
            "for the same number of gallons.",
        ],
    }
