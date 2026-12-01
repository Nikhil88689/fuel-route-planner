"""
End-to-end API tests. The OSRM HTTP call is mocked at the session level, so the whole
stack (validation -> geocoding -> routing client -> station index -> optimiser -> response)
runs for real while staying offline and deterministic.
"""

from decimal import Decimal
from unittest import mock

import numpy as np
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from apps.core.geo import METERS_PER_MILE, cumulative_distance_miles, densify, encode_polyline
from apps.planner.models import TripPlan
from apps.stations.index import reset_station_index
from apps.stations.models import FuelStation

START = "35.0,-100.0"
FINISH = "35.0,-85.0"  # ~850 road miles due east along latitude 35


def osrm_response(start=(35.0, -100.0), finish=(35.0, -85.0), status=200, code="Ok"):
    coords = densify(np.array([start, finish]), 5.0)
    distance_m = cumulative_distance_miles(coords)[-1] * METERS_PER_MILE
    payload = {"code": code}
    if code == "Ok":
        payload["routes"] = [
            {"geometry": encode_polyline(coords, 6), "distance": distance_m, "duration": distance_m / 29}
        ]
    return mock.Mock(status_code=status, json=lambda: payload)


class RoutePlanAPITests(TestCase):
    url = reverse("route-plan")

    def setUp(self):
        cache.clear()
        stations = [
            (1, "WEST EXPENSIVE", -97.0, "4.10"),
            (2, "CHEAP MIDDLE", -95.0, "2.95"),
            (3, "PRICEY EAST", -91.0, "3.90"),
            (4, "BUDGET EAST", -90.0, "3.05"),
            (5, "FAR OFF ROUTE", -93.0, "1.00"),  # 70 miles north of the route: must be ignored
        ]
        for opis_id, name, lon, price in stations:
            FuelStation.objects.create(
                opis_id=opis_id,
                name=name,
                address="I-40",
                city="Testville",
                state="OK",
                retail_price=Decimal(price),
                latitude=36.0 if opis_id == 5 else 35.0,
                longitude=lon,
                geocode_source=FuelStation.GeocodeSource.GAZETTEER,
            )
        reset_station_index()
        patcher = mock.patch("apps.core.http.get_session")
        self.session = patcher.start().return_value
        self.session.get.return_value = osrm_response()
        self.addCleanup(patcher.stop)
        self.addCleanup(reset_station_index)

    def test_plan_returns_route_map_stops_and_cost_with_one_external_call(self):
        res = self.client.post(self.url, {"start": START, "finish": FINISH}, content_type="application/json")
        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()

        self.assertEqual(body["meta"]["external_api_calls"], 1)
        self.assertEqual(res["X-External-API-Calls"], "1")
        self.assertEqual(self.session.get.call_count, 1)
        self.assertFalse(body["meta"]["cached"])

        self.assertAlmostEqual(body["route"]["distance_miles"], 849, delta=5)
        self.assertEqual(body["route"]["geometry"]["type"], "LineString")
        self.assertTrue(body["route"]["polyline"])
        self.assertIn(f"/trips/{body['trip_id']}/map/?", body["map"]["html_url"])

        stop_names = [s["station"]["name"] for s in body["fuel_stops"]]
        self.assertNotIn("FAR OFF ROUTE", stop_names)
        self.assertNotIn("WEST EXPENSIVE", stop_names)
        self.assertEqual(stop_names[0], "CHEAP MIDDLE")

        summary = body["fuel_summary"]
        self.assertAlmostEqual(summary["total_fuel_cost"], sum(s["cost"] for s in body["fuel_stops"]), delta=0.02)
        expected_gallons = (body["route"]["distance_miles"] - 500) / 10
        self.assertAlmostEqual(summary["total_gallons_purchased"], expected_gallons, delta=0.1)
        self.assertEqual(summary["stations_considered"], 4)
        self.assertGreaterEqual(summary["price_unaware_cost"], summary["total_fuel_cost"])

    def test_identical_request_is_served_from_cache_without_external_calls(self):
        first = self.client.get(self.url, {"start": START, "finish": FINISH}).json()
        second = self.client.get(self.url, {"start": START, "finish": FINISH}).json()
        self.assertEqual(self.session.get.call_count, 1)
        self.assertTrue(second["meta"]["cached"])
        self.assertEqual(second["meta"]["external_api_calls"], 0)
        self.assertEqual(first["trip_id"], second["trip_id"])
        self.assertEqual(TripPlan.objects.count(), 1)

    def test_route_cache_shared_across_different_options(self):
        self.client.get(self.url, {"start": START, "finish": FINISH})
        res = self.client.get(self.url, {"start": START, "finish": FINISH, "start_fuel_percent": 50})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["meta"]["external_api_calls"], 0)
        self.assertEqual(res.json()["vehicle"]["starting_fuel_gallons"], 25)

    def test_validation_errors(self):
        res = self.client.get(self.url, {"start": START})
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.json()["error"]["code"], "invalid_request")
        self.assertIn("finish", res.json()["error"]["details"])

        res = self.client.get(self.url, {"start": START, "finish": FINISH, "start_fuel_percent": 150})
        self.assertEqual(res.status_code, 400)

    def test_location_outside_usa(self):
        res = self.client.get(self.url, {"start": "51.5074,-0.1278", "finish": FINISH})
        self.assertEqual(res.status_code, 422)
        self.assertEqual(res.json()["error"]["code"], "location_outside_usa")
        self.session.get.assert_not_called()

    def test_no_route(self):
        self.session.get.return_value = osrm_response(status=400, code="NoRoute")
        res = self.client.get(self.url, {"start": START, "finish": FINISH})
        self.assertEqual(res.status_code, 422)
        self.assertEqual(res.json()["error"]["code"], "route_not_found")

    def test_upstream_failure(self):
        self.session.get.return_value = mock.Mock(status_code=502, json=mock.Mock(side_effect=ValueError))
        res = self.client.get(self.url, {"start": START, "finish": FINISH})
        self.assertEqual(res.status_code, 503)
        self.assertEqual(res.json()["error"]["code"], "upstream_unavailable")

    def test_infeasible_when_no_fuel_within_range(self):
        FuelStation.objects.filter(opis_id__in=[2, 3, 4]).delete()
        reset_station_index()
        res = self.client.get(self.url, {"start": START, "finish": FINISH})
        self.assertEqual(res.status_code, 422)
        self.assertEqual(res.json()["error"]["code"], "fuel_plan_infeasible")

    def test_geojson_detail_map_and_health_endpoints(self):
        trip_id = self.client.get(self.url, {"start": START, "finish": FINISH}).json()["trip_id"]

        geo = self.client.get(reverse("trip-geojson", args=[trip_id]), {"corridor": "1"}).json()
        roles = [f["properties"]["role"] for f in geo["features"]]
        self.assertEqual(geo["type"], "FeatureCollection")
        self.assertIn("route", roles)
        self.assertIn("fuel_stop", roles)
        self.assertEqual(roles.count("corridor_station"), 4)

        detail = self.client.get(reverse("trip-detail", args=[trip_id]))
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["trip_id"], trip_id)

        page = self.client.get(reverse("trip-map", args=[trip_id]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "leaflet")

        health = self.client.get(reverse("health")).json()
        self.assertEqual(health["stations_indexed"], 5)

    def test_links_rebuild_plan_on_an_instance_that_never_saw_it(self):
        """Serverless instances have separate temporary databases; links carry enough to re-plan."""
        body = self.client.get(self.url, {"start": START, "finish": FINISH}).json()
        TripPlan.objects.all().delete()
        for key in ("html_url", "geojson_url", "json_url"):
            res = self.client.get(body["map"][key].replace("http://testserver", ""))
            self.assertEqual(res.status_code, 200, key)
        self.assertEqual(self.session.get.call_count, 1)  # route came from cache: still one external call

        missing = reverse("trip-map", args=["00000000-0000-0000-0000-000000000000"])
        self.assertEqual(self.client.get(missing).status_code, 404)

    def test_openapi_schema_and_home_page(self):
        self.assertEqual(self.client.get(reverse("api-schema")).status_code, 200)
        self.assertEqual(self.client.get(reverse("home")).status_code, 200)
