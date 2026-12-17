
from django.urls import path

from .v1_views import (
    route_api,
    station_list_api,
    nearby_stations_api,
    along_route_stations_api,
    optimize_api,
    vehicle_config_api,
)


def health_check(request):
    from django.http import JsonResponse

    return JsonResponse({
        "success": True,
        "message": "Fuel Route Optimizer API is running.",
        "version": "1.0.0",
    })


urlpatterns = [
    path("health/", health_check, name="api-v1-health"),

    path("route/", route_api, name="api-v1-route"),

    path("stations/", station_list_api, name="api-v1-stations"),
    path(
        "stations/nearby/",
        nearby_stations_api,
        name="api-v1-nearby-stations",
    ),
    path(
        "stations/along-route/",
        along_route_stations_api,
        name="api-v1-along-route-stations",
    ),

    path("optimize/", optimize_api, name="api-v1-optimize"),

    path(
        "vehicle/config/",
        vehicle_config_api,
        name="api-v1-vehicle-config",
    ),
]
