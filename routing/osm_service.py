import hashlib
import json
import logging
import math

import requests

from django.conf import settings
from django.core.cache import cache

from routing.ors_service import ORSServiceError


logger = logging.getLogger(__name__)

GEOCODING_URL = "https://photon.komoot.io/api/"
ROUTING_URL = "https://router.project-osrm.org/route/v1/driving"
METERS_PER_MILE = 1609.344
CACHE_SECONDS = 3600
REQUEST_TIMEOUT = (3, 10)
MAX_DIRECTIONS = 35


def _cache_key(prefix, value):
    payload = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    digest = hashlib.sha256(payload).hexdigest()
    return f"fuelroute:osm:v1:{prefix}:{digest}"


def _request_json(url, *, params=None):
    contact = str(
        getattr(settings, "MAPS_CONTACT_EMAIL", "") or ""
    ).strip()
    user_agent = "FuelRouteOptimizer/1.0"
    if contact:
        user_agent = f"{user_agent} ({contact})"

    try:
        response = requests.get(
            url,
            params=params,
            headers={"User-Agent": user_agent},
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        logger.warning("Map provider request failed: %s", exc)
        raise ORSServiceError(
            "A free map provider request failed."
        ) from exc

    try:
        data = response.json()
    except ValueError as exc:
        raise ORSServiceError(
            "Map provider returned invalid JSON."
        ) from exc

    if not isinstance(data, dict):
        raise ORSServiceError(
            "Map provider returned an unexpected response."
        )

    return data


def _coordinates(location):
    if isinstance(location, dict):
        latitude = location.get("latitude", location.get("lat"))
        longitude = location.get("longitude", location.get("lon"))
    elif isinstance(location, (tuple, list)) and len(location) == 2:
        longitude, latitude = location
    else:
        raise ValueError(
            "Location must contain latitude and longitude coordinates."
        )

    try:
        longitude = float(longitude)
        latitude = float(latitude)
    except (TypeError, ValueError) as exc:
        raise ValueError("Location coordinates must be numbers.") from exc

    if (
        not math.isfinite(longitude)
        or not math.isfinite(latitude)
        or not -180 <= longitude <= 180
        or not -90 <= latitude <= 90
    ):
        raise ValueError("Location coordinates are out of range.")

    return longitude, latitude


def _extract_directions(route):
    directions = []

    for leg in route.get("legs") or []:
        for step in leg.get("steps") or []:
            maneuver = step.get("maneuver") or {}
            maneuver_type = str(
                maneuver.get("type") or "continue"
            ).replace("_", " ")
            modifier = str(maneuver.get("modifier") or "").replace("_", " ")

            if maneuver_type == "depart":
                instruction = "Start"
            elif maneuver_type == "arrive":
                instruction = "Arrive at the destination"
            else:
                instruction = maneuver_type.capitalize()
                if modifier:
                    instruction += f" {modifier}"

            road = str(step.get("ref") or step.get("name") or "").strip()
            if road and maneuver_type != "arrive":
                instruction += f" onto {road}"

            try:
                distance_miles = round(
                    float(step.get("distance", 0)) / METERS_PER_MILE,
                    2,
                )
            except (TypeError, ValueError):
                distance_miles = None

            directions.append({
                "instruction": instruction,
                "road": road or None,
                "distance_miles": distance_miles,
            })

            if len(directions) >= MAX_DIRECTIONS:
                return directions

    return directions


def geocode_location(location, country=None):
    """Resolve a place with Photon and cache successful and missing results."""
    if not isinstance(location, str) or not location.strip():
        raise ValueError("Location must be a non-empty string.")

    query = " ".join(location.split())
    cache_key = _cache_key(
        "geocode",
        {"query": query.casefold(), "country": country},
    )
    cached = cache.get(cache_key)
    if cached is not None:
        return None if cached.get("not_found") else cached

    data = _request_json(
        GEOCODING_URL,
        params={"q": query, "limit": 1, "lang": "en"},
    )
    features = data.get("features")
    if not isinstance(features, list) or not features:
        cache.set(cache_key, {"not_found": True}, CACHE_SECONDS)
        return None

    feature = features[0]
    if not isinstance(feature, dict):
        raise ORSServiceError("Geocoder returned an invalid result.")

    geometry = feature.get("geometry") or {}
    coordinates = geometry.get("coordinates")
    if not isinstance(coordinates, (list, tuple)) or len(coordinates) < 2:
        raise ORSServiceError("Geocoder returned invalid coordinates.")

    longitude, latitude = _coordinates(coordinates)
    properties = feature.get("properties") or {}
    country_code = str(properties.get("countrycode") or "").upper()
    requested_country = str(country or "").upper()
    expected_codes = {
        "US": "US",
        "USA": "US",
        "CA": "CA",
        "CANADA": "CA",
    }
    if (
        requested_country in expected_codes
        and country_code
        and country_code != expected_codes[requested_country]
    ):
        cache.set(cache_key, {"not_found": True}, CACHE_SECONDS)
        return None

    label_parts = [
        properties.get("name"),
        properties.get("city") or properties.get("town"),
        properties.get("state"),
        properties.get("country"),
    ]
    label = ", ".join(
        dict.fromkeys(str(part).strip() for part in label_parts if part)
    )
    result = {
        "latitude": latitude,
        "longitude": longitude,
        "lat": latitude,
        "lon": longitude,
        "label": label or query,
        "country": properties.get("country"),
        "provider": "Photon / OpenStreetMap",
    }
    cache.set(cache_key, result, CACHE_SECONDS)
    return result


def get_driving_route(start, finish, profile="driving-car"):
    """Get and cache a driving route from the public OSRM demo service."""
    if profile != "driving-car":
        raise ValueError("The free OSRM route service supports driving-car only.")

    start_lon, start_lat = _coordinates(start)
    finish_lon, finish_lat = _coordinates(finish)
    if (start_lon, start_lat) == (finish_lon, finish_lat):
        raise ValueError("Starting point and destination are identical.")

    cache_key = _cache_key(
        "route",
        {
            "start": [round(start_lon, 6), round(start_lat, 6)],
            "finish": [round(finish_lon, 6), round(finish_lat, 6)],
            "profile": profile,
            "steps": True,
        },
    )
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    coordinates = (
        f"{start_lon:.6f},{start_lat:.6f};"
        f"{finish_lon:.6f},{finish_lat:.6f}"
    )
    data = _request_json(
        f"{ROUTING_URL}/{coordinates}",
        params={
            "overview": "full",
            "geometries": "geojson",
            "steps": "true",
            "alternatives": "false",
        },
    )
    routes = data.get("routes")
    if data.get("code") != "Ok" or not isinstance(routes, list) or not routes:
        raise ORSServiceError(
            "OSRM could not find a driving route between these locations."
        )

    route = routes[0]
    geometry = route.get("geometry") or {}
    route_coordinates = geometry.get("coordinates")
    if (
        geometry.get("type") != "LineString"
        or not isinstance(route_coordinates, list)
        or len(route_coordinates) < 2
    ):
        raise ORSServiceError("OSRM returned incomplete route geometry.")

    validated_coordinates = []
    for point in route_coordinates:
        longitude, latitude = _coordinates(point)
        validated_coordinates.append([longitude, latitude])

    try:
        distance_meters = float(route["distance"])
        duration_seconds = float(route["duration"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ORSServiceError(
            "OSRM response is missing route distance or duration."
        ) from exc

    if (
        not math.isfinite(distance_meters)
        or not math.isfinite(duration_seconds)
        or distance_meters <= 0
        or duration_seconds < 0
    ):
        raise ORSServiceError("OSRM returned invalid route metrics.")

    result = {
        "geometry": {
            "type": "LineString",
            "coordinates": validated_coordinates,
        },
        "coordinates": validated_coordinates,
        "distance": distance_meters,
        "duration": duration_seconds,
        "distance_meters": distance_meters,
        "duration_seconds": duration_seconds,
        "distance_miles": round(distance_meters / METERS_PER_MILE, 2),
        "duration_minutes": round(duration_seconds / 60, 2),
        "directions": _extract_directions(route),
        "profile": profile,
        "provider": "OSRM / OpenStreetMap",
    }
    cache.set(cache_key, result, CACHE_SECONDS)
    return result
