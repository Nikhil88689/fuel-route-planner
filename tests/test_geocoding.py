from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase

from apps.core.exceptions import LocationNotFound, LocationOutsideUSA
from apps.core.http import track_external_calls
from apps.geocoding.gazetteer import get_gazetteer
from apps.geocoding.normalize import normalize_state, place_key
from apps.geocoding.service import geocode, parse_city_state


class NormalizeTests(SimpleTestCase):
    def test_place_key_variants(self):
        self.assertEqual(place_key("St. Louis"), place_key("Saint Louis"))
        self.assertEqual(place_key("Mc Calla"), place_key("McCalla"))
        self.assertEqual(place_key("Sault Ste. Marie"), place_key("Sault Sainte Marie"))
        self.assertEqual(place_key("FT WORTH"), "fortworth")

    def test_normalize_state(self):
        self.assertEqual(normalize_state("tx"), "TX")
        self.assertEqual(normalize_state("New York"), "NY")
        self.assertIsNone(normalize_state("Ontario"))


class ParseTests(SimpleTestCase):
    def test_city_state_forms(self):
        self.assertEqual(parse_city_state("Dallas, TX").city, "Dallas")
        self.assertEqual(parse_city_state("Dallas TX").state, "TX")
        self.assertEqual(parse_city_state("Salt Lake City, Utah").state, "UT")
        self.assertEqual(parse_city_state("Albany New York").city, "Albany")
        parsed = parse_city_state("350 5th Ave, New York, NY 10118, USA")
        self.assertEqual(
            (parsed.city, parsed.state, parsed.has_street, parsed.zip_code), ("New York", "NY", True, "10118")
        )
        self.assertIsNone(parse_city_state("Toronto, Ontario"))


class GazetteerTests(SimpleTestCase):
    def test_resolves_major_and_tricky_names(self):
        gaz = get_gazetteer()
        for city, state in [
            ("Oklahoma City", "OK"),
            ("Nashville", "TN"),
            ("Indianapolis", "IN"),
            ("East St. Louis", "IL"),
            ("Boise", "ID"),
            ("Lexington", "KY"),
            ("New York", "NY"),
        ]:
            self.assertIsNotNone(gaz.lookup(city, state), f"{city}, {state}")
        self.assertIsNotNone(gaz.lookup_zip("10001"))


class GeocodeTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_offline_inputs_make_no_external_calls(self):
        with track_external_calls() as tracker:
            self.assertEqual(geocode("Oklahoma City, OK").source, "gazetteer")
            self.assertEqual(geocode("chicago il").source, "gazetteer")
            self.assertEqual(geocode("90210").source, "zip_code")
            loc = geocode("39.7392, -104.9903")
        self.assertEqual(tracker.count, 0)
        self.assertEqual(loc.source, "coordinates")
        self.assertAlmostEqual(loc.latitude, 39.7392)

    def test_coordinates_outside_usa_rejected(self):
        with self.assertRaises(LocationOutsideUSA):
            geocode("51.5074,-0.1278")

    def test_empty_rejected(self):
        with self.assertRaises(LocationNotFound):
            geocode("   ")

    @mock.patch("apps.geocoding.nominatim.external_get")
    def test_street_address_uses_nominatim_and_is_cached(self, external_get):
        external_get.return_value = mock.Mock(
            status_code=200,
            json=lambda: [
                {
                    "lat": "40.7484",
                    "lon": "-73.9857",
                    "display_name": "Empire State Building",
                    "address": {"country_code": "us"},
                }
            ],
        )
        first = geocode("350 5th Ave, New York, NY")
        second = geocode("350 5th Ave, New York, NY")
        self.assertEqual(first.source, "nominatim")
        self.assertEqual(first, second)
        self.assertEqual(external_get.call_count, 1)

    @mock.patch("apps.geocoding.nominatim.external_get")
    def test_foreign_place_is_rejected_not_matched_to_a_us_lookalike(self, external_get):
        external_get.return_value = mock.Mock(
            status_code=200,
            json=lambda: [
                {
                    "lat": "43.65",
                    "lon": "-79.38",
                    "display_name": "Toronto, Ontario, Canada",
                    "address": {"country_code": "ca"},
                }
            ],
        )
        with self.assertRaises(LocationOutsideUSA):
            geocode("Toronto, ON")
        self.assertNotIn("countrycodes", external_get.call_args.kwargs["params"])

    @mock.patch("apps.geocoding.nominatim.external_get")
    def test_unknown_place_raises_not_found(self, external_get):
        external_get.return_value = mock.Mock(status_code=200, json=lambda: [])
        with self.assertRaises(LocationNotFound):
            geocode("Qwertyuiop Zxcvb")
