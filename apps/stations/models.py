from django.db import models


class FuelStation(models.Model):
    """A truck stop from the OPIS price file, geocoded to the centroid of its city."""

    class GeocodeSource(models.TextChoices):
        GAZETTEER = "gazetteer", "US Census gazetteer"
        OVERRIDE = "override", "Curated override (data/station_city_overrides.csv)"
        UNRESOLVED = "unresolved", "Unresolved"

    opis_id = models.PositiveIntegerField(unique=True, help_text="OPIS Truckstop ID")
    name = models.CharField(max_length=200)
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=2)
    rack_id = models.PositiveIntegerField(null=True, blank=True)
    retail_price = models.DecimalField(
        max_digits=9, decimal_places=6, help_text="Lowest retail price listed for this station (USD/gal)"
    )
    price_listings = models.PositiveSmallIntegerField(
        default=1, help_text="How many price rows the source file had for this station"
    )
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    geocode_source = models.CharField(max_length=16, choices=GeocodeSource.choices, default=GeocodeSource.UNRESOLVED)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["retail_price"]
        indexes = [
            models.Index(fields=["state", "city"]),
            models.Index(fields=["geocode_source"]),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.city}, {self.state}) ${self.retail_price:.3f}"
