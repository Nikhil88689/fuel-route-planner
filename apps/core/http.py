"""
Shared HTTP client for third-party APIs.

* One pooled ``requests.Session`` per process (keep-alive => lower latency).
* Automatic retries with back-off for transient upstream failures.
* Every outbound request is counted in a context-local tracker so each API response can
  report exactly how many external calls it needed (``meta.external_api_calls``).
"""

from __future__ import annotations

import contextvars
import logging
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import lru_cache

import requests
from django.conf import settings
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)


@dataclass
class ExternalCallTracker:
    calls: list[dict] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.calls)


_tracker: contextvars.ContextVar[ExternalCallTracker | None] = contextvars.ContextVar("external_calls", default=None)


@contextmanager
def track_external_calls():
    tracker = ExternalCallTracker()
    token = _tracker.set(tracker)
    try:
        yield tracker
    finally:
        _tracker.reset(token)


@lru_cache(maxsize=1)
def get_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=2,
        connect=2,
        read=1,
        backoff_factor=0.4,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
        respect_retry_after_header=True,
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=10, pool_maxsize=20)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update({"User-Agent": settings.EXTERNAL_HTTP_USER_AGENT, "Accept": "application/json"})
    return session


def external_get(url: str, *, service: str, params: dict | None = None) -> requests.Response:
    """GET an external API, recording the call and its latency."""
    started = time.perf_counter()
    try:
        response = get_session().get(url, params=params, timeout=settings.EXTERNAL_HTTP_TIMEOUT_SECONDS)
    finally:
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        tracker = _tracker.get()
        if tracker is not None:
            tracker.calls.append({"service": service, "elapsed_ms": elapsed_ms})
        logger.info("external call service=%s elapsed_ms=%s", service, elapsed_ms)
    return response
