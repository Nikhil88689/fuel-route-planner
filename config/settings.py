"""
Django settings for the Fuel Route Planner project.

Every value that may differ between environments is read from an environment
variable with a sensible default, so the project runs out of the box with
``python manage.py runserver`` and is still production-configurable.
"""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"


def env(name: str, default: str | None = None) -> str | None:
    return os.environ.get(name, default)


def env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


def env_float(name: str, default: float) -> float:
    return float(os.environ.get(name, default))


# --------------------------------------------------------------------------------------
# Core
# --------------------------------------------------------------------------------------
# Vercel serverless: read-only filesystem except /tmp, HTTPS terminated by the platform.
ON_VERCEL = bool(os.environ.get("VERCEL"))

SECRET_KEY = env("DJANGO_SECRET_KEY", "django-insecure-dev-only-change-me-in-production")
DEBUG = env_bool("DJANGO_DEBUG", not ON_VERCEL)
ALLOWED_HOSTS = env_list(
    "DJANGO_ALLOWED_HOSTS", ".vercel.app,localhost" if ON_VERCEL else "localhost,127.0.0.1,0.0.0.0,testserver"
)
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS", "https://*.vercel.app" if ON_VERCEL else "")

# Create the schema and import the stations when the process starts (needed where the
# database lives in ephemeral storage, e.g. /tmp on Vercel). Takes ~3 s, fully offline.
AUTO_BOOTSTRAP_DATABASE = env_bool("AUTO_BOOTSTRAP_DATABASE", ON_VERCEL)

# Django's default ("same-origin") strips the Referer from cross-site requests, and the
# OpenStreetMap tile servers block requests without one. Send just our origin instead.
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"

if ON_VERCEL:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    WHITENOISE_USE_FINDERS = True  # serve admin/DRF static files without a collectstatic step

# Enable when served behind HTTPS (kept opt-in so `docker compose up` works on plain http://localhost).
if env_bool("DJANGO_SECURE_SSL", False):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 60 * 60 * 24 * 30
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Third party
    "rest_framework",
    "drf_spectacular",
    # Local
    "apps.core",
    "apps.geocoding",
    "apps.stations",
    "apps.planner",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.core.middleware.ServerTimingMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": env("SQLITE_PATH", "/tmp/db.sqlite3" if ON_VERCEL else str(BASE_DIR / "db.sqlite3")),
    }
}

# Local-memory cache by default (zero setup). Point CACHE_URL at Redis in production
# so route / geocode results are shared between worker processes.
_cache_url = env("CACHE_URL")
if _cache_url:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": _cache_url}}
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "fuel-route-planner",
            "OPTIONS": {"MAX_ENTRIES": 5000},
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --------------------------------------------------------------------------------------
# Django REST framework / OpenAPI
# --------------------------------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
        "rest_framework.renderers.BrowsableAPIRenderer",
    ],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "apps.core.exceptions.api_exception_handler",
    "DEFAULT_THROTTLE_CLASSES": ["rest_framework.throttling.AnonRateThrottle"],
    "DEFAULT_THROTTLE_RATES": {"anon": env("API_THROTTLE_RATE", "120/min")},
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "UNAUTHENTICATED_USER": None,
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Fuel Route Planner API",
    "DESCRIPTION": (
        "Plan a driving route between two US locations and get the most cost-effective "
        "fuel stops along the way for a vehicle with a 500 mile range at 10 MPG."
    ),
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
}

# --------------------------------------------------------------------------------------
# Domain settings
# --------------------------------------------------------------------------------------
FUEL_PRICES_CSV = DATA_DIR / "fuel-prices-for-be-assessment.csv"
GAZETTEER_PLACES_FILE = DATA_DIR / "us_places.csv.gz"
GAZETTEER_ZIP_FILE = DATA_DIR / "us_zip_codes.csv.gz"
STATION_GEOCODE_OVERRIDES_FILE = DATA_DIR / "station_city_overrides.csv"

VEHICLE_MAX_RANGE_MILES = env_float("VEHICLE_MAX_RANGE_MILES", 500.0)
VEHICLE_MILES_PER_GALLON = env_float("VEHICLE_MILES_PER_GALLON", 10.0)

# "balanced" strategy: each extra stop is treated as costing this many dollars (time, detour,
# wear), which removes "micro stops" for well under 1% extra fuel cost. 0 = pure cheapest.
FUEL_STOP_OVERHEAD_USD = env_float("FUEL_STOP_OVERHEAD_USD", 15.0)

# How far (miles) a station may be from the route line to count as "on the route".
DEFAULT_CORRIDOR_MILES = env_float("DEFAULT_CORRIDOR_MILES", 10.0)
MAX_CORRIDOR_MILES = env_float("MAX_CORRIDOR_MILES", 50.0)

# Free routing provider: public OSRM server (no API key needed). Self-host OSRM and
# point this variable at it for production traffic.
OSRM_BASE_URL = env("OSRM_BASE_URL", "https://router.project-osrm.org")
# Free geocoder, used only for inputs the offline US gazetteer cannot resolve.
NOMINATIM_BASE_URL = env("NOMINATIM_BASE_URL", "https://nominatim.openstreetmap.org")
EXTERNAL_HTTP_TIMEOUT_SECONDS = env_float("EXTERNAL_HTTP_TIMEOUT_SECONDS", 20.0)
EXTERNAL_HTTP_USER_AGENT = env("EXTERNAL_HTTP_USER_AGENT", "fuel-route-planner/1.0 (Django assessment project)")

ROUTE_CACHE_TTL_SECONDS = int(env_float("ROUTE_CACHE_TTL_SECONDS", 60 * 60 * 24))
GEOCODE_CACHE_TTL_SECONDS = int(env_float("GEOCODE_CACHE_TTL_SECONDS", 60 * 60 * 24 * 30))
PLAN_CACHE_TTL_SECONDS = int(env_float("PLAN_CACHE_TTL_SECONDS", 60 * 60 * 6))

# --------------------------------------------------------------------------------------
# Logging
# --------------------------------------------------------------------------------------
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"simple": {"format": "%(asctime)s %(levelname)s [%(name)s] %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "simple"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO")},
    "loggers": {"django.server": {"level": "INFO"}},
}
