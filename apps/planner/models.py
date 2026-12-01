import uuid

from django.db import models


class TripPlan(models.Model):
    """
    A computed trip plan. Persisting plans gives every result a shareable map URL, and lets
    identical requests be answered from the database with zero external API calls.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    start_query = models.CharField(max_length=255)
    finish_query = models.CharField(max_length=255)
    request_fingerprint = models.CharField(max_length=64, db_index=True)
    distance_miles = models.FloatField()
    total_fuel_cost = models.DecimalField(max_digits=10, decimal_places=2)
    result = models.JSONField()
    corridor_stations = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.start_query} -> {self.finish_query} (${self.total_fuel_cost})"
