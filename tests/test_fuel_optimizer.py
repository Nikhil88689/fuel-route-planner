import math
import random
from dataclasses import dataclass

from django.test import SimpleTestCase

from apps.planner.services.fuel_optimizer import (
    InfeasibleFuelPlan,
    optimize_balanced,
    optimize_fuel_stops,
    price_unaware_plan,
)


@dataclass(frozen=True)
class Stop:
    route_mile: float
    price: float


def plan(route, stations, rng=500, mpg=10, start=None):
    return optimize_fuel_stops(route, stations, max_range_miles=rng, miles_per_gallon=mpg, start_fuel_miles=start)


def brute_force_cost(route: int, stations: list[Stop], rng: int, start: int, stop_overhead: float = 0.0) -> float:
    """Exact DP over integer fuel levels (only valid for integer positions)."""
    ordered = sorted(stations, key=lambda s: s.route_mile)
    positions = [0] + [int(s.route_mile) for s in ordered] + [route]
    prices = [math.inf] + [s.price for s in ordered] + [0.0]
    best = {start: 0.0}  # fuel on arrival at node 0 -> cost
    for i in range(len(positions) - 1):
        nxt: dict[int, float] = {}
        leg = positions[i + 1] - positions[i]
        for fuel, cost in best.items():
            max_buy = 0 if math.isinf(prices[i]) else rng - fuel
            for buy in range(0, max_buy + 1):
                left = fuel + buy - leg
                if left < 0:
                    continue
                c = cost + buy * prices[i] + stop_overhead if buy else cost  # avoid 0 * inf = nan at the origin
                if c < nxt.get(left, math.inf):
                    nxt[left] = c
        best = nxt
        if not best:
            return math.inf
    return min(best.values())


class FuelOptimizerTests(SimpleTestCase):
    def test_no_stop_needed_when_destination_within_starting_range(self):
        result = plan(420, [Stop(100, 3.0), Stop(300, 2.5)])
        self.assertEqual(result.stops, [])
        self.assertEqual(result.total_cost, 0)
        self.assertAlmostEqual(result.gallons_consumed, 42.0)

    def test_skips_expensive_station_and_buys_only_what_is_needed_at_cheaper_one(self):
        # $4 at mile 100 is passed by, because $3 at mile 300 is reachable on the starting fuel.
        result = plan(800, [Stop(100, 4.0), Stop(300, 3.0), Stop(450, 3.5)])
        self.assertEqual([s.station.route_mile for s in result.stops], [300])
        self.assertAlmostEqual(result.stops[0].gallons, 30.0)  # 500 mi left to go - 200 mi in the tank
        self.assertAlmostEqual(result.total_cost, 90.0)
        self.assertAlmostEqual(result.stops[0].fuel_on_arrival_gallons, 20.0)

    def test_fills_up_when_no_cheaper_station_is_ahead(self):
        result = plan(1200, [Stop(400, 3.0), Stop(800, 4.0), Stop(900, 5.0)])
        self.assertEqual(
            [(s.station.route_mile, round(s.gallons, 6)) for s in result.stops], [(400, 40.0), (800, 30.0)]
        )
        self.assertAlmostEqual(result.total_cost, 40 * 3.0 + 30 * 4.0)
        self.assertAlmostEqual(result.gallons_purchased, (1200 - 500) / 10)

    def test_cross_country_buys_exactly_the_fuel_needed(self):
        stations = [Stop(m, 3 + (m % 7) / 10) for m in range(50, 2800, 60)]
        result = plan(2800, stations)
        self.assertAlmostEqual(result.gallons_purchased, (2800 - 500) / 10)
        for stop in result.stops:
            self.assertLessEqual(stop.fuel_on_departure_gallons, 50 + 1e-9)
            self.assertGreaterEqual(stop.fuel_on_arrival_gallons, -1e-9)

    def test_partial_start_fuel(self):
        result = plan(300, [Stop(0, 3.0), Stop(150, 2.0)], start=0)
        self.assertEqual([s.station.route_mile for s in result.stops], [0, 150])
        self.assertAlmostEqual(result.total_cost, 15 * 3.0 + 15 * 2.0)

    def test_gap_longer_than_range_is_infeasible(self):
        with self.assertRaises(InfeasibleFuelPlan) as ctx:
            plan(1500, [Stop(400, 3.0), Stop(1000, 3.0)])
        self.assertEqual(ctx.exception.stranded_at_mile, 400)
        self.assertEqual(ctx.exception.next_fuel_mile, 1000)

    def test_stations_outside_route_are_ignored(self):
        result = plan(600, [Stop(-5, 1.0), Stop(200, 3.0), Stop(700, 1.0)])
        self.assertEqual([s.station.route_mile for s in result.stops], [200])

    def test_matches_brute_force_optimum_on_random_instances(self):
        rnd = random.Random(42)
        checked = 0
        for _ in range(1000):
            rng = rnd.randint(4, 10)
            route = rnd.randint(1, 40)
            stations = [
                Stop(rnd.randint(0, route), rnd.choice([1.0, 1.5, 2.0, 2.5, 3.0, 3.5]))
                for _ in range(rnd.randint(0, 12))
            ]
            start = rnd.randint(0, rng)
            expected = brute_force_cost(route, stations, rng, start)
            try:
                got = plan(route, stations, rng=rng, mpg=1, start=start).total_cost
            except InfeasibleFuelPlan:
                self.assertTrue(math.isinf(expected))
                continue
            self.assertAlmostEqual(got, expected, places=6)
            checked += 1
        self.assertGreater(checked, 300)

    def test_never_worse_than_price_unaware_baseline(self):
        rnd = random.Random(7)
        for _ in range(200):
            route = rnd.uniform(100, 3000)
            stations = [Stop(rnd.uniform(0, route), rnd.uniform(2.7, 4.5)) for _ in range(rnd.randint(20, 120))]
            try:
                smart = plan(route, stations)
                naive = price_unaware_plan(route, stations, max_range_miles=500, miles_per_gallon=10)
            except InfeasibleFuelPlan:
                continue
            self.assertLessEqual(smart.total_cost, naive.total_cost + 1e-6)
            self.assertAlmostEqual(smart.gallons_purchased, naive.gallons_purchased, places=6)


class BalancedOptimizerTests(SimpleTestCase):
    def test_avoids_micro_stops_for_a_tiny_price_difference(self):
        # Empty tank at a $3.00 station; a $2.99 station is 10 miles ahead.
        stations = [Stop(0, 3.00), Stop(10, 2.99)]
        cheapest = plan(400, stations, start=0)
        balanced = optimize_balanced(
            400, stations, max_range_miles=500, miles_per_gallon=10, start_fuel_miles=0, stop_overhead=15
        )
        self.assertEqual([round(s.gallons, 6) for s in cheapest.stops], [1.0, 39.0])  # 1 gallon "micro stop"
        self.assertEqual([round(s.gallons, 6) for s in balanced.stops], [40.0])
        self.assertAlmostEqual(balanced.total_cost - cheapest.total_cost, 0.39)

    def test_zero_overhead_is_the_cheapest_plan(self):
        stations = [Stop(m, 3 + (m % 5) / 10) for m in range(40, 2000, 45)]
        a = optimize_balanced(2000, stations, max_range_miles=500, miles_per_gallon=10, stop_overhead=0)
        self.assertAlmostEqual(a.total_cost, plan(2000, stations).total_cost)

    def test_matches_brute_force_objective_on_random_instances(self):
        rnd = random.Random(1234)
        checked = 0
        for _ in range(600):
            rng = rnd.randint(4, 10)
            route = rnd.randint(1, 40)
            stations = [
                Stop(rnd.randint(0, route), rnd.choice([1.0, 1.5, 2.0, 2.5, 3.0])) for _ in range(rnd.randint(2, 12))
            ]
            start = rnd.randint(0, rng)
            overhead = rnd.choice([0.5, 2.0, 5.0])
            expected = brute_force_cost(route, stations, rng, start, stop_overhead=overhead)
            if math.isinf(expected):
                continue
            got = optimize_balanced(
                route, stations, max_range_miles=rng, miles_per_gallon=1, start_fuel_miles=start, stop_overhead=overhead
            )
            self.assertAlmostEqual(got.total_cost + overhead * len(got.stops), expected, places=6)
            checked += 1
        self.assertGreater(checked, 200)
