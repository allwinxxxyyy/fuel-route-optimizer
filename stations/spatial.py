
"""
Spatial filtering utilities for fuel stations.

Database-compatible implementation:
- SQLite: B-tree latitude/longitude indexes.
- PostgreSQL: compatible with a future PostGIS implementation.

The module retrieves stations inside a geographic corridor around
a route. Exact point-to-route distance filtering is performed by
the optimizer afterward.
"""

import math
from typing import Iterable, Sequence

from django.db.models import Q, QuerySet

from stations.models import FuelStation


EARTH_RADIUS_MILES = 3958.7613
MILES_PER_LATITUDE_DEGREE = 69.0

# Sample the route at this interval to build corridor bounding boxes.
ROUTE_SAMPLE_INTERVAL_MILES = 10.0

# Keep each OR query reasonably small for SQLite.
QUERY_BOX_BATCH_SIZE = 40


def haversine_miles(
    lat1: float,
    lon1: float,
    lat2: float,
    lon2: float,
) -> float:
    """Return great-circle distance between two coordinates in miles."""

    lat1, lon1, lat2, lon2 = map(
        math.radians,
        (lat1, lon1, lat2, lon2),
    )

    delta_lat = lat2 - lat1
    delta_lon = lon2 - lon1

    value = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(lat1)
        * math.cos(lat2)
        * math.sin(delta_lon / 2) ** 2
    )

    value = min(1.0, max(0.0, value))

    return 2 * EARTH_RADIUS_MILES * math.asin(
        math.sqrt(value)
    )


def validate_route_coordinates(
    coordinates: Sequence[Sequence[float]],
) -> list[tuple[float, float]]:
    """
    Validate GeoJSON-style coordinates.

    Input format:
        [[longitude, latitude], ...]

    Returns:
        [(longitude, latitude), ...]
    """

    if not isinstance(coordinates, (list, tuple)):
        raise ValueError("Route coordinates must be a list.")

    if len(coordinates) < 2:
        raise ValueError(
            "Route must contain at least two coordinates."
        )

    validated = []

    for index, coordinate in enumerate(coordinates):
        if not isinstance(coordinate, (list, tuple)):
            raise ValueError(
                f"Invalid coordinate at index {index}."
            )

        if len(coordinate) < 2:
            raise ValueError(
                f"Coordinate {index} must contain longitude and latitude."
            )

        try:
            longitude = float(coordinate[0])
            latitude = float(coordinate[1])
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"Invalid numeric coordinate at index {index}."
            ) from exc

        if not (
            math.isfinite(longitude)
            and math.isfinite(latitude)
        ):
            raise ValueError(
                f"Coordinate {index} contains a non-finite value."
            )

        if not -180 <= longitude <= 180:
            raise ValueError(
                f"Longitude out of range at index {index}."
            )

        if not -90 <= latitude <= 90:
            raise ValueError(
                f"Latitude out of range at index {index}."
            )

        validated.append((longitude, latitude))

    return validated


def sample_route(
    coordinates: Sequence[tuple[float, float]],
    interval_miles: float = ROUTE_SAMPLE_INTERVAL_MILES,
) -> list[tuple[float, float]]:
    """
    Sample a route by approximate distance along its polyline.

    Linear interpolation is performed between adjacent route points.
    """

    if interval_miles <= 0:
        raise ValueError("Sampling interval must be positive.")

    if len(coordinates) < 2:
        raise ValueError("Route requires at least two points.")

    samples = [coordinates[0]]
    distance_since_sample = 0.0

    for index in range(1, len(coordinates)):
        start_lon, start_lat = coordinates[index - 1]
        end_lon, end_lat = coordinates[index]

        segment_distance = haversine_miles(
            start_lat,
            start_lon,
            end_lat,
            end_lon,
        )

        if segment_distance == 0:
            continue

        consumed = 0.0

        while (
            distance_since_sample
            + segment_distance
            - consumed
            >= interval_miles
        ):
            needed = interval_miles - distance_since_sample

            consumed += needed

            fraction = min(
                1.0,
                consumed / segment_distance,
            )

            sample_lon = (
                start_lon
                + fraction * (end_lon - start_lon)
            )

            sample_lat = (
                start_lat
                + fraction * (end_lat - start_lat)
            )

            samples.append((sample_lon, sample_lat))
            distance_since_sample = 0.0

        distance_since_sample += (
            segment_distance - consumed
        )

    if samples[-1] != coordinates[-1]:
        samples.append(coordinates[-1])

    return samples


def _longitude_padding(
    latitude: float,
    radius_miles: float,
) -> float:
    """
    Convert a distance in miles to approximate longitude degrees.

    A minimum cosine value prevents division by zero near the poles.
    """

    cosine = abs(math.cos(math.radians(latitude)))
    cosine = max(cosine, 0.01)

    miles_per_longitude_degree = (
        MILES_PER_LATITUDE_DEGREE * cosine
    )

    return radius_miles / miles_per_longitude_degree


def build_route_bounding_boxes(
    coordinates: Sequence[tuple[float, float]],
    radius_miles: float,
) -> list[tuple[float, float, float, float]]:
    """
    Build expanded bounding boxes around sampled route segments.

    Each box is:
        (minimum_longitude, maximum_longitude,
         minimum_latitude, maximum_latitude)

    Boxes are only a fast database pre-filter.
    They do not replace exact distance calculations.
    """

    if radius_miles <= 0:
        raise ValueError("Corridor radius must be positive.")

    samples = sample_route(coordinates)

    boxes = []

    for index in range(len(samples) - 1):
        lon1, lat1 = samples[index]
        lon2, lat2 = samples[index + 1]

        middle_latitude = (lat1 + lat2) / 2.0

        latitude_padding = (
            radius_miles / MILES_PER_LATITUDE_DEGREE
        )

        longitude_padding = _longitude_padding(
            middle_latitude,
            radius_miles,
        )

        minimum_latitude = max(
            -90.0,
            min(lat1, lat2) - latitude_padding,
        )

        maximum_latitude = min(
            90.0,
            max(lat1, lat2) + latitude_padding,
        )

        minimum_longitude = min(lon1, lon2) - longitude_padding
        maximum_longitude = max(lon1, lon2) + longitude_padding

        # Normal routes in the US and Canada do not cross the
        # international date line. Clamp to valid longitude bounds.
        minimum_longitude = max(-180.0, minimum_longitude)
        maximum_longitude = min(180.0, maximum_longitude)

        boxes.append(
            (
                minimum_longitude,
                maximum_longitude,
                minimum_latitude,
                maximum_latitude,
            )
        )

    return boxes


def _build_box_query(
    boxes: Iterable[tuple[float, float, float, float]],
) -> Q:
    """Build a Django OR query from a group of bounding boxes."""

    query = Q(pk__in=[])

    for (
        minimum_longitude,
        maximum_longitude,
        minimum_latitude,
        maximum_latitude,
    ) in boxes:

        query |= Q(
            longitude__gte=minimum_longitude,
            longitude__lte=maximum_longitude,
            latitude__gte=minimum_latitude,
            latitude__lte=maximum_latitude,
        )

    return query


def get_route_station_candidates(
    route_coordinates: Sequence[Sequence[float]],
    route_states: Sequence[str] | None = None,
    max_detour_miles: float = 15.0,
    box_batch_size: int = QUERY_BOX_BATCH_SIZE,
) -> QuerySet:
    """
    Retrieve geocoded fuel stations inside a route corridor.

    The route is sampled and converted into bounding boxes.
    Database queries are split into batches to avoid excessively
    large SQL statements. If route_states is None, all station regions
    are considered; otherwise only the supplied regions are searched.

    The returned queryset is unique by station primary key.

    Exact route proximity must still be checked by the optimizer.
    """

    if not math.isfinite(float(max_detour_miles)):
        raise ValueError("Maximum detour must be finite.")

    if max_detour_miles <= 0:
        raise ValueError("Maximum detour must be positive.")

    if box_batch_size <= 0:
        raise ValueError("Box batch size must be positive.")

    normalized_states = sorted({
        str(state).strip().upper()
        for state in (route_states or [])
        if state and str(state).strip()
    })
    if route_states is not None and not normalized_states:
        return FuelStation.objects.none()

    coordinates = validate_route_coordinates(
        route_coordinates
    )

    boxes = build_route_bounding_boxes(
        coordinates,
        radius_miles=float(max_detour_miles),
    )

    if not boxes:
        return FuelStation.objects.none()

    matching_ids = set()

    base_queryset = FuelStation.objects.filter(
        state__in=normalized_states,
        latitude__isnull=False,
        longitude__isnull=False,
    ) if route_states is not None else FuelStation.objects.filter(
        latitude__isnull=False,
        longitude__isnull=False,
    )

    for offset in range(0, len(boxes), box_batch_size):
        batch = boxes[
            offset:offset + box_batch_size
        ]

        query = _build_box_query(batch)

        ids = base_queryset.filter(
            query
        ).values_list("pk", flat=True)

        matching_ids.update(ids.iterator(chunk_size=2000))

    if not matching_ids:
        return FuelStation.objects.none()

    return FuelStation.objects.filter(
        pk__in=matching_ids
    ).order_by("pk")
