import numpy as np
from django.test import SimpleTestCase

from apps.core.geo import (
    chord_to_miles,
    cumulative_distance_miles,
    decode_polyline,
    densify,
    encode_polyline,
    haversine_miles,
    is_within_usa,
    miles_to_chord,
    segment_lengths_miles,
    simplify,
)


class GeoTests(SimpleTestCase):
    def test_haversine_new_york_to_los_angeles(self):
        self.assertAlmostEqual(float(haversine_miles(40.7128, -74.0060, 34.0522, -118.2437)), 2445.6, delta=2)

    def test_polyline_matches_google_reference_example(self):
        points = [(38.5, -120.2), (40.7, -120.95), (43.252, -126.453)]
        self.assertEqual(encode_polyline(points), "_p~iF~ps|U_ulLnnqC_mqNvxq`@")
        np.testing.assert_allclose(decode_polyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@"), points)

    def test_polyline6_round_trip(self):
        points = np.array([(35.123456, -97.654321), (35.2, -97.1), (36.0, -96.0)])
        np.testing.assert_allclose(decode_polyline(encode_polyline(points, 6), 6), points, atol=1e-6)

    def test_densify_limits_segment_length_and_preserves_total(self):
        coords = np.array([(35.0, -100.0), (35.0, -95.0), (36.0, -95.0)])
        dense = densify(coords, 0.5)
        self.assertLessEqual(segment_lengths_miles(dense).max(), 0.5 + 1e-6)
        self.assertAlmostEqual(cumulative_distance_miles(dense)[-1], cumulative_distance_miles(coords)[-1], delta=0.5)
        np.testing.assert_allclose(dense[0], coords[0])
        np.testing.assert_allclose(dense[-1], coords[-1])

    def test_simplify_removes_collinear_points_but_keeps_corners(self):
        coords = np.array([(0, 0), (0, 1), (0, 2), (0, 3), (1, 3), (2, 3)], dtype=float)
        np.testing.assert_allclose(simplify(coords, 0.01), [(0, 0), (0, 3), (2, 3)])

    def test_chord_round_trip(self):
        self.assertAlmostEqual(float(chord_to_miles(miles_to_chord(12.5))), 12.5, places=6)

    def test_usa_bounds(self):
        self.assertTrue(is_within_usa(39.74, -104.99))  # Denver
        self.assertTrue(is_within_usa(61.22, -149.90))  # Anchorage
        self.assertFalse(is_within_usa(51.50, -0.12))  # London
        self.assertFalse(is_within_usa(19.43, -99.13))  # Mexico City
