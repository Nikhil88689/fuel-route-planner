"""
Build the compact offline gazetteer files in ``data/`` from US Census Gazetteer files.

    python manage.py build_gazetteer                 # downloads the Census files
    python manage.py build_gazetteer --source-dir /path/with/unzipped/txt/files

The generated files are committed to the repository, so this command is only needed to
refresh the data; it is documented here for reproducibility.
"""

from __future__ import annotations

import csv
import gzip
import io
import re
import tempfile
import zipfile
from pathlib import Path

import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.geocoding.normalize import US_STATES, place_key

CENSUS_URL = "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/{year}_Gazetteer/{year}_Gaz_{kind}_national.zip"

# Legal/statistical area descriptors appended to Census names ("Oklahoma City city").
_DESCRIPTOR = re.compile(
    r"\s+(city and borough|consolidated government|metropolitan government|metro government|"
    r"unified government|urban county|charter township|city|town|township|village|borough|CDP|"
    r"municipality|plantation|comunidad|zona urbana|gore|grant|location|purchase|reservation|"
    r"precinct|district|corporation)$",
    re.IGNORECASE,
)
# County subdivisions that are statistical areas, not towns people refer to.
_SKIP_COUSUB = re.compile(r"\s(CCD|UT|unorganized territory)$|^District \d+|^Precinct \d+", re.IGNORECASE)


def clean_name(raw: str) -> str:
    name = re.sub(r"\(.*?\)", "", raw).strip()
    return _DESCRIPTOR.sub("", name).strip()


class Command(BaseCommand):
    help = "Build data/us_places.csv.gz and data/us_zip_codes.csv.gz from US Census Gazetteer files."

    def add_arguments(self, parser):
        parser.add_argument("--year", default="2024")
        parser.add_argument("--source-dir", type=Path, help="Directory with already-unzipped Census .txt files")

    def handle(self, *args, year: str, source_dir: Path | None, **options):
        with tempfile.TemporaryDirectory() as tmp:
            src = source_dir or Path(tmp)
            if source_dir is None:
                for kind in ("place", "cousubs", "zcta"):
                    self._download(CENSUS_URL.format(year=year, kind=kind), src)

            places = self._read(src / f"{year}_Gaz_place_national.txt")
            cousubs = self._read(src / f"{year}_Gaz_cousubs_national.txt")
            zctas = self._read(src / f"{year}_Gaz_zcta_national.txt")

        rows = self._build_place_rows(places, cousubs)
        out = settings.GAZETTEER_PLACES_FILE
        with gzip.open(out, "wt", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["state", "key", "name", "lat", "lon", "area", "alias"])
            writer.writerows(rows)
        self.stdout.write(self.style.SUCCESS(f"Wrote {len(rows):,} place keys -> {out}"))

        zip_out = settings.GAZETTEER_ZIP_FILE
        with gzip.open(zip_out, "wt", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["zip", "lat", "lon"])
            for row in sorted(zctas, key=lambda r: r["GEOID"]):
                writer.writerow([row["GEOID"], f"{float(row['INTPTLAT']):.5f}", f"{float(row['INTPTLONG']):.5f}"])
        self.stdout.write(self.style.SUCCESS(f"Wrote {len(zctas):,} ZIP codes -> {zip_out}"))

    # ----------------------------------------------------------------------------------
    def _download(self, url: str, dest: Path) -> None:
        self.stdout.write(f"Downloading {url}")
        resp = requests.get(url, timeout=120)
        if resp.status_code != 200:
            raise CommandError(f"Download failed ({resp.status_code}): {url}")
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            zf.extractall(dest)

    @staticmethod
    def _read(path: Path) -> list[dict[str, str]]:
        if not path.exists():
            raise CommandError(f"Missing Census file: {path}")
        with open(path, encoding="latin-1", newline="") as fh:
            reader = csv.reader(fh, delimiter="\t")
            header = [h.strip() for h in next(reader)]
            return [dict(zip(header, (c.strip() for c in row), strict=False)) for row in reader if row]

    @staticmethod
    def _build_place_rows(places, cousubs) -> list[list]:
        """
        Produce one row per (state, key), best candidate first. Priority:
        exact name > alias, incorporated place > CDP > county subdivision, larger land area.
        Aliases cover "Boise City" -> "Boise" and "Nashville-Davidson" -> "Nashville".
        """
        candidates: dict[tuple[str, str], tuple] = {}

        def add(state, name, lat, lon, area, alias_level, source_rank):
            key = place_key(name)
            if not key:
                return
            rank = (alias_level, source_rank, -area)
            current = candidates.get((state, key))
            if current is None or rank < current[0]:
                candidates[(state, key)] = (rank, name, lat, lon, area, alias_level)

        for source_rank_base, records, is_cousub in ((0, places, False), (2, cousubs, True)):
            for rec in records:
                state = rec["USPS"]
                if state not in US_STATES:
                    continue
                if is_cousub and _SKIP_COUSUB.search(rec["NAME"]):
                    continue
                name = clean_name(rec["NAME"])
                if not name:
                    continue
                lat, lon = float(rec["INTPTLAT"]), float(rec["INTPTLONG"])
                area = float(rec["ALAND_SQMI"])
                source_rank = source_rank_base + (0 if rec.get("FUNCSTAT", "A") == "A" else 1)
                add(state, name, lat, lon, area, 0, source_rank)
                if "-" in name:
                    add(state, name.split("-")[0].strip(), lat, lon, area, 1, source_rank)
                if name.lower().endswith(" city") and len(name) > 5:
                    add(state, name[:-5].strip(), lat, lon, area, 1, source_rank)

        rows = [
            [state, key, name, f"{lat:.5f}", f"{lon:.5f}", f"{area:.2f}", alias]
            for (state, key), (_rank, name, lat, lon, area, alias) in candidates.items()
        ]
        rows.sort(key=lambda r: (r[0], r[1]))
        return rows
