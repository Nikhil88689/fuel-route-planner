from django.contrib import admin

from .models import TripPlan


@admin.register(TripPlan)
class TripPlanAdmin(admin.ModelAdmin):
    list_display = ("start_query", "finish_query", "distance_miles", "total_fuel_cost", "created_at")
    search_fields = ("start_query", "finish_query")
    readonly_fields = ("id", "request_fingerprint", "created_at")
    exclude = ("corridor_stations",)
