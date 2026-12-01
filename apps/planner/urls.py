from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("trips/<uuid:trip_id>/map/", views.trip_map, name="trip-map"),
    path("api/v1/route-plan/", views.RoutePlanView.as_view(), name="route-plan"),
    path("api/v1/trips/<uuid:trip_id>/", views.TripPlanDetailView.as_view(), name="trip-detail"),
    path("api/v1/trips/<uuid:trip_id>/geojson/", views.TripPlanGeoJSONView.as_view(), name="trip-geojson"),
    path("api/v1/health/", views.HealthView.as_view(), name="health"),
]
