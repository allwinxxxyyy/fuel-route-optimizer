
import json

import requests

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

from routing.services import (
    geocode_location,
    get_driving_route,
    get_route_states,
    prepare_route_stations,
)

from optimizer.services import (
    find_route_candidates,
    optimize_fuel_stops,
)


@csrf_exempt
def optimize_route(request):

    if request.method != "POST":
        return JsonResponse(
            {
                "error": "Only POST requests are supported."
            },
            status=405,
        )

    try:

        data = json.loads(request.body)

        start_name = data.get("start")
        finish_name = data.get("finish")

        if not start_name or not finish_name:
            return JsonResponse(
                {
                    "error": (
                        "Both start and finish locations "
                        "are required."
                    )
                },
                status=400,
            )

        # 1. Geocode start and finish.
        start = geocode_location(start_name)
        finish = geocode_location(finish_name)

        if start is None or finish is None:
            raise ValueError(
                "No coordinates found for the start or finish location."
            )

        # 2. Get the driving route.
        route = get_driving_route(start, finish)

        coordinates = route["geometry"]

        # 3. Identify states crossed by the route.
        route_states = get_route_states(coordinates)

        if not route_states:
            return JsonResponse(
                {
                    "error": (
                        "Could not identify the US states "
                        "along this route."
                    )
                },
                status=422,
            )

        # 4. Get fuel stations in those states.
        stations = prepare_route_stations(route_states)

        # 5. Find stations close to the driving route.
        candidates = find_route_candidates(
            stations,
            coordinates,
        )

        if not candidates:
            return JsonResponse(
                {
                    "error": (
                        "No geocoded fuel stations were found "
                        "within 15 miles of this route. "
                        "Try another route or geocode more stations."
                    ),
                    "route_states": route_states,
                },
                status=422,
            )

        # 6. Optimize fuel purchases.
        result = optimize_fuel_stops(
            route["distance_miles"],
            candidates,
        )

        return JsonResponse(
            {
                "success": True,

                "start": {
                    "name": start_name,
                    **start,
                },

                "finish": {
                    "name": finish_name,
                    **finish,
                },

                "route": {
                    "distance_miles": round(
                        route["distance_miles"], 2
                    ),
                    "duration_minutes": round(
                        route["duration_minutes"], 2
                    ),

                    "geojson": {
                        "type": "LineString",
                        "coordinates": coordinates,
                    },
                },

                "route_states": route_states,

                "candidate_station_count": len(candidates),

                **result,

                "optimization_note": (
                    "Fuel optimization starts with a full tank. "
                    "Station detours are estimated using straight-line "
                    "distance from the driving route. Fuel purchases "
                    "are calculated in 0.5-gallon increments."
                ),
            },
            json_dumps_params={"indent": 2},
        )

    except json.JSONDecodeError:

        return JsonResponse(
            {"error": "Invalid JSON request body."},
            status=400,
        )

    except requests.RequestException as error:

        return JsonResponse(
            {
                "error": "An external mapping service failed.",
                "details": str(error),
            },
            status=502,
        )

    except ValueError as error:

        return JsonResponse(
            {"error": str(error)},
            status=422,
        )

    except Exception as error:

        return JsonResponse(
            {
                "error": "Internal server error.",
                "details": str(error),
            },
            status=500,
        )
