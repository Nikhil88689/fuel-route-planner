"""Prepare the process at start-up so the first request is as fast as the rest."""

import logging
import time

from django.conf import settings

logger = logging.getLogger(__name__)


def bootstrap_database() -> None:
    """Create the schema and import stations into an empty (e.g. ephemeral /tmp) database."""
    import io

    from django.core.management import call_command

    started = time.perf_counter()
    call_command("migrate", interactive=False, verbosity=0)
    call_command("load_fuel_stations", if_empty=True, stdout=io.StringIO())
    logger.info("Database bootstrap finished in %.0f ms", (time.perf_counter() - started) * 1000)


def warm_up() -> None:
    from apps.geocoding.gazetteer import get_gazetteer
    from apps.stations.index import get_station_index

    started = time.perf_counter()
    try:
        if settings.AUTO_BOOTSTRAP_DATABASE:
            bootstrap_database()
        places = len(get_gazetteer())
        stations = len(get_station_index())
    except Exception:  # e.g. migrations not applied yet; indexes then load lazily on first use
        logger.warning("Warm-up skipped; indexes will load on first request.", exc_info=True)
        return
    logger.info(
        "Warm-up: %s gazetteer places, %s stations indexed in %.0f ms",
        places,
        stations,
        (time.perf_counter() - started) * 1000,
    )
