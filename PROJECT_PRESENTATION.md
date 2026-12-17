# Fuel Route Optimizer: Project Walkthrough

**Presentation length:** about 5–6 minutes at a steady speaking pace  
**Purpose:** explain what the project does, how a request moves through the code, and how the fuel-stop optimizer works.

## Talk track

### 0:00–0:40 — What the project does

“Fuel Route Optimizer is a Django REST application for fuel-aware road-trip planning. A driver enters a start and destination. The system finds a driving route, locates nearby fuel stations, and recommends stops and purchase amounts. A Leaflet map displays the route, stops, distance, driving time, and estimated costs.

The goal is to reduce fuel-purchase cost without recommending stops the vehicle cannot reach or that are too far off-route.”

### 0:40–1:25 — Architecture and station data

“The code is split into Django apps: `api` validates requests and builds responses; `routing` calls map providers; `stations` stores and filters stations; and `optimizer` calculates fuel stops.

Station records contain an identifier, location, price, and optional coordinates. The CSV import command validates data, merges duplicate physical stations, and preserves known coordinates. Missing coordinates can be added separately, so a trip request never geocodes every station.”

### 1:25–2:20 — Follow one request through the API

“The browser sends the locations to `POST /api/v1/optimize/`. `api/v1_urls.py` registers the endpoint and `optimize_api` in `api/v1_views.py` handles it.

Serializers validate locations and optional vehicle settings. The view geocodes both locations with Photon, then requests a driving route from OSRM. Successful routes and geocoding results are cached for one hour.

The response contains GeoJSON, distance, duration, station candidates, and the fuel plan. Invalid input and provider failures return explicit errors.”

### 2:20–4:05 — How station selection and optimization work

“`stations/spatial.py` avoids checking every station against every route point. It samples the route about every ten miles and builds bounding boxes. The database uses these as a quick filter for stations with coordinates.

`optimizer/services.py` then projects each candidate onto the route, measures its along-route position and side detour, removes stations beyond the allowed detour, and sorts the rest in travel order.

The optimizer uses dynamic programming with one-mile range steps. It starts with a full tank. Effective range is the smaller of the configured range and tank capacity multiplied by miles per gallon. At each reachable station, it compares purchase amounts and tracks the lowest cost for each remaining fuel level. Travel cost includes the route gap and detours to and from stations.

If no sequence can reach the destination, the API returns an infeasibility error. Otherwise, parent choices reconstruct the stops and purchase amounts. The response distinguishes estimated fuel consumed over the whole trip—including the starting tank—from extra money spent at recommended stops. Since the starting fuel’s price is unknown, the trip estimate uses planned stop prices as its basis.”

### 4:05–5:00 — User interface and optional guidance

“The frontend template contains the landing page and planner. JavaScript submits the route, draws the map and markers, and updates the summaries. The email/password screen is a prototype gate only: any valid-format email and non-empty password opens the planner; it does not authenticate users or protect the API.

Optional Gemini guidance explains returned route maneuvers and stop choices. All routing and cost calculations remain in the application, and the plan still works without Gemini.”

### 5:00–5:40 — Demo and close

“For the demo, I’ll enter two cities and point out the route, recommended stops, and separate cost totals. I verify the project with `python manage.py check` and `python manage.py test api.tests optimizer.tests routing.tests`.

Prices come from the supplied dataset, not a live feed. Recommendations need station coordinates, and public routing services are best-effort. Overall, the project combines route calculation, spatial filtering, and cost optimization into one fuel-aware plan.”

## Code navigation reference

Use this as a quick guide during questions; it is not part of the spoken script.

| Concern | Main file(s) |
| --- | --- |
| URL registration and API request/response flow | [`config/urls.py`](./config/urls.py), [`api/v1_urls.py`](./api/v1_urls.py), [`api/v1_views.py`](./api/v1_views.py), [`api/serializers.py`](./api/serializers.py) |
| Geocoding, routing, and provider caching | [`routing/osm_service.py`](./routing/osm_service.py) |
| Station schema and route-corridor filtering | [`stations/models.py`](./stations/models.py), [`stations/spatial.py`](./stations/spatial.py) |
| Fuel-stop dynamic programming | [`optimizer/services.py`](./optimizer/services.py) |
| CSV import and optional station geocoding | [`stations/management/commands/import_fuel_csv.py`](./stations/management/commands/import_fuel_csv.py), [`stations/management/commands/geocode_stations.py`](./stations/management/commands/geocode_stations.py) |
| Map UI, prototype access, and Gemini explanation | [`api/templates/api/map.html`](./api/templates/api/map.html), [`api/static/api/map.js`](./api/static/api/map.js), [`api/static/api/auth.js`](./api/static/api/auth.js), [`api/gemini_service.py`](./api/gemini_service.py) |
