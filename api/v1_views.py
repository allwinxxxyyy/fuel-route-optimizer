
import logging
import math

from django.db.models import Q
from django.core.exceptions import ImproperlyConfigured

from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework.pagination import PageNumberPagination

from drf_spectacular.utils import extend_schema, OpenApiParameter

from routing.osm_service import (
    geocode_location,
    get_driving_route,
)
from routing.ors_service import ORSServiceError

from stations.models import FuelStation
from stations.spatial import (
    haversine_miles,
    get_route_station_candidates,
)

from optimizer.services import (
    optimize_fuel_stops,
    prepare_route_stations,
)
from .gemini_service import GeminiServiceError, generate_trip_guidance

from .serializers import (
    RouteRequestSerializer,
    OptimizationRequestSerializer,
    VehicleConfigSerializer,
    NearbyStationSerializer,
    FuelStationSearchSerializer,
    FuelStationSerializer,
)


logger = logging.getLogger(__name__)


DEFAULT_VEHICLE = {
    "mpg": 10,
    "tank_capacity_gallons": 50,
    "max_range_miles": 500,
    "max_detour_miles": 15,
}


class StationPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 100


def _error(message, code=status.HTTP_400_BAD_REQUEST, details=None):
    """Keep API errors in a consistent format."""
    payload = {
        "success": False,
        "error": message,
    }

    if details is not None:
        payload["details"] = details

    return Response(payload, status=code)


def _route_for_request(data):
    """Geocode both locations and calculate the route."""
    start = geocode_location(data["start"])
    finish = geocode_location(data["finish"])

    if start is None or finish is None:
        raise ValueError(
            "No coordinates found for the start or finish location."
        )

    route = get_driving_route(
        start,
        finish,
        profile=data.get("profile", "driving-car"),
    )

    coordinates = route.get("coordinates") or []

    if len(coordinates) < 2:
        raise ORSServiceError(
            "Routing provider returned incomplete route geometry."
        )

    return start, finish, route


def _simplify_coordinates(coordinates, maximum):
    """
    Reduce the number of geometry points for API responses.

    This is stride-based thinning, not a geometric simplification
    algorithm. It preserves the first and last route points.
    """
    if len(coordinates) <= maximum:
        return coordinates

    stride = math.ceil((len(coordinates) - 1) / (maximum - 1))

    result = coordinates[::stride]

    if result[-1] != coordinates[-1]:
        result.append(coordinates[-1])

    return result


def _route_geometry(route, include_full=False, maximum=500):
    coordinates = route["coordinates"]

    if not include_full:
        coordinates = _simplify_coordinates(coordinates, maximum)

    return {
        "type": "LineString",
        "coordinates": coordinates,
    }


def _get_route_candidates(route, max_detour_miles):
    """
    Find already-geocoded stations in the route corridor without making
    reverse-geocoding or per-station geocoding requests.
    """
    queryset = get_route_station_candidates(
        route["coordinates"],
        route_states=None,
        max_detour_miles=max_detour_miles,
    )

    candidates = prepare_route_stations(
        route,
        queryset,
        max_detour_miles=max_detour_miles,
    )

    return queryset, candidates


def _station_candidate_response(candidate):
    """Convert an optimizer candidate to JSON-friendly data."""
    station = candidate["station"]

    return {
        "station": FuelStationSerializer(station).data,
        "route_position_miles": round(candidate["position"], 2),
        "detour_miles_one_way": round(candidate["lateral"], 2),
        "price_per_gallon": candidate["price"],
    }


def _trip_guidance_data(start, finish, route, optimization):
    return {
        "start": start.get("label") or start.get("input"),
        "finish": finish.get("label") or finish.get("input"),
        "distance_miles": route["distance_miles"],
        "duration_minutes": route["duration_minutes"],
        "directions": route.get("directions", []),
        "estimated_trip_fuel_cost": optimization.get(
            "estimated_trip_fuel_cost"
        ),
        "additional_stop_spend": optimization.get(
            "additional_stop_spend"
        ),
        "total_gallons_consumed": optimization.get(
            "total_gallons_consumed"
        ),
        "starting_tank": optimization.get(
            "vehicle_config", {}
        ).get("starting_tank", "Full"),
        "stops": [
            {
                "name": stop.get("name"),
                "city": stop.get("city"),
                "state": stop.get("state"),
                "price_per_gallon": stop.get("price_per_gallon"),
                "gallons_to_buy": stop.get("gallons_to_buy"),
                "fuel_cost": stop.get("fuel_cost"),
                "route_position_miles": stop.get(
                    "route_position_miles"
                ),
            }
            for stop in optimization.get("stops", [])
        ],
    }


@extend_schema(
    request=RouteRequestSerializer,
    responses={200: dict},
    description=(
        "Geocode two locations with Photon and calculate a driving route "
        "with OSRM."
    ),
)
@api_view(["POST"])
def route_api(request):
    serializer = RouteRequestSerializer(data=request.data)

    if not serializer.is_valid():
        return _error(
            "Invalid route request.",
            status.HTTP_400_BAD_REQUEST,
            serializer.errors,
        )

    data = serializer.validated_data

    try:
        start, finish, route = _route_for_request(data)

        return Response({
            "success": True,
            "start": {
                "input": data["start"],
                **start,
            },
            "finish": {
                "input": data["finish"],
                **finish,
            },
            "route": {
                "distance_miles": route["distance_miles"],
                "distance_meters": route["distance_meters"],
                "duration_minutes": route["duration_minutes"],
                "duration_seconds": route["duration_seconds"],
                "profile": route["profile"],
                "provider": route["provider"],
                "directions": route.get("directions", []),
                "geometry": _route_geometry(
                    route,
                    data["include_full_geometry"],
                    data["geometry_max_points"],
                ),
            },
        })

    except (ORSServiceError, ImproperlyConfigured) as exc:
        logger.warning("Route API provider error: %s", exc)
        return _error(
            "Route provider request failed.",
            status.HTTP_502_BAD_GATEWAY,
            str(exc),
        )

    except ValueError as exc:
        return _error(str(exc), status.HTTP_422_UNPROCESSABLE_ENTITY)


@extend_schema(
    parameters=[
        OpenApiParameter("q", str, description="Search station name or address"),
        OpenApiParameter("city", str),
        OpenApiParameter("state", str),
        OpenApiParameter("min_price", float),
        OpenApiParameter("max_price", float),
        OpenApiParameter("page", int),
        OpenApiParameter("page_size", int),
    ],
    responses={200: FuelStationSerializer(many=True)},
    description="Search and filter fuel stations.",
)
@api_view(["GET"])
def station_list_api(request):
    serializer = FuelStationSearchSerializer(data=request.query_params)

    if not serializer.is_valid():
        return _error(
            "Invalid station search filters.",
            status.HTTP_400_BAD_REQUEST,
            serializer.errors,
        )

    filters = serializer.validated_data

    queryset = FuelStation.objects.all()

    if filters.get("q"):
        term = filters["q"].strip()

        queryset = queryset.filter(
            Q(name__icontains=term)
            | Q(address__icontains=term)
            | Q(city__icontains=term)
        )

    if filters.get("city"):
        queryset = queryset.filter(city__icontains=filters["city"])

    if filters.get("state"):
        queryset = queryset.filter(state=filters["state"])

    if filters.get("min_price") is not None:
        queryset = queryset.filter(
            price_per_gallon__gte=filters["min_price"]
        )

    if filters.get("max_price") is not None:
        queryset = queryset.filter(
            price_per_gallon__lte=filters["max_price"]
        )

    queryset = queryset.order_by("price_per_gallon", "pk")

    paginator = StationPagination()
    page = paginator.paginate_queryset(queryset, request)

    return paginator.get_paginated_response(
        FuelStationSerializer(page, many=True).data
    )


@extend_schema(
    parameters=[
        OpenApiParameter("latitude", float, required=True),
        OpenApiParameter("longitude", float, required=True),
        OpenApiParameter("radius_miles", float, required=False),
        OpenApiParameter("page", int),
        OpenApiParameter("page_size", int),
    ],
    responses={200: FuelStationSerializer(many=True)},
    description="Find fuel stations within a radius of a coordinate.",
)
@api_view(["GET"])
def nearby_stations_api(request):
    serializer = NearbyStationSerializer(data=request.query_params)

    if not serializer.is_valid():
        return _error(
            "Invalid nearby station request.",
            status.HTTP_400_BAD_REQUEST,
            serializer.errors,
        )

    data = serializer.validated_data

    latitude = data["latitude"]
    longitude = data["longitude"]
    radius = data.get("radius_miles", 25)

    # Convert radius to approximate latitude/longitude bounds.
    latitude_delta = radius / 69.0

    cosine = max(
        abs(math.cos(math.radians(latitude))),
        0.01,
    )

    longitude_delta = radius / (69.172 * cosine)

    queryset = FuelStation.objects.filter(
        latitude__isnull=False,
        longitude__isnull=False,
        latitude__gte=max(-90, latitude - latitude_delta),
        latitude__lte=min(90, latitude + latitude_delta),
        longitude__gte=max(-180, longitude - longitude_delta),
        longitude__lte=min(180, longitude + longitude_delta),
    )

    nearby = []

    for station in queryset.iterator():
        distance = haversine_miles(
            latitude,
            longitude,
            station.latitude,
            station.longitude,
        )

        if distance <= radius:
            nearby.append({
                "station": station,
                "distance_miles": distance,
            })

    nearby.sort(key=lambda item: item["distance_miles"])

    paginator = StationPagination()
    page = paginator.paginate_queryset(nearby, request)

    results = []

    for item in page:
        results.append({
            **FuelStationSerializer(item["station"]).data,
            "distance_miles": round(item["distance_miles"], 2),
        })

    return paginator.get_paginated_response(results)


@extend_schema(
    request=RouteRequestSerializer,
    responses={200: dict},
    description="Find fuel stations near the calculated route.",
)
@api_view(["POST"])
def along_route_stations_api(request):
    serializer = RouteRequestSerializer(data=request.data)

    if not serializer.is_valid():
        return _error(
            "Invalid route request.",
            status.HTTP_400_BAD_REQUEST,
            serializer.errors,
        )

    data = serializer.validated_data

    try:
        _, _, route = _route_for_request(data)

        _, candidates = _get_route_candidates(
            route,
            DEFAULT_VEHICLE["max_detour_miles"],
        )

        return Response({
            "success": True,
            "route": {
                "distance_miles": route["distance_miles"],
                "duration_minutes": route["duration_minutes"],
                "profile": route["profile"],
            },
            "candidate_regions": sorted({
                item["station"].state for item in candidates
            }),
            "candidate_station_count": len(candidates),
            "stations": [
                _station_candidate_response(item)
                for item in candidates
            ],
        })

    except (ORSServiceError, ImproperlyConfigured) as exc:
        logger.warning("Along-route provider error: %s", exc)
        return _error(
            "Could not calculate the route.",
            status.HTTP_502_BAD_GATEWAY,
            str(exc),
        )

    except ValueError as exc:
        return _error(str(exc), status.HTTP_422_UNPROCESSABLE_ENTITY)


@extend_schema(
    request=OptimizationRequestSerializer,
    responses={200: dict},
    description=(
        "Calculate a Photon/OSRM driving route and optimize fuel stops "
        "using locally stored, geocoded station prices. Uncached requests "
        "use at most two geocoding calls and one route call."
    ),
)
@api_view(["POST"])
def optimize_api(request):
    serializer = OptimizationRequestSerializer(data=request.data)

    if not serializer.is_valid():
        return _error(
            "Invalid optimization request.",
            status.HTTP_400_BAD_REQUEST,
            serializer.errors,
        )

    data = serializer.validated_data
    vehicle = {
        **DEFAULT_VEHICLE,
        **data.get("vehicle", {}),
    }

    try:
        start, finish, route = _route_for_request(data)

        station_queryset, candidates = _get_route_candidates(
            route,
            vehicle["max_detour_miles"],
        )

        # Pass the vehicle's actual settings to the optimizer.
        optimization = optimize_fuel_stops(
            route,
            station_queryset,
            mpg=vehicle["mpg"],
            tank_capacity_gallons=vehicle["tank_capacity_gallons"],
            max_range_miles=vehicle["max_range_miles"],
            max_detour_miles=vehicle["max_detour_miles"],
        )

        if not optimization.get("success"):
            return Response({
                "success": False,
                "error": optimization.get(
                    "message",
                    "No feasible fuel-stop plan was found.",
                ),
                "candidate_regions": sorted({
                    item["station"].state for item in candidates
                }),
                "optimization": optimization,
            }, status=status.HTTP_422_UNPROCESSABLE_ENTITY)

        try:
            ai_summary = generate_trip_guidance(
                _trip_guidance_data(
                    start,
                    finish,
                    route,
                    optimization,
                )
            )
        except GeminiServiceError as exc:
            logger.warning("Gemini trip guidance failed: %s", exc)
            ai_summary = {
                "available": False,
                "text": None,
                "error": str(exc),
            }

        return Response({
            "success": True,
            "start": start,
            "finish": finish,
            "route": {
                "distance_miles": route["distance_miles"],
                "distance_meters": route["distance_meters"],
                "duration_minutes": route["duration_minutes"],
                "duration_seconds": route["duration_seconds"],
                "profile": route["profile"],
                "provider": route["provider"],
                "directions": route.get("directions", []),
                "geometry": _route_geometry(
                    route,
                    data["include_full_geometry"],
                    data["geometry_max_points"],
                ),
            },
            "candidate_regions": sorted({
                item["station"].state for item in candidates
            }),
            "candidate_station_count": len(candidates),
            "optimization": optimization,
            "ai_summary": ai_summary,
        })

    except (ORSServiceError, ImproperlyConfigured) as exc:
        logger.warning("Optimization provider error: %s", exc)
        return _error(
            "Route or geocoding provider request failed.",
            status.HTTP_502_BAD_GATEWAY,
            str(exc),
        )

    except ValueError as exc:
        return _error(str(exc), status.HTTP_422_UNPROCESSABLE_ENTITY)


@extend_schema(
    request=VehicleConfigSerializer,
    responses={200: VehicleConfigSerializer},
    description=(
        "Validate vehicle configuration. This endpoint is stateless; "
        "send the configuration in the optimization request to use it."
    ),
)
@api_view(["GET", "POST"])
def vehicle_config_api(request):
    if request.method == "GET":
        return Response({
            "success": True,
            "vehicle": DEFAULT_VEHICLE,
            "note": (
                "These are default values. Vehicle settings are not "
                "persisted between requests."
            ),
        })

    serializer = VehicleConfigSerializer(data=request.data)

    if not serializer.is_valid():
        return _error(
            "Invalid vehicle configuration.",
            status.HTTP_400_BAD_REQUEST,
            serializer.errors,
        )

    return Response({
        "success": True,
        "vehicle": serializer.validated_data,
        "note": (
            "Configuration validated. Include this vehicle object "
            "in POST /api/v1/optimize/ to apply it."
        ),
    })
