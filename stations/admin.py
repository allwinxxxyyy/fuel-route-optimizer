from django.contrib import admin
from .models import FuelStation


@admin.register(FuelStation)
class FuelStationAdmin(admin.ModelAdmin):

    list_display = (
        "opis_id",
        "name",
        "city",
        "state",
        "price_per_gallon",
        "latitude",
        "longitude",
    )

    list_filter = ("state",)

    search_fields = (
        "name",
        "city",
        "state",
    )

    ordering = ("price_per_gallon",)