from django.urls import include, path

from .views import optimize_route
from .map_views import map_page


urlpatterns = [
    path("route/", optimize_route, name="optimize-route"),
    path("optimize/", optimize_route, name="optimize-route-legacy"),
    path("map/", map_page, name="map_page"),
    path("v1/", include("api.v1_urls")),
]
