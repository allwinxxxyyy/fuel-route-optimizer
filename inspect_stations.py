
import os
import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from stations.models import FuelStation

searches = [
    ("WOODSHED", "Big Cabin", "OK"),
    ("KWIK TRIP", "Tomah", "WI"),
    ("PILOT", "Gila Bend", "AZ"),
]

for name, city, state in searches:
    print(f"\n--- {name} | {city}, {state} ---")

    stations = FuelStation.objects.filter(
        name__icontains=name,
        city__iexact=city,
        state__iexact=state,
    )

    if not stations.exists():
        print("No matching database record.")
        continue

    for station in stations:
        print("DATABASE RECORD:")
        for field, value in station.__dict__.items():
            if not field.startswith("_"):
                print(f"{field}: {value}")

        print("-" * 50)
