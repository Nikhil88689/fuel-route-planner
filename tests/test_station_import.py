import tempfile
from decimal import Decimal
from pathlib import Path

import numpy as np
from django.test import TestCase

from apps.core.geo import cumulative_distance_miles, densify
from apps.stations.importer import import_stations
from apps.stations.index import StationIndex
from apps.stations.models import FuelStation

CSV = """OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price
1,PILOT #1,"I-40, EXIT 1",Amarillo,TX,100,3.299
1,PILOT TRAVEL CENTER #1,"I-40, EXIT 1",Amarillo,TX,101,3.199
2,LOVES #2,"I-35, EXIT 9",Oklahoma City,OK,200,3.059
3,PETRO CANADA,HWY 401,Toronto,ON,300,1.999
4,MYSTERY STOP,US-1,Nowhereville,TX,400,3.500
5,BROKEN ROW,US-1,Dallas,TX,500,not-a-price
"""


class StationImportTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.csv = Path(self.tmp.name) / "prices.csv"
        self.csv.write_text(CSV, encoding="utf-8")
        self.overrides = Path(self.tmp.name) / "overrides.csv"
        self.overrides.write_text("state,city,lat,lon,source\nTX,Nowhereville,33.0,-101.0,manual\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_import_dedupes_filters_and_geocodes(self):
        report = import_stations(self.csv, self.overrides)
        self.assertEqual(report.rows_read, 6)
        self.assertEqual(report.rows_skipped_non_us, 1)
        self.assertEqual(report.rows_invalid, 1)
        self.assertEqual(report.stations, 3)
        self.assertEqual(report.unresolved, 0)

        amarillo = FuelStation.objects.get(opis_id=1)
        self.assertEqual(amarillo.retail_price, Decimal("3.199"))  # lowest of the duplicate rows
        self.assertEqual(amarillo.price_listings, 2)
        self.assertEqual(amarillo.geocode_source, FuelStation.GeocodeSource.GAZETTEER)
        self.assertAlmostEqual(amarillo.latitude, 35.2, delta=0.2)
        self.assertEqual(FuelStation.objects.get(opis_id=4).geocode_source, FuelStation.GeocodeSource.OVERRIDE)

    def test_reimport_replaces_existing_rows(self):
        import_stations(self.csv, self.overrides)
        import_stations(self.csv, self.overrides)
        self.assertEqual(FuelStation.objects.count(), 3)

    def test_index_matches_stations_near_route(self):
        import_stations(self.csv, self.overrides)
        index = StationIndex.from_database()
        # Route Oklahoma City -> Amarillo along I-40 (approximated by a straight line).
        route = densify(np.array([(35.47, -97.52), (35.22, -101.83)]), 0.5)
        matched = index.match_route(route, cumulative_distance_miles(route), corridor_miles=10)
        names = {m.station.opis_id: m for m in matched}
        self.assertEqual(set(names), {1, 2})
        self.assertLess(names[2].route_mile, names[1].route_mile)
        self.assertLess(names[1].offset_miles, 10)
