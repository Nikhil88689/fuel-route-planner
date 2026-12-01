"""
Fuel-stop optimisation for a fixed route: the classic "gas station problem".

Given the stations along a route (position + price), a tank that holds ``max_range_miles`` of
fuel and fuel that can be bought in any quantity, the following greedy strategy is provably
optimal (Khuller, Malekian & Mestre, "To fill or not to fill", 2007):

At every station, look ahead one full tank:

1. If a cheaper station is within range, buy *just enough* to reach the first such station.
2. Else, if the destination is within range, buy *just enough* to finish.
3. Otherwise this is the cheapest fuel for a full tank ahead: *fill up* and drive to the
   cheapest station within range.

Runs in O(n * k) where k is the number of stations within one tank (a few hundred at most),
so planning a coast-to-coast trip takes about a millisecond.

The pure minimum-dollar plan can contain "micro stops" (buy 1 gallon, drive 10 miles, buy
again because the next station is $0.006 cheaper). :func:`optimize_balanced` therefore also
offers a practical plan that minimises ``fuel cost + overhead per stop`` with an exact dynamic
programme, typically halving the number of stops for well under 1% extra fuel cost.

The module has no Django dependency, so it is trivial to unit test.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, TypeVar

import numpy as np

EPSILON = 1e-9


class StationOnRoute(Protocol):
    route_mile: float

    @property
    def price(self) -> float: ...


S = TypeVar("S", bound=StationOnRoute)


@dataclass(frozen=True)
class FuelStop:
    station: StationOnRoute
    gallons: float
    cost: float
    fuel_on_arrival_gallons: float
    fuel_on_departure_gallons: float


@dataclass(frozen=True)
class FuelPlan:
    stops: list[FuelStop]
    route_miles: float
    starting_fuel_gallons: float
    gallons_consumed: float

    @property
    def total_cost(self) -> float:
        return sum(stop.cost for stop in self.stops)

    @property
    def gallons_purchased(self) -> float:
        return sum(stop.gallons for stop in self.stops)

    @property
    def average_price_paid(self) -> float | None:
        purchased = self.gallons_purchased
        return self.total_cost / purchased if purchased > EPSILON else None


class InfeasibleFuelPlan(Exception):
    """Raised when the gap between two consecutive stations is longer than the vehicle's range."""

    def __init__(self, stranded_at_mile: float, next_fuel_mile: float, max_range_miles: float):
        self.stranded_at_mile = stranded_at_mile
        self.next_fuel_mile = next_fuel_mile
        self.max_range_miles = max_range_miles
        super().__init__(
            f"No fuel station reachable after mile {stranded_at_mile:.1f}; next fuel is at mile "
            f"{next_fuel_mile:.1f}, beyond the {max_range_miles:.0f} mile range."
        )


def _prepare[S: StationOnRoute](stations: Sequence[S], route_miles: float) -> list[S]:
    on_route = [s for s in stations if -EPSILON <= s.route_mile <= route_miles + EPSILON]
    return sorted(on_route, key=lambda s: (s.route_mile, s.price))


def optimize_fuel_stops[S: StationOnRoute](
    route_miles: float,
    stations: Sequence[S],
    *,
    max_range_miles: float,
    miles_per_gallon: float,
    start_fuel_miles: float | None = None,
) -> FuelPlan:
    """
    Cheapest refuelling plan for driving ``route_miles``.

    ``start_fuel_miles`` is how far the vehicle can drive on the fuel it departs with
    (defaults to a full tank). Fuel already in the tank at departure is not charged.
    """
    if route_miles < 0 or max_range_miles <= 0 or miles_per_gallon <= 0:
        raise ValueError("route_miles must be >= 0; range and MPG must be positive.")

    ordered = _prepare(stations, route_miles)
    positions = [s.route_mile for s in ordered]
    n = len(ordered)

    start_fuel = max_range_miles if start_fuel_miles is None else min(max(start_fuel_miles, 0.0), max_range_miles)
    fuel = start_fuel  # tracked in "miles of driving" units; converted to gallons on output
    position = 0.0
    current = -1  # index of the station we are at; -1 = trip origin (cannot buy fuel there)
    current_price = math.inf
    stops: list[FuelStop] = []

    def buy(miles_of_fuel: float) -> None:
        nonlocal fuel
        station = ordered[current]
        gallons = miles_of_fuel / miles_per_gallon
        stops.append(
            FuelStop(
                station=station,
                gallons=gallons,
                cost=gallons * station.price,
                fuel_on_arrival_gallons=fuel / miles_per_gallon,
                fuel_on_departure_gallons=(fuel + miles_of_fuel) / miles_per_gallon,
            )
        )
        fuel += miles_of_fuel

    while True:
        can_buy = current >= 0
        reach = position + (max_range_miles if can_buy else fuel)

        first_cheaper: int | None = None
        cheapest: int | None = None
        j = current + 1
        while j < n and positions[j] <= reach + EPSILON:
            price = ordered[j].price
            if price < current_price - EPSILON:
                first_cheaper = j
                break
            if cheapest is None or price <= ordered[cheapest].price:
                cheapest = j  # ties resolve to the farther station
            j += 1

        if first_cheaper is not None:
            distance = positions[first_cheaper] - position
            if can_buy and distance - fuel > EPSILON:
                buy(distance - fuel)
            fuel -= distance
            position, current, current_price = positions[first_cheaper], first_cheaper, ordered[first_cheaper].price
            continue

        remaining = route_miles - position
        if remaining <= reach - position + EPSILON:
            if can_buy and remaining - fuel > EPSILON:
                buy(remaining - fuel)
            fuel -= remaining
            break

        if cheapest is None:
            next_mile = positions[j] if j < n else route_miles
            raise InfeasibleFuelPlan(position, next_mile, max_range_miles)

        if can_buy and max_range_miles - fuel > EPSILON:
            buy(max_range_miles - fuel)
        fuel -= positions[cheapest] - position
        position, current, current_price = positions[cheapest], cheapest, ordered[cheapest].price

    return FuelPlan(
        stops=stops,
        route_miles=route_miles,
        starting_fuel_gallons=start_fuel / miles_per_gallon,
        gallons_consumed=route_miles / miles_per_gallon,
    )


def price_unaware_plan[S: StationOnRoute](
    route_miles: float,
    stations: Sequence[S],
    *,
    max_range_miles: float,
    miles_per_gallon: float,
    start_fuel_miles: float | None = None,
) -> FuelPlan:
    """
    Baseline used to quantify savings: a driver who ignores prices, drives as far as the tank
    allows, refuels at the last station before running dry and fills up (only buying what is
    needed on the final stop, so both plans buy exactly the same number of gallons).
    """
    ordered = _prepare(stations, route_miles)
    start_fuel = max_range_miles if start_fuel_miles is None else min(max(start_fuel_miles, 0.0), max_range_miles)
    fuel, position, current = start_fuel, 0.0, -1
    stops: list[FuelStop] = []

    while route_miles - position > fuel + EPSILON:
        reach = position + fuel
        farthest = None
        for j in range(current + 1, len(ordered)):
            if ordered[j].route_mile > reach + EPSILON:
                break
            farthest = j
        if farthest is None:
            next_mile = ordered[current + 1].route_mile if current + 1 < len(ordered) else route_miles
            raise InfeasibleFuelPlan(position, next_mile, max_range_miles)
        if farthest == current:
            raise InfeasibleFuelPlan(position, route_miles, max_range_miles)

        fuel -= ordered[farthest].route_mile - position
        position, current = ordered[farthest].route_mile, farthest
        target = min(max_range_miles, route_miles - position)
        if target - fuel > EPSILON:
            gallons = (target - fuel) / miles_per_gallon
            price = ordered[current].price
            stops.append(
                FuelStop(ordered[current], gallons, gallons * price, fuel / miles_per_gallon, target / miles_per_gallon)
            )
            fuel = target

    return FuelPlan(stops, route_miles, start_fuel / miles_per_gallon, route_miles / miles_per_gallon)


def optimize_balanced[S: StationOnRoute](
    route_miles: float,
    stations: Sequence[S],
    *,
    max_range_miles: float,
    miles_per_gallon: float,
    start_fuel_miles: float | None = None,
    stop_overhead: float = 15.0,
    resolution_miles: float = 1.0,
) -> FuelPlan:
    """
    Minimise ``fuel cost + stop_overhead * number_of_stops``.

    Step 1 - choose *where* to stop with a dynamic programme over "reach" (the route mile the
    fuel in the tank lasts until), discretised to ``resolution_miles`` (1 mile = 0.1 gal).
    Reach is an absolute position, so driving never changes it and no rounding error
    accumulates along the route. Each station is one vectorised numpy pass over at most one
    tank's worth of reach values (prefix-minimum trick), so the DP costs O(n * range).

    Step 2 - decide *how much* to buy at the chosen stations with the exact greedy above
    (optimal for a fixed set of stations), so reported gallons and dollars are exact.

    ``stop_overhead`` = 0 returns the pure cost-optimal plan.
    """
    cheapest = optimize_fuel_stops(
        route_miles, stations, max_range_miles=max_range_miles, miles_per_gallon=miles_per_gallon,
        start_fuel_miles=start_fuel_miles,
    )  # fmt: skip  # also validates feasibility (raises InfeasibleFuelPlan)
    if stop_overhead <= 0 or len(cheapest.stops) <= 1:
        return cheapest

    ordered = _prepare(stations, route_miles)
    unit = resolution_miles
    start_fuel = max_range_miles if start_fuel_miles is None else min(max(start_fuel_miles, 0.0), max_range_miles)
    size = math.ceil(route_miles / unit - EPSILON) + 1  # reach index k <=> reach k * unit miles
    best = np.full(size, np.inf)
    best[min(math.floor(start_fuel / unit + EPSILON), size - 1)] = 0.0
    ks = np.arange(size, dtype=float)
    decisions: list[tuple[int, np.ndarray]] = []  # per station: (window start, source reach or -1)

    for station in ordered:
        lo = math.ceil(station.route_mile / unit - EPSILON)  # must hold enough fuel to arrive
        best[: min(lo, size)] = np.inf
        hi = min(size - 1, math.floor((station.route_mile + max_range_miles) / unit + EPSILON))
        if lo > hi:
            decisions.append((lo, np.empty(0, dtype=np.int64)))
            continue
        window = best[lo : hi + 1]
        per_unit = station.price * unit / miles_per_gallon
        adjusted = window - ks[lo : hi + 1] * per_unit
        prefix_min = np.minimum.accumulate(adjusted)
        prefix_arg = np.maximum.accumulate(np.where(adjusted == prefix_min, np.arange(window.size), 0))

        bought = np.full(window.size, np.inf)
        bought[1:] = prefix_min[:-1] + ks[lo + 1 : hi + 1] * per_unit + stop_overhead
        improve = bought < window - EPSILON
        source = np.full(window.size, -1, dtype=np.int64)
        source[1:] = np.where(improve[1:], prefix_arg[:-1] + lo, -1)
        best[lo : hi + 1] = np.where(improve, bought, window)
        decisions.append((lo, source))

    final_lo = math.ceil(route_miles / unit - EPSILON)
    if final_lo >= size or not np.isfinite(best[final_lo:]).any():
        return cheapest  # discretisation edge case: fall back to the exact plan

    reach = final_lo + int(np.argmin(best[final_lo:]))
    chosen: list[S] = []
    for station, (lo, source) in zip(reversed(ordered), reversed(decisions), strict=False):
        offset = reach - lo
        if 0 <= offset < source.size and source[offset] >= 0:
            chosen.append(station)
            reach = int(source[offset])

    try:
        balanced = optimize_fuel_stops(
            route_miles,
            chosen,
            max_range_miles=max_range_miles,
            miles_per_gallon=miles_per_gallon,
            start_fuel_miles=start_fuel_miles,
        )
    except InfeasibleFuelPlan:
        return cheapest

    def objective(p: FuelPlan) -> float:
        return p.total_cost + stop_overhead * len(p.stops)

    return balanced if objective(balanced) <= objective(cheapest) + EPSILON else cheapest
