
from django.db import models


class FuelStation(models.Model):
    opis_id = models.IntegerField(db_index=True)

    name = models.CharField(max_length=255)
    address = models.CharField(max_length=500)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=2, db_index=True)

    rack_id = models.IntegerField(null=True, blank=True)

    price_per_gallon = models.DecimalField(
        max_digits=8,
        decimal_places=5,
    )

    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(
                fields=["state", "price_per_gallon"],
                name="station_state_price_idx",
            ),
            models.Index(
                fields=["state", "latitude", "longitude"],
                name="station_state_coords_idx",
            ),
            models.Index(
                fields=["latitude", "longitude"],
                name="station_coords_idx",
            ),
        ]

    def __str__(self):
        return f"{self.name} - {self.city}, {self.state}"
