from __future__ import annotations

from urllib.parse import urlencode

from django.conf import settings
from django.db import connection
from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework.exceptions import APIException
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.stations.index import get_station_index

from .models import TripPlan
from .serializers import ErrorSerializer, RoutePlanRequestSerializer, RoutePlanResponseSerializer
from .services.planner import PlanOptions, plan_trip

ERROR_RESPONSES = {
    400: OpenApiResponse(ErrorSerializer, description="Invalid request parameters"),
    422: OpenApiResponse(ErrorSerializer, description="Location not found / outside USA / no route / no fuel in range"),
    429: OpenApiResponse(ErrorSerializer, description="Rate limit exceeded"),
    503: OpenApiResponse(ErrorSerializer, description="Upstream routing/geocoding service unavailable"),
}


def trip_query(trip: TripPlan) -> str:
    """Query string that lets any server instance rebuild this plan (see :func:`resolve_trip`)."""
    params = trip.result.get("request") or {"start": trip.start_query, "finish": trip.finish_query}
    return urlencode(params)


def trip_links(request, trip: TripPlan) -> dict:
    query = trip_query(trip)
    return {
        "html_url": request.build_absolute_uri(reverse("trip-map", args=[trip.pk])) + "?" + query,
        "geojson_url": request.build_absolute_uri(reverse("trip-geojson", args=[trip.pk])) + "?" + query,
        "json_url": request.build_absolute_uri(reverse("trip-detail", args=[trip.pk])) + "?" + query,
    }


def resolve_trip(request, trip_id) -> TripPlan:
    """
    Load a stored plan. On serverless hosts (e.g. Vercel) each instance has its own temporary
    database, so a link may reach an instance that never saw the trip: in that case the plan
    is rebuilt from the parameters carried in the link (routes are cached, prices are static).
    """
    trip = TripPlan.objects.filter(pk=trip_id).first()
    if trip is not None:
        return trip
    serializer = RoutePlanRequestSerializer(data=request.GET)
    if not serializer.is_valid():
        raise Http404("Trip plan not found.")
    params = serializer.validated_data
    try:
        return plan_trip(
            params["start"],
            params["finish"],
            PlanOptions(
                start_fuel_percent=params["start_fuel_percent"],
                corridor_miles=params["corridor_miles"],
                strategy=params["strategy"],
            ),
        ).trip
    except APIException as exc:
        raise Http404("Trip plan not found.") from exc


def render_trip(
    request: Request, trip: TripPlan, *, cached: bool, external_calls: list[dict], compute_ms: float
) -> dict:
    result = trip.result
    return {
        "trip_id": str(trip.pk),
        "start": result["start"],
        "finish": result["finish"],
        "route": result["route"],
        "vehicle": result["vehicle"],
        "fuel_summary": result["fuel_summary"],
        "fuel_stops": result["fuel_stops"],
        "map": trip_links(request, trip),
        "assumptions": result["assumptions"],
        "meta": {
            "cached": cached,
            "external_api_calls": len(external_calls),
            "external_calls": external_calls,
            "compute_time_ms": compute_ms,
            "created_at": trip.created_at.isoformat(),
        },
    }


class RoutePlanView(APIView):
    """Plan a route between two US locations with cost-optimal fuel stops."""

    def _handle(self, request: Request, data) -> Response:
        serializer = RoutePlanRequestSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        params = serializer.validated_data
        outcome = plan_trip(
            params["start"],
            params["finish"],
            PlanOptions(
                start_fuel_percent=params["start_fuel_percent"],
                corridor_miles=params["corridor_miles"],
                strategy=params["strategy"],
            ),
        )
        body = render_trip(
            request,
            outcome.trip,
            cached=outcome.cached,
            external_calls=outcome.external_calls_detail,
            compute_ms=outcome.compute_ms,
        )
        return Response(body, headers={"X-External-API-Calls": str(outcome.external_api_calls)})

    @extend_schema(
        operation_id="route_plan_create",
        summary="Plan a trip (JSON body)",
        request=RoutePlanRequestSerializer,
        responses={200: RoutePlanResponseSerializer, **ERROR_RESPONSES},
        examples=[
            OpenApiExample(
                "Cross-country",
                value={"start": "New York, NY", "finish": "Los Angeles, CA"},
                request_only=True,
            ),
            OpenApiExample(
                "Half tank, wider corridor",
                value={
                    "start": "Chicago, IL",
                    "finish": "Denver, CO",
                    "start_fuel_percent": 50,
                    "corridor_miles": 15,
                    "strategy": "cheapest",
                },
                request_only=True,
            ),
        ],
    )
    def post(self, request: Request) -> Response:
        return self._handle(request, request.data)

    @extend_schema(
        operation_id="route_plan_retrieve",
        summary="Plan a trip (query string)",
        parameters=[
            OpenApiParameter(
                "start", OpenApiTypes.STR, required=True, examples=[OpenApiExample("City", "New York, NY")]
            ),
            OpenApiParameter(
                "finish", OpenApiTypes.STR, required=True, examples=[OpenApiExample("City", "Los Angeles, CA")]
            ),
            OpenApiParameter("start_fuel_percent", OpenApiTypes.FLOAT, required=False),
            OpenApiParameter("corridor_miles", OpenApiTypes.FLOAT, required=False),
            OpenApiParameter("strategy", OpenApiTypes.STR, required=False, enum=["balanced", "cheapest"]),
        ],
        responses={200: RoutePlanResponseSerializer, **ERROR_RESPONSES},
    )
    def get(self, request: Request) -> Response:
        return self._handle(request, request.query_params)


class TripPlanDetailView(APIView):
    @extend_schema(summary="Retrieve a previously computed trip plan", responses={200: RoutePlanResponseSerializer})
    def get(self, request: Request, trip_id) -> Response:
        trip = resolve_trip(request, trip_id)
        return Response(render_trip(request, trip, cached=True, external_calls=[], compute_ms=0.0))


class TripPlanGeoJSONView(APIView):
    @extend_schema(
        summary="Trip plan as a GeoJSON FeatureCollection",
        parameters=[OpenApiParameter("corridor", OpenApiTypes.BOOL, description="Include every station considered")],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request: Request, trip_id) -> Response:
        trip = resolve_trip(request, trip_id)
        result = trip.result
        start, finish = result["start"], result["finish"]
        features = [
            {
                "type": "Feature",
                "geometry": result["route"]["geometry"],
                "properties": {
                    "role": "route",
                    "distance_miles": result["route"]["distance_miles"],
                    "duration_text": result["route"]["duration_text"],
                    "stroke": "#2563eb",
                    "stroke-width": 4,
                },
            },
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [start["longitude"], start["latitude"]]},
                "properties": {"role": "start", "name": start["name"], "marker-color": "#16a34a"},
            },
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [finish["longitude"], finish["latitude"]]},
                "properties": {"role": "finish", "name": finish["name"], "marker-color": "#dc2626"},
            },
        ]
        for stop in result["fuel_stops"]:
            st = stop["station"]
            features.append(
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [st["longitude"], st["latitude"]]},
                    "properties": {
                        "role": "fuel_stop",
                        "stop_number": stop["stop_number"],
                        "name": st["name"],
                        "city": st["city"],
                        "state": st["state"],
                        "price_per_gallon": stop["price_per_gallon"],
                        "gallons_purchased": stop["gallons_purchased"],
                        "cost": stop["cost"],
                        "route_mile": stop["route_mile"],
                        "marker-color": "#f59e0b",
                        "marker-symbol": "fuel",
                    },
                }
            )
        if request.query_params.get("corridor") in {"1", "true", "yes"}:
            for lat, lon, price, name, city, state, mile in trip.corridor_stations:
                features.append(
                    {
                        "type": "Feature",
                        "geometry": {"type": "Point", "coordinates": [lon, lat]},
                        "properties": {
                            "role": "corridor_station",
                            "name": name,
                            "city": city,
                            "state": state,
                            "price_per_gallon": price,
                            "route_mile": mile,
                        },
                    }
                )
        return Response(
            {"type": "FeatureCollection", "properties": {"fuel_summary": result["fuel_summary"]}, "features": features}
        )


class HealthView(APIView):
    throttle_classes: list = []

    @extend_schema(summary="Service health", responses={200: OpenApiTypes.OBJECT})
    def get(self, request: Request) -> Response:
        connection.ensure_connection()
        stations = len(get_station_index())
        return Response(
            {
                "status": "ok" if stations else "degraded",
                "stations_indexed": stations,
                "vehicle": {
                    "max_range_miles": settings.VEHICLE_MAX_RANGE_MILES,
                    "mpg": settings.VEHICLE_MILES_PER_GALLON,
                },
                "routing_provider": settings.OSRM_BASE_URL,
            }
        )


# ------------------------------------------------------------------------------ HTML pages
def home(request):
    return render(request, "planner/map.html", {"trip": None})


def trip_map(request, trip_id):
    trip = resolve_trip(request, trip_id)
    plan = {"trip_id": str(trip.pk), **trip.result, "map": trip_links(request, trip)}
    return render(request, "planner/map.html", {"trip": trip, "plan": plan, "corridor": trip.corridor_stations})
