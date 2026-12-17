
import logging
import requests

from django.conf import settings
from django.core.cache import cache

from routing.ors_service import (
    geocode_location,
    get_driving_route,
    ORSServiceError,
)

from stations.models import FuelStation


logger = logging.getLogger(__name__)

ORS_BASE_URL = "https://api.heigit.org"
REVERSE_URL = f"{ORS_BASE_URL}/pelias/v1/reverse"
LOCATIONIQ_REVERSE_URL = "https://us1.locationiq.com/v1/reverse"

REQUEST_TIMEOUT = (5, 20)
REGION_SAMPLE_MILES = 100

CANADIAN_PROVINCES = {
    "AB": "Alberta",
    "BC": "British Columbia",
    "MB": "Manitoba",
    "NB": "New Brunswick",
    "NL": "Newfoundland and Labrador",
    "NS": "Nova Scotia",
    "NT": "Northwest Territories",
    "NU": "Nunavut",
    "ON": "Ontario",
    "PE": "Prince Edward Island",
    "QC": "Quebec",
    "SK": "Saskatchewan",
    "YT": "Yukon",
}

US_STATES = {
    "ALABAMA": "AL", "ALASKA": "AK",
    "ARIZONA": "AZ", "ARKANSAS": "AR",
    "CALIFORNIA": "CA", "COLORADO": "CO",
    "CONNECTICUT": "CT", "DELAWARE": "DE",
    "FLORIDA": "FL", "GEORGIA": "GA",
    "HAWAII": "HI", "IDAHO": "ID",
    "ILLINOIS": "IL", "INDIANA": "IN",
    "IOWA": "IA", "KANSAS": "KS",
    "KENTUCKY": "KY", "LOUISIANA": "LA",
    "MAINE": "ME", "MARYLAND": "MD",
    "MASSACHUSETTS": "MA", "MICHIGAN": "MI",
    "MINNESOTA": "MN", "MISSISSIPPI": "MS",
    "MISSOURI": "MO", "MONTANA": "MT",
    "NEBRASKA": "NE", "NEVADA": "NV",
    "NEW HAMPSHIRE": "NH", "NEW JERSEY": "NJ",
    "NEW MEXICO": "NM", "NEW YORK": "NY",
    "NORTH CAROLINA": "NC", "NORTH DAKOTA": "ND",
    "OHIO": "OH", "OKLAHOMA": "OK",
    "OREGON": "OR", "PENNSYLVANIA": "PA",
    "RHODE ISLAND": "RI", "SOUTH CAROLINA": "SC",
    "SOUTH DAKOTA": "SD", "TENNESSEE": "TN",
    "TEXAS": "TX", "UTAH": "UT",
    "VERMONT": "VT", "VIRGINIA": "VA",
    "WASHINGTON": "WA", "WEST VIRGINIA": "WV",
    "WISCONSIN": "WI", "WYOMING": "WY",
    "DISTRICT OF COLUMBIA": "DC",
}


def haversine_miles(lat1, lon1, lat2, lon2):
    import math

    radius = 3958.8

    lat1, lon1, lat2, lon2 = map(
        math.radians, [lat1, lon1, lat2, lon2]
    )

    dlat = lat2 - lat1
    dlon = lon2 - lon1

    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(lat1)
        * math.cos(lat2)
        * math.sin(dlon / 2) ** 2
    )

    return 2 * radius * math.asin(
        math.sqrt(min(1.0, a))
    )


def _region_code(properties):
    """Extract a two-letter US state or Canadian province code."""

    code = properties.get("region_a") or properties.get("state_code")

    if code:
        code = str(code).upper().strip()

        if "-" in code:
            code = code.split("-")[-1]

        if len(code) == 2:
            return code

    region = str(
        properties.get("region") or properties.get("state") or ""
    ).strip()

    if not region:
        return None

    upper_region = region.upper()

    if upper_region in US_STATES:
        return US_STATES[upper_region]

    for abbreviation, province in CANADIAN_PROVINCES.items():
        if upper_region == province.upper():
            return abbreviation

    return None


def _reverse_geocode_region(longitude, latitude):
    """Identify the state or province at a route coordinate."""

    provider = getattr(
        settings, "GEOCODING_PROVIDER", "ors"
    ).strip().lower()
    cache_key = (
        f"route-region-v3:{provider}:{round(latitude, 3)}:"
        f"{round(longitude, 3)}"
    )

    cached = cache.get(cache_key)

    if cached is not None:
        return cached

    if provider == "locationiq":
        api_key = str(
            getattr(settings, "LOCATIONIQ_API_KEY", "") or ""
        ).strip()
        if not api_key:
            raise RuntimeError(
                "LOCATIONIQ_API_KEY is not configured."
            )

        response = requests.get(
            LOCATIONIQ_REVERSE_URL,
            params={
                "key": api_key,
                "lat": latitude,
                "lon": longitude,
                "format": "json",
                "addressdetails": 1,
            },
            headers={"Accept": "application/json"},
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        data = response.json()
        address = data.get("address", {})
        properties = {
            "state_code": address.get("state_code"),
            "state": address.get("state"),
        }
    else:
        api_key = str(
            getattr(settings, "OPENROUTE_API_KEY", "") or ""
        ).strip()
        if not api_key:
            raise RuntimeError("OPENROUTE_API_KEY is not configured.")

        response = requests.get(
            REVERSE_URL,
            params={
                "point.lat": latitude,
                "point.lon": longitude,
                "layers": "region",
                "size": 1,
            },
            headers={
                "Authorization": api_key,
                "Accept": "application/json",
            },
            timeout=REQUEST_TIMEOUT,
        )

        response.raise_for_status()
        data = response.json()

        features = data.get("features", [])

        if not features:
            cache.set(cache_key, None, 86400)
            return None

        properties = features[0].get("properties", {})

    region = _region_code(properties)

    cache.set(cache_key, region, 86400)

    return region


def get_route_states(route_coordinates):
    """
    Sample the route and identify US states and Canadian provinces.

    Coordinates must be [longitude, latitude].
    """

    if not route_coordinates or len(route_coordinates) < 2:
        return []

    regions = []
    previous = route_coordinates[0]
    accumulated = 0.0

    sample_points = [previous]

    for point in route_coordinates[1:]:
        distance = haversine_miles(
            previous[1],
            previous[0],
            point[1],
            point[0],
        )

        accumulated += distance

        if accumulated >= REGION_SAMPLE_MILES:
            sample_points.append(point)
            accumulated = 0.0

        previous = point

    sample_points.append(route_coordinates[-1])

    # Avoid duplicate reverse-geocoding requests.
    seen = set()

    for longitude, latitude in sample_points:
        key = (round(latitude, 3), round(longitude, 3))

        if key in seen:
            continue

        seen.add(key)

        try:
            region = _reverse_geocode_region(
                longitude,
                latitude,
            )

            if region and region not in regions:
                regions.append(region)

        except requests.RequestException as error:
            logger.warning(
                "Region lookup failed at %s: %s",
                key,
                error,
            )

    return regions


def _station_country(state):
    """Return the country code for a station region."""

    if state in CANADIAN_PROVINCES:
        return "CA"

    return "US"


def geocode_station(station):
    """Geocode a fuel station using the ORS/Pelias service."""

    address = ", ".join(
        str(part).strip()
        for part in [
            station.address,
            station.city,
            station.state,
            _station_country(station.state),
        ]
        if part
    )

    if not address:
        return None

    result = geocode_location(
        address,
        country=_station_country(station.state),
    )

    if result is None:
        return None

    return {
        "latitude": float(result["latitude"]),
        "longitude": float(result["longitude"]),
    }


def prepare_route_stations(route_states):
    """
    Load stations in the route regions.

    Existing coordinates are reused.
    Up to eight low-price stations per region are geocoded per request.
    """

    if not route_states:
        return []

    stations = FuelStation.objects.filter(
        state__in=route_states
    )

    for state in route_states:
        candidates = stations.filter(
            state=state,
            latitude__isnull=True,
            longitude__isnull=True,
        ).order_by("price_per_gallon")[:8]

        for station in candidates:
            try:
                location = geocode_station(station)

                if not location:
                    continue

                station.latitude = location["latitude"]
                station.longitude = location["longitude"]

                station.save(
                    update_fields=["latitude", "longitude"]
                )

            except (
                ORSServiceError,
                requests.RequestException,
                ValueError,
                KeyError,
                TypeError,
            ) as error:
                logger.warning(
                    "Could not geocode station %s: %s",
                    station.opis_id,
                    error,
                )

    return list(
        FuelStation.objects.filter(
            state__in=route_states,
            latitude__isnull=False,
            longitude__isnull=False,
        )
    )
