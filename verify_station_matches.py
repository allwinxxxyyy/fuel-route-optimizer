
import os
import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from stations.models import FuelStation

# Coordinates returned by Nominatim.
# These are candidates, not yet approved coordinates.
candidates = {
    9: {
        "name": "Kwik Trip",
        "latitude": 44.0192074,
        "longitude": -90.5019484,
        "description": "Kwik Trip, I-94, Tomah, Wisconsin",
    },
    20: {
        "name": "Pilot Travel Center",
        "latitude": 32.9303784,
        "longitude": -112.6731472,
        "description": "Pilot Travel Center, Gila Bend, Arizona",
    },
}

for opis_id, candidate in candidates.items():
    print("\n" + "=" * 55)

    records = FuelStation.objects.filter(opis_id=opis_id)

    print("OPIS ID:", opis_id)
    print("Candidate:", candidate["description"])

    for station in records:
        print("CSV station:", station.name)
        print("CSV address:", station.address)
        print("CSV city/state:", station.city, station.state)
        print("CSV price:", station.price_per_gallon)
        print("Existing coordinates:", station.latitude, station.longitude)

    print("Candidate latitude:", candidate["latitude"])
    print("Candidate longitude:", candidate["longitude"])
