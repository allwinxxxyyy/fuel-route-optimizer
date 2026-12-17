
import os
import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from stations.models import FuelStation

# Coordinates matched against the original CSV records.
verified_matches = {
    9: {
        "latitude": 44.0192074,
        "longitude": -90.5019484,
    },
    20: {
        "latitude": 32.9303784,
        "longitude": -112.6731472,
    },
}

for opis_id, coordinates in verified_matches.items():

    stations = FuelStation.objects.filter(opis_id=opis_id)

    if not stations.exists():
        print(f"OPIS ID {opis_id}: No database record found.")
        continue

    updated = stations.update(
        latitude=coordinates["latitude"],
        longitude=coordinates["longitude"],
    )

    print(
        f"OPIS ID {opis_id}: "
        f"Updated {updated} record(s)."
    )

print("\nCoordinate update completed.")

print(
    "Total geocoded records:",
    FuelStation.objects.filter(
        latitude__isnull=False,
        longitude__isnull=False,
    ).count()
)
