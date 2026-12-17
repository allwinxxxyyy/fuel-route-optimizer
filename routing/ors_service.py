
"""
Production-oriented OpenRouteService integration.

Features:
- Current HeiGIT API endpoints
- Forward geocoding
- Driving route calculation
- GeoJSON LineString geometry
- One-hour caching
- Input and response validation
- Controlled retries for temporary failures
- Clear provider error messages
- Configurable API endpoints and timeouts
- Backward-compatible function names and response fields

Coordinate convention:
- External route coordinates: [longitude, latitude]
- Geocoding dictionaries: latitude/longitude
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import math
import os
import re
import time
from typing import Any

import requests

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured


logger = logging.getLogger(__name__)


# ---------------------------------------------------------
# CONFIGURATION
# ---------------------------------------------------------

DEFAULT_BASE_URL = "https://api.heigit.org"

DEFAULT_GEOCODING_PATH = "/pelias/v1/search"

DEFAULT_DIRECTIONS_PATH = (
    "/openrouteservice/v2/directions/{profile}/geojson"
)

DEFAULT_PROFILE = "driving-car"

DEFAULT_CACHE_SECONDS = 3600

DEFAULT_CONNECT_TIMEOUT = 5
DEFAULT_READ_TIMEOUT = 30

DEFAULT_MAX_RETRIES = 2

METERS_PER_MILE = 1609.344

CACHE_VERSION = "v3"

RETRYABLE_STATUS_CODES = {
    500,
    502,
    503,
    504,
}

ALLOWED_PROFILES = {
    "driving-car",
    "driving-hgv",
    "cycling-regular",
    "foot-walking",
}


# ---------------------------------------------------------
# EXCEPTIONS
# ---------------------------------------------------------

class ORSServiceError(Exception):
    """Base error for ORS integration failures."""


class ORSAuthenticationError(ORSServiceError):
    """Invalid or unauthorized API key."""


class ORSQuotaError(ORSServiceError):
    """API quota or rate limit exceeded."""


class ORSRequestError(ORSServiceError):
    """Invalid or rejected API request."""


class ORSTimeoutError(ORSServiceError):
    """ORS request timed out."""


# ---------------------------------------------------------
# CONFIGURATION HELPERS
# ---------------------------------------------------------

def _config(name: str, default: Any) -> Any:
    """
    Read configuration from environment variables first,
    then Django settings, then the supplied default.
    """
    value = os.getenv(name)

    if value is not None and value.strip():
        return value.strip()

    return getattr(settings, name, default)


def _positive_int(name: str, default: int) -> int:
    value = _config(name, default)

    try:
        result = int(value)
    except (TypeError, ValueError):
        raise ImproperlyConfigured(
            f"{name} must be a positive integer."
        )

    if result <= 0:
        raise ImproperlyConfigured(
            f"{name} must be greater than zero."
        )

    return result


def _get_api_key() -> str:
    api_key = _config("OPENROUTE_API_KEY", "")

    if not api_key:
        raise ImproperlyConfigured(
            "OPENROUTE_API_KEY is missing. "
            "Add it to your project .env file."
        )

    return str(api_key).strip()


def _get_base_url() -> str:
    return str(
        _config("ORS_BASE_URL", DEFAULT_BASE_URL)
    ).rstrip("/")


def _get_geocoding_url() -> str:
    configured = _config("ORS_GEOCODING_URL", "")

    if configured:
        return str(configured).strip()

    path = str(
        _config(
            "ORS_GEOCODING_PATH",
            DEFAULT_GEOCODING_PATH,
        )
    )

    return f"{_get_base_url()}/{path.lstrip('/')}"


def _get_directions_url(profile: str) -> str:
    configured = _config("ORS_DIRECTIONS_URL", "")

    if configured:
        return str(configured).format(
            profile=profile
        ).strip()

    path = str(
        _config(
            "ORS_DIRECTIONS_PATH",
            DEFAULT_DIRECTIONS_PATH,
        )
    )

    return (
        f"{_get_base_url()}/"
        f"{path.lstrip('/').format(profile=profile)}"
    )


def _get_cache_seconds() -> int:
    return _positive_int(
        "ORS_CACHE_SECONDS",
        DEFAULT_CACHE_SECONDS,
    )


def _get_timeout() -> tuple[int, int]:
    connect = _positive_int(
        "ORS_CONNECT_TIMEOUT",
        DEFAULT_CONNECT_TIMEOUT,
    )

    read = _positive_int(
        "ORS_READ_TIMEOUT",
        DEFAULT_READ_TIMEOUT,
    )

    return connect, read


def _get_max_retries() -> int:
    value = _config(
        "ORS_MAX_RETRIES",
        DEFAULT_MAX_RETRIES,
    )

    try:
        retries = int(value)
    except (TypeError, ValueError):
        retries = DEFAULT_MAX_RETRIES

    return max(0, min(retries, 4))


# ---------------------------------------------------------
# CACHE HELPERS
# ---------------------------------------------------------

def _cache_key(prefix: str, payload: Any) -> str:
    """
    Generate a stable cache key.

    API keys and full addresses are not exposed in cache keys.
    """
    serialized = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )

    digest = hashlib.sha256(
        serialized.encode("utf-8")
    ).hexdigest()

    return f"fuelroute:{CACHE_VERSION}:{prefix}:{digest}"


def _cache_get(key: str):
    try:
        value = cache.get(key)

        if value is not None:
            return copy.deepcopy(value)

    except Exception:
        logger.exception(
            "Cache read failed. Continuing without cache."
        )

    return None


def _cache_set(key: str, value: Any):
    try:
        cache.set(
            key,
            copy.deepcopy(value),
            timeout=_get_cache_seconds(),
        )

    except Exception:
        logger.exception(
            "Cache write failed. Continuing without cache."
        )


# ---------------------------------------------------------
# HTTP REQUEST HANDLER
# ---------------------------------------------------------

def _response_error(response: requests.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        body = response.text[:1000]

    return str(body)


def _request(
    method: str,
    url: str,
    *,
    headers: dict | None = None,
    params: dict | None = None,
    json_body: dict | None = None,
) -> dict:
    """
    Central HTTP handler.

    Retries only temporary server/network failures.
    Does not repeatedly retry invalid keys, bad requests,
    unsupported response formats, or exhausted quotas.
    """
    api_key = _get_api_key()

    request_headers = {
        "Authorization": api_key,
        "Accept": "application/json",
        "User-Agent": "FuelRouteOptimizer/2.0",
    }

    if headers:
        request_headers.update(headers)

    retries = _get_max_retries()
    timeout = _get_timeout()

    last_error = None

    for attempt in range(retries + 1):
        try:
            with requests.Session() as session:
                response = session.request(
                    method=method.upper(),
                    url=url,
                    headers=request_headers,
                    params=params,
                    json=json_body,
                    timeout=timeout,
                )

            if response.status_code == 401:
                raise ORSAuthenticationError(
                    "ORS rejected the API key. "
                    "Check OPENROUTE_API_KEY."
                )

            if response.status_code == 403:
                raise ORSAuthenticationError(
                    "ORS denied access. Check API permissions, "
                    "account status and service quota."
                )

            if response.status_code == 429:
                retry_after = response.headers.get(
                    "Retry-After",
                    "not provided",
                )

                raise ORSQuotaError(
                    "ORS rate limit reached. "
                    f"Retry-After: {retry_after}. "
                    "Wait for quota reset or check your ORS dashboard."
                )

            if response.status_code in RETRYABLE_STATUS_CODES:
                last_error = (
                    f"HTTP {response.status_code}: "
                    f"{_response_error(response)}"
                )

                if attempt < retries:
                    time.sleep(0.5 * (attempt + 1))
                    continue

                raise ORSServiceError(
                    f"ORS temporary server failure: {last_error}"
                )

            if not response.ok:
                details = _response_error(response)

                raise ORSRequestError(
                    f"ORS returned HTTP {response.status_code}: "
                    f"{details}"
                )

            try:
                data = response.json()
            except ValueError as exc:
                raise ORSServiceError(
                    "ORS returned an invalid JSON response."
                ) from exc

            if not isinstance(data, dict):
                raise ORSServiceError(
                    "ORS returned an unexpected response structure."
                )

            return data

        except (
            ORSAuthenticationError,
            ORSQuotaError,
            ORSRequestError,
        ):
            raise

        except requests.Timeout as exc:
            last_error = exc

            if attempt < retries:
                time.sleep(0.5 * (attempt + 1))
                continue

            raise ORSTimeoutError(
                "ORS request timed out after retries. "
                "The provider may be slow or temporarily unavailable."
            ) from exc

        except requests.ConnectionError as exc:
            last_error = exc

            if attempt < retries:
                time.sleep(0.5 * (attempt + 1))
                continue

            raise ORSServiceError(
                "Could not connect to ORS. Check your internet "
                "connection or provider availability."
            ) from exc

        except requests.RequestException as exc:
            raise ORSServiceError(
                f"ORS network request failed: {exc}"
            ) from exc

    raise ORSServiceError(
        f"ORS request failed: {last_error}"
    )


# ---------------------------------------------------------
# INPUT VALIDATION
# ---------------------------------------------------------

def _validate_location_text(location: str) -> str:
    if not isinstance(location, str):
        raise ValueError(
            "Location must be a text address or place name."
        )

    location = " ".join(location.strip().split())

    if not location:
        raise ValueError(
            "Location cannot be empty."
        )

    if len(location) > 500:
        raise ValueError(
            "Location is too long. Maximum length is 500 characters."
        )

    return location


def _validate_coordinate(
    longitude: Any,
    latitude: Any,
) -> tuple[float, float]:
    try:
        lon = float(longitude)
        lat = float(latitude)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "Coordinates must be valid numbers."
        ) from exc

    if not math.isfinite(lon) or not math.isfinite(lat):
        raise ValueError(
            "Coordinates must be finite numbers."
        )

    if not -180 <= lon <= 180:
        raise ValueError(
            "Longitude must be between -180 and 180."
        )

    if not -90 <= lat <= 90:
        raise ValueError(
            "Latitude must be between -90 and 90."
        )

    return lon, lat


# ---------------------------------------------------------
# GEOCODING
# ---------------------------------------------------------

def _geocode_location_ors(
    location: str,
    country: str | None = None,
) -> dict[str, Any]:
    """Geocode a location with the existing HeiGIT/ORS Pelias service."""
    params = {
        "text": location,
        "size": 1,
    }

    if country:
        country_codes = {
            "US": "USA",
            "USA": "USA",
            "CA": "CAN",
            "CANADA": "CAN",
            "IN": "IND",
            "INDIA": "IND",
        }
        params["boundary.country"] = country_codes.get(
            str(country).upper(), str(country).upper()
        )

    data = _request(
        "GET",
        _get_geocoding_url(),
        params=params,
    )
    features = data.get("features")

    if not isinstance(features, list) or not features:
        raise ORSServiceError(
            f"No coordinates found for: {location}"
        )

    feature = features[0]
    if not isinstance(feature, dict):
        raise ORSServiceError(
            "ORS returned an invalid geocoding result."
        )

    coordinates = feature.get("geometry", {}).get("coordinates")

    if not isinstance(coordinates, (list, tuple)) or len(coordinates) < 2:
        raise ORSServiceError(
            "ORS returned an invalid geocoding result."
        )

    longitude, latitude = _validate_coordinate(
        coordinates[0],
        coordinates[1],
    )
    properties = feature.get("properties", {})

    return {
        "latitude": latitude,
        "longitude": longitude,
        "lat": latitude,
        "lon": longitude,
        "label": properties.get("label", location),
        "country": country,
        "provider": "ors",
    }


def geocode_location(location, country=None):
    """
    Geocode a location using the configured provider.

    Providers:
        - locationiq: LocationIQ forward geocoding
        - ors: Existing HeiGIT/ORS geocoding

    The return structure remains compatible with existing project code.
    """

    location = _validate_location_text(location)

    provider = getattr(
        settings, "GEOCODING_PROVIDER", "ors"
    ).strip().lower()

    if provider == "locationiq":
        api_key = str(
            getattr(settings, "LOCATIONIQ_API_KEY", "") or ""
        ).strip()

        if not api_key:
            raise ORSServiceError(
                "LOCATIONIQ_API_KEY is missing from .env."
            )

        queries = [location]
        if "(" in location and ")" in location:
            before, remaining = location.split("(", 1)
            after = remaining.split(")", 1)[1]
            simplified = " ".join((before + after).split())
            simplified = re.sub(r"\s+([,;:])", r"\1", simplified)
            if simplified and simplified != location:
                queries.append(simplified)

        try:
            for query in queries:
                params = {
                    "key": api_key,
                    "q": query,
                    "format": "json",
                    "limit": 1,
                    "addressdetails": 1,
                }

                if country:
                    country_codes = {
                        "US": "us",
                        "USA": "us",
                        "CA": "ca",
                        "CANADA": "ca",
                        "IN": "in",
                        "INDIA": "in",
                    }

                    code = country_codes.get(str(country).upper())

                    if code:
                        params["countrycodes"] = code

                response = requests.get(
                    "https://us1.locationiq.com/v1/search",
                    params=params,
                    timeout=20,
                )

                if response.status_code == 429:
                    raise ORSQuotaError(
                        "LocationIQ geocoding quota or rate limit reached."
                    )

                if response.status_code in (401, 403):
                    raise ORSAuthenticationError(
                        "LocationIQ denied access. Check API token and permissions."
                    )

                # Address not found: try the next simplified query.
                if response.status_code == 404:
                    continue

                response.raise_for_status()
                results = response.json()

                if not isinstance(results, list):
                    raise ORSServiceError(
                        "LocationIQ returned an invalid geocoding result."
                    )

                if not results:
                    continue

                result = results[0]
                if not isinstance(result, dict):
                    raise ORSServiceError(
                        "LocationIQ returned an invalid geocoding result."
                    )

                latitude = float(result["lat"])
                longitude = float(result["lon"])

                return {
                    "latitude": latitude,
                    "longitude": longitude,
                    "lat": latitude,
                    "lon": longitude,
                    "label": result.get("display_name", query),
                    "country": country,
                    "provider": "locationiq",
                }

        except requests.Timeout as exc:
            raise ORSTimeoutError(
                "LocationIQ geocoding request timed out."
            ) from exc

        except requests.RequestException as exc:
            raise ORSServiceError(
                f"LocationIQ request failed: {exc}"
            ) from exc

        return None

    return _geocode_location_ors(location, country=country)

# ---------------------------------------------------------
# COORDINATE EXTRACTION
# ---------------------------------------------------------

def _extract_coordinates(location: Any) -> tuple[float, float]:
    """
    Accept:
        1. geocode_location() result dictionary
        2. (longitude, latitude) pair
    """
    if isinstance(location, dict):
        latitude = location.get(
            "latitude",
            location.get("lat"),
        )

        longitude = location.get(
            "longitude",
            location.get("lon"),
        )

        if latitude is None or longitude is None:
            raise ValueError(
                "Location dictionary must contain latitude "
                "and longitude."
            )

        return _validate_coordinate(
            longitude,
            latitude,
        )

    if isinstance(location, (tuple, list)) and len(location) == 2:
        return _validate_coordinate(
            location[0],
            location[1],
        )

    raise ValueError(
        "Location must be a geocoding dictionary or "
        "(longitude, latitude) coordinate pair."
    )


# ---------------------------------------------------------
# DRIVING ROUTE
# ---------------------------------------------------------

def get_driving_route(
    start: Any,
    finish: Any,
    profile: str | None = None,
) -> dict:
    """
    Calculate a road route using ORS.

    Inputs:
        start:
            Geocoding result or (longitude, latitude).

        finish:
            Geocoding result or (longitude, latitude).

        profile:
            Optional ORS profile. Defaults to driving-car.

    Returns:
        Route geometry, coordinates, distance and duration.
    """
    profile = (
        profile
        or _config("ORS_PROFILE", DEFAULT_PROFILE)
    )

    profile = str(profile).strip()

    if profile not in ALLOWED_PROFILES:
        raise ValueError(
            f"Unsupported ORS profile: {profile}. "
            f"Allowed profiles: {sorted(ALLOWED_PROFILES)}"
        )

    start_lon, start_lat = _extract_coordinates(start)
    finish_lon, finish_lat = _extract_coordinates(finish)

    if (
        abs(start_lon - finish_lon) < 1e-10
        and abs(start_lat - finish_lat) < 1e-10
    ):
        raise ValueError(
            "Starting point and destination are identical."
        )

    coordinates = [
        [start_lon, start_lat],
        [finish_lon, finish_lat],
    ]

    cache_payload = {
        "profile": profile,
        "coordinates": coordinates,
        "geometry": True,
        "instructions": False,
    }

    key = _cache_key("route", cache_payload)

    cached = _cache_get(key)

    if cached is not None:
        return cached

    data = _request(
        "POST",
        _get_directions_url(profile),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/geo+json",
        },
        json_body={
            "coordinates": coordinates,
            "instructions": False,
            "geometry": True,
        },
    )

    features = data.get("features") or []

    if not features:
        raise ORSServiceError(
            "ORS did not return a route. "
            "Check that both locations are reachable by this profile."
        )

    feature = features[0]

    if not isinstance(feature, dict):
        raise ORSServiceError(
            "ORS returned an invalid route feature."
        )

    geometry = feature.get("geometry") or {}

    if geometry.get("type") != "LineString":
        raise ORSServiceError(
            "ORS did not return GeoJSON LineString geometry."
        )

    route_coordinates = geometry.get("coordinates") or []

    if not isinstance(route_coordinates, list):
        raise ORSServiceError(
            "ORS returned invalid route coordinates."
        )

    if len(route_coordinates) < 2:
        raise ORSServiceError(
            "ORS returned incomplete route geometry."
        )

    # Validate every geometry point.
    validated_coordinates = []

    for point in route_coordinates:
        if not isinstance(point, (list, tuple)) or len(point) < 2:
            raise ORSServiceError(
                "ORS returned a malformed geometry point."
            )

        lon, lat = _validate_coordinate(
            point[0],
            point[1],
        )

        validated_coordinates.append([lon, lat])

    properties = feature.get("properties") or {}
    summary = properties.get("summary") or {}

    try:
        distance_meters = float(summary["distance"])
        duration_seconds = float(summary["duration"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ORSServiceError(
            "ORS route response is missing valid distance "
            "or duration information."
        ) from exc

    if (
        not math.isfinite(distance_meters)
        or not math.isfinite(duration_seconds)
        or distance_meters <= 0
        or duration_seconds <= 0
    ):
        raise ORSServiceError(
            "ORS returned invalid route distance or duration."
        )

    distance_miles = distance_meters / METERS_PER_MILE
    duration_minutes = duration_seconds / 60

    bbox = data.get("bbox")

    result = {
        # GeoJSON
        "geometry": {
            "type": "LineString",
            "coordinates": validated_coordinates,
        },
        "coordinates": validated_coordinates,

        # Original compatibility fields
        "distance": distance_meters,
        "duration": duration_seconds,

        # Explicit units
        "distance_meters": distance_meters,
        "duration_seconds": duration_seconds,
        "distance_miles": round(distance_miles, 2),
        "duration_minutes": round(duration_minutes, 2),

        # Summary
        "summary": {
            "distance_meters": distance_meters,
            "distance_miles": round(distance_miles, 2),
            "duration_seconds": duration_seconds,
            "duration_minutes": round(duration_minutes, 2),
        },

        "bbox": bbox,
        "profile": profile,
        "cached_for_seconds": _get_cache_seconds(),

        # Provider information, useful for diagnostics
        "provider": "OpenRouteService / HeiGIT",
    }

    # Cache only fully validated successful routes.
    _cache_set(key, result)

    return result


# ---------------------------------------------------------
# CACHE MANAGEMENT
# ---------------------------------------------------------

def clear_ors_cache():
    """
    Clear this service's cached data.

    Useful after changing provider configuration or
    when intentionally refreshing route results.
    """
    try:
        cache.clear()
        return True
    except Exception:
        logger.exception("Could not clear Django cache.")
        return False
