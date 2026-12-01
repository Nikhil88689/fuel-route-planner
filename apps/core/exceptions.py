"""
Domain exceptions and a DRF exception handler that renders every error in one envelope:

    {"error": {"code": "location_not_found", "message": "...", "details": {...}}}
"""

from __future__ import annotations

from typing import Any

from rest_framework import status
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.views import exception_handler


class DomainError(APIException):
    status_code = status.HTTP_400_BAD_REQUEST
    default_code = "bad_request"
    default_detail = "The request could not be processed."

    def __init__(self, message: str | None = None, *, details: dict[str, Any] | None = None):
        super().__init__(detail=message or self.default_detail, code=self.default_code)
        self.details = details or {}


class LocationNotFound(DomainError):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    default_code = "location_not_found"
    default_detail = "The location could not be found."


class LocationOutsideUSA(DomainError):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    default_code = "location_outside_usa"
    default_detail = "Both start and finish must be inside the USA."


class RouteNotFound(DomainError):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    default_code = "route_not_found"
    default_detail = "No drivable route exists between these locations."


class FuelPlanInfeasible(DomainError):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    default_code = "fuel_plan_infeasible"
    default_detail = "The trip cannot be completed with the available fuel stations."


class UpstreamServiceError(DomainError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_code = "upstream_unavailable"
    default_detail = "An upstream map/routing service is temporarily unavailable."


class StationDataMissing(DomainError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_code = "station_data_missing"
    default_detail = "Fuel station data has not been loaded. Run `python manage.py load_fuel_stations`."


def api_exception_handler(exc, context):
    response = exception_handler(exc, context)
    if response is None:
        return None

    if isinstance(exc, DomainError):
        payload = {"code": exc.default_code, "message": str(exc.detail)}
        if exc.details:
            payload["details"] = exc.details
    elif isinstance(exc, ValidationError):
        payload = {"code": "invalid_request", "message": "Request validation failed.", "details": response.data}
    else:
        detail = response.data.get("detail", response.data) if isinstance(response.data, dict) else response.data
        payload = {"code": getattr(exc, "default_code", "error"), "message": str(detail)}

    response.data = {"error": payload}
    return response
