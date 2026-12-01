"""
Request validation + response schemas.

The response serializers document the payload for OpenAPI/Swagger; at runtime the planner
returns plain dicts for speed (no per-field serializer overhead on large geometries).
"""

from django.conf import settings
from rest_framework import serializers


class RoutePlanRequestSerializer(serializers.Serializer):
    start = serializers.CharField(
        max_length=255,
        help_text="Start location in the USA: 'City, ST', ZIP code, street address, or 'lat,lon'.",
    )
    finish = serializers.CharField(max_length=255, help_text="Finish location in the USA (same formats as start).")
    start_fuel_percent = serializers.FloatField(
        required=False,
        default=100.0,
        min_value=0.0,
        max_value=100.0,
        help_text="How full the tank is at departure (0-100). Default: 100 (full tank).",
    )
    corridor_miles = serializers.FloatField(
        required=False,
        default=settings.DEFAULT_CORRIDOR_MILES,
        min_value=1.0,
        max_value=settings.MAX_CORRIDOR_MILES,
        help_text="Maximum distance (miles) between a station and the route for it to be considered.",
    )

    strategy = serializers.ChoiceField(
        choices=["balanced", "cheapest"],
        required=False,
        default="balanced",
        help_text="'balanced' (default): cheapest fuel without pointless micro-stops. "
        "'cheapest': absolute minimum fuel spend regardless of number of stops.",
    )

    def validate(self, attrs):
        if " ".join(attrs["start"].lower().split()) == " ".join(attrs["finish"].lower().split()):
            raise serializers.ValidationError({"finish": "Finish must be different from start."})
        return attrs


# ---------------------------------------------------------------- response (docs only)
class LocationSerializer(serializers.Serializer):
    query = serializers.CharField()
    name = serializers.CharField()
    latitude = serializers.FloatField()
    longitude = serializers.FloatField()
    source = serializers.ChoiceField(choices=["coordinates", "zip_code", "gazetteer", "nominatim"])


class GeometrySerializer(serializers.Serializer):
    type = serializers.CharField(default="LineString")
    coordinates = serializers.ListField(child=serializers.ListField(child=serializers.FloatField()))


class RouteSerializer(serializers.Serializer):
    distance_miles = serializers.FloatField()
    duration_hours = serializers.FloatField()
    duration_text = serializers.CharField()
    provider = serializers.CharField()
    polyline = serializers.CharField(help_text="Google encoded polyline (precision 5) of the route.")
    geometry = GeometrySerializer(help_text="GeoJSON LineString ([lon, lat] pairs).")


class VehicleSerializer(serializers.Serializer):
    max_range_miles = serializers.FloatField()
    miles_per_gallon = serializers.FloatField()
    tank_capacity_gallons = serializers.FloatField()
    starting_fuel_gallons = serializers.FloatField()


class FuelSummarySerializer(serializers.Serializer):
    total_fuel_cost = serializers.FloatField(help_text="Total money spent on fuel for the trip (USD).")
    currency = serializers.CharField()
    strategy = serializers.CharField()
    number_of_stops = serializers.IntegerField()
    total_gallons_purchased = serializers.FloatField()
    total_gallons_consumed = serializers.FloatField()
    average_price_paid = serializers.FloatField(allow_null=True)
    stations_considered = serializers.IntegerField()
    corridor_price_min = serializers.FloatField(allow_null=True)
    corridor_price_avg = serializers.FloatField(allow_null=True)
    corridor_price_max = serializers.FloatField(allow_null=True)
    cheapest_possible_cost = serializers.FloatField(help_text="Fuel cost of the 'cheapest' strategy.")
    cheapest_possible_stops = serializers.IntegerField()
    price_unaware_cost = serializers.FloatField(help_text="Cost when refuelling wherever the tank runs low.")
    estimated_savings = serializers.FloatField()


class StationSerializer(serializers.Serializer):
    opis_id = serializers.IntegerField()
    name = serializers.CharField()
    address = serializers.CharField()
    city = serializers.CharField()
    state = serializers.CharField()
    latitude = serializers.FloatField()
    longitude = serializers.FloatField()


class FuelStopSerializer(serializers.Serializer):
    stop_number = serializers.IntegerField()
    station = StationSerializer()
    price_per_gallon = serializers.FloatField()
    route_mile = serializers.FloatField()
    distance_from_route_miles = serializers.FloatField()
    gallons_purchased = serializers.FloatField()
    cost = serializers.FloatField()
    fuel_on_arrival_gallons = serializers.FloatField()
    fuel_on_departure_gallons = serializers.FloatField()


class MapLinksSerializer(serializers.Serializer):
    html_url = serializers.URLField(help_text="Interactive Leaflet map of the route and fuel stops.")
    geojson_url = serializers.URLField(help_text="GeoJSON FeatureCollection (route + stops).")
    json_url = serializers.URLField(help_text="This plan as JSON.")


class MetaSerializer(serializers.Serializer):
    cached = serializers.BooleanField()
    external_api_calls = serializers.IntegerField()
    external_calls = serializers.ListField(child=serializers.DictField())
    compute_time_ms = serializers.FloatField()
    created_at = serializers.DateTimeField()


class RoutePlanResponseSerializer(serializers.Serializer):
    trip_id = serializers.UUIDField()
    start = LocationSerializer()
    finish = LocationSerializer()
    route = RouteSerializer()
    vehicle = VehicleSerializer()
    fuel_summary = FuelSummarySerializer()
    fuel_stops = FuelStopSerializer(many=True)
    map = MapLinksSerializer()
    assumptions = serializers.ListField(child=serializers.CharField())
    meta = MetaSerializer()


class ErrorSerializer(serializers.Serializer):
    error = serializers.DictField()
