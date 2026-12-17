
import json
import logging

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

from routing.osm_service import (
    geocode_location,
    get_driving_route,
)
from routing.ors_service import ORSServiceError
from stations.spatial import get_route_station_candidates

from optimizer.services import optimize_fuel_stops


logger = logging.getLogger(__name__)


@csrf_exempt
def optimize_route(request):
    """
    POST /api/route/

    Example:
    {
        "start": "New York, NY, USA",
        "finish": "Los Angeles, CA, USA"
    }
    """

    if request.method != "POST":
        return JsonResponse(
            {
                "success": False,
                "error": "Only POST requests are supported.",
            },
            status=405,
        )

    try:
        data = json.loads(request.body)

    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse(
            {
                "success": False,
                "error": "Invalid JSON request body.",
            },
            status=400,
        )

    if not isinstance(data, dict):
        return JsonResponse(
            {
                "success": False,
                "error": "Request body must be a JSON object.",
            },
            status=400,
        )

    start_name = data.get("start")
    finish_name = data.get("finish")

    if not isinstance(start_name, str) or not start_name.strip():
        return JsonResponse(
            {
                "success": False,
                "error": "A valid start location is required.",
            },
            status=400,
        )

    if not isinstance(finish_name, str) or not finish_name.strip():
        return JsonResponse(
            {
                "success": False,
                "error": "A valid finish location is required.",
            },
            status=400,
        )

    start_name = " ".join(start_name.split())
    finish_name = " ".join(finish_name.split())

    try:
        # 1. Geocode start and destination.
        start = geocode_location(start_name)
        finish = geocode_location(finish_name)

        if start is None or finish is None:
            raise ORSServiceError(
                "No coordinates found for the start or finish location."
            )

        # 2. Calculate the OSRM driving route.
        route = get_driving_route(start, finish)

        coordinates = route.get("coordinates", [])
        geometry = route.get("geometry")

        if not coordinates or len(coordinates) < 2:
            return JsonResponse(
                {
                    "success": False,
                    "error": "Routing service returned incomplete geometry.",
                },
                status=502,
            )

        # 3. Query pre-geocoded stations in the route corridor.
        stations = get_route_station_candidates(
            coordinates,
            route_states=None,
            max_detour_miles=15,
        )

        # 5. Run DP optimization.
        # The optimizer itself projects stations onto the route.
        optimization = optimize_fuel_stops(
            route,
            stations,
        )

        if not optimization.get("success"):
            return JsonResponse(
                {
                    "success": False,
                    "error": optimization.get(
                        "message",
                        "No feasible fuel-stop plan was found.",
                    ),
                    "start": start,
                    "finish": finish,
                    "candidate_station_count": (
                        optimization.get("candidate_station_count", 0)
                    ),
                    "optimization": optimization,
                },
                status=422,
            )

        # 6. Build the response.
        distance_miles = route["distance_miles"]
        duration_minutes = route["duration_minutes"]

        return JsonResponse(
            {
                "success": True,

                "start": {
                    "input": start_name,
                    **start,
                },

                "finish": {
                    "input": finish_name,
                    **finish,
                },

                "route": {
                    "distance_miles": round(distance_miles, 2),
                    "distance_meters": route.get("distance_meters"),
                    "duration_minutes": round(duration_minutes, 2),
                    "duration_seconds": route.get("duration_seconds"),
                    "profile": route.get("profile", "driving-car"),
                    "provider": route.get("provider"),
                    "geojson": geometry,
                },

                "candidate_station_count": (
                    optimization["candidate_station_count"]
                ),

                "optimization": optimization,

                "vehicle": {
                    "fuel_economy_mpg": 10,
                    "tank_capacity_gallons": 50,
                    "maximum_range_miles": 500,
                    "maximum_station_detour_miles": 15,
                    "starting_tank": "Full",
                },
            },
            json_dumps_params={"indent": 2},
        )

    except ORSServiceError as error:
        logger.warning("Map provider error: %s", error)

        return JsonResponse(
            {
                "success": False,
                "error": "A free map provider request failed.",
                "details": str(error),
            },
            status=502,
        )

    except ValueError as error:
        return JsonResponse(
            {
                "success": False,
                "error": str(error),
            },
            status=422,
        )

    except Exception:
        logger.exception("Unexpected fuel optimizer error")

        return JsonResponse(
            {
                "success": False,
                "error": "An internal error occurred while optimizing the route.",
            },
            status=500,
        )
