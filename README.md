# Fuel Route Optimizer

A Django REST API and Leaflet map for planning a driving route and choosing cost-effective fuel stops. It uses the supplied fuel-price CSV, supports US and Canadian station regions, and assumes a full tank at the start of the trip.

## Features

- Accepts start and finish place names or addresses.
- Returns a driving route as GeoJSON, distance, and duration.
- Recommends fuel stations along the route using the imported price data.
- Uses a dynamic-programming optimizer to minimize en-route fuel purchase cost while respecting vehicle range and station detours.
- Reports estimated fuel consumption cost for the trip and additional cash spent at recommended stops separately.
- Renders the route and recommended stations on the included Leaflet map.
- Uses cached Photon geocoding and OSRM routing. An uncached optimization request makes at most two forward-geocoding requests and one route request; route-region lookup and station geocoding do not happen in the request path.

## Requirements

- Python 3.10 or later
- `pip`
- Network access to Photon and OSRM for uncached location and route requests

The public Photon and OSRM endpoints are intended for reasonable, low-volume use and are best-effort services. They have no availability or performance SLA. For production or higher traffic, use a hosted provider with an appropriate plan or operate your own instances.

## Local setup

From the project directory:

```bash
python3 -m venv venv
source venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
cp .env.example .env
python manage.py migrate
```

On Windows PowerShell, activate the environment with:

```powershell
.\venv\Scripts\Activate.ps1
```

Set a unique `DJANGO_SECRET_KEY` in `.env` before deployment. `DJANGO_DEBUG=True`, local hosts, and disabled API-key enforcement are development defaults. For a deployment, turn debug off, configure `DJANGO_ALLOWED_HOSTS`, and set `API_REQUIRE_KEY=true` with a private `API_ACCESS_KEY`. HTTPS redirects, HSTS, and secure session/CSRF cookies default on when `DJANGO_DEBUG=False`; only disable them when your local development server does not use HTTPS. If TLS terminates at a trusted reverse proxy, configure Django's `SECURE_PROXY_SSL_HEADER` only for that known proxy.

`MAPS_CONTACT_EMAIL` is optional and is appended to the identifying User-Agent sent by the server to Photon and OSRM.

## Fuel price data

The repository includes `fuel-prices-for-be-assessment.csv` and a cleaned derivative named `fuel-prices-cleaned.csv`. The CSV contains US states and Canadian provinces/territories, fuel prices, and station addresses; it does not contain station coordinates.

To regenerate and validate the cleaned dataset:

```bash
python clean_fuel_csv.py
```

Preview the database import, then import the cleaned file:

```bash
python manage.py import_fuel_csv --file fuel-prices-cleaned.csv --dry-run
python manage.py import_fuel_csv --file fuel-prices-cleaned.csv
```

The import command defaults to `fuel-prices-cleaned.csv`. It updates matching station prices while preserving existing station coordinates. The optimizer only considers stations that already have coordinates; missing coordinates are skipped rather than looked up while a trip is being planned.

Optional: geocode stations with missing coordinates as a separate data-preparation task. This can make many requests and is not part of the per-trip three-request limit:

```bash
python manage.py geocode_stations --dry-run
python manage.py geocode_stations --limit 20
python manage.py geocode_stations
```

The command defaults to a one-second delay between requests. Follow the geocoder's acceptable-use policy and avoid repeatedly geocoding unchanged records. The price values are only as current as the CSV you import; this application does not fetch live fuel prices.

## Run the application

```bash
python manage.py runserver
```

Open the map at <http://127.0.0.1:8000/> (also available at <http://127.0.0.1:8000/api/map/>). API documentation is available at <http://127.0.0.1:8000/api/docs/> and the health check at <http://127.0.0.1:8000/api/v1/health/>.

The landing page includes prototype-only access: enter a valid-format email address and any non-empty password to open the planner. This is a client-side demonstration gate, not real authentication; credentials are not verified, stored, or sent to the server. Do not rely on it to protect private data or APIs.

## Optimize route API

`POST /api/v1/optimize/`

Example:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/optimize/ \
  -H 'Content-Type: application/json' \
  -d '{
    "start": "Austin, TX, USA",
    "finish": "Denver, CO, USA",
    "vehicle": {
      "mpg": 10,
      "tank_capacity_gallons": 50,
      "max_range_miles": 500,
      "max_detour_miles": 15
    }
  }'
```

Include a city and state/province (and country for ambiguous place names) to make geocoding more precise. The `vehicle` object is optional. Its defaults are 10 MPG, a 50-gallon tank, a 500-mile maximum range, and a 15-mile maximum one-way station detour. The effective range is the lower of `max_range_miles` and `tank_capacity_gallons * mpg`.

The successful response includes:

- `route.geometry`: GeoJSON `LineString` coordinates in `[longitude, latitude]` order.
- `route.distance_miles` and `route.duration_minutes`.
- `optimization.stops`: recommended stations, price, coordinates, route position, and amount/cost to buy at each stop.
- `optimization.estimated_trip_fuel_cost`: estimated cost of all fuel consumed on the trip, including fuel burned from the assumed full starting tank.
- `optimization.additional_stop_spend` (also retained as `total_fuel_cost`): estimated cash paid for fuel purchased at the recommended stops.
- `optimization.total_gallons_consumed` and `optimization.total_gallons` (gallons purchased at stops).

The starting tank's historical purchase price is unknown. To make the full-trip consumption cost estimate reproducible, the API values consumed fuel at the weighted average price of planned stop purchases; if no stop is needed, it uses the lowest-priced candidate station on the route. `additional_stop_spend` is the separately reported purchase cost at the planned stops and excludes fuel already in the starting tank. These are estimates based on the CSV prices, not a live quote.

Geometry is thinned to at most 500 points by default to keep responses small. Send `"include_full_geometry": true` to request all route points, or set `geometry_max_points` between 10 and 2000.

### AI trip guidance

The optimization response includes `ai_summary`, a short Gemini-generated explanation based on the returned OSRM road maneuvers and the optimizer's recommended fuel stops. Fuel prices and cost figures remain calculated by the application; Gemini only explains those results. If Gemini is not configured or is unavailable, the route and fuel plan still succeed, `ai_summary.available` is `false`, and the map shows a configuration/provider message.

To enable it:

1. Create a key in [Google AI Studio](https://aistudio.google.com/apikey).
2. Set the key and free-tier model in the server-side `.env` file:

   ```dotenv
   GEMINI_API_KEY=your-new-key
   GEMINI_MODEL=gemini-3.5-flash-lite
   ```

3. Restart Django so it loads the new environment settings.

Google describes [Gemini 3.5 Flash-Lite](https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite) as a low-latency model, and its [Gemini API pricing](https://ai.google.dev/gemini-api/docs/pricing) lists free input and output tokens on the Free tier. Free usage has rate and quota limits, availability can depend on project eligibility, and Google may use free-tier prompts and responses to improve its products. Check current terms before sending trip locations.

The key is sent only from Django to Google in an HTTP header. Never put it in `map.js`, a template, a URL, a public repository, or chat. Prefer the ignored local `.env` file over storing keys in shell startup files. If a key has been exposed, revoke it and create a replacement. Gemini requests use the model's `low` thinking level to reduce latency and wait up to 50 seconds for a response. One uncached request makes one additional Gemini API call; responses are cached for an hour. The route and fuel calculations do not depend on Gemini.

## Other API endpoints

- `POST /api/v1/route/` — return a route without fuel optimization.
- `POST /api/v1/stations/along-route/` — list station candidates along a route.
- `GET /api/v1/stations/` — search imported station records.
- `GET /api/v1/stations/nearby/?latitude=...&longitude=...` — find nearby stations.
- `GET /api/v1/vehicle/config/` — show default vehicle assumptions.
- `GET /api/schema/`, `GET /api/docs/`, `GET /api/redoc/` — OpenAPI schema and UI.

## Postman API collection

The importable collection at [`postman/Fuel-Route-Optimizer.postman_collection.json`](./postman/Fuel-Route-Optimizer.postman_collection.json) exercises the existing Django API; Postman sends and tests the requests, while Django implements and serves the endpoints. It includes a health check, default and submitted vehicle configuration, route calculation, stations along a route, fuel-stop optimization, invalid-request validation, station search, and nearby-station search. Post-response checks verify status codes and key response fields, including the optimization endpoint's documented infeasible-plan response. Start the local server with `python manage.py runserver`, import the collection into Postman, and use the Collection Runner to run its requests and view the checks. Set its `baseUrl` variable if the server uses a different address. If `API_REQUIRE_KEY=true`, add the `X-API-Key` header in Postman using the local `API_ACCESS_KEY`; do not store or export real keys in the collection.

## Map and routing providers

- [Photon](https://github.com/komoot/photon) provides forward geocoding from OpenStreetMap data. The API endpoint used is `https://photon.komoot.io/api/`.
- [OSRM](https://project-osrm.org/) returns the driving route and GeoJSON geometry. This project uses the public demo endpoint `https://router.project-osrm.org/`.
- [OpenStreetMap Germany](https://www.openstreetmap.de/) tiles are used as the primary browser basemap, with Esri World Street Map tiles as a fallback. The primary OSM tiles need no API key; both layers display attribution. CARTO currently requires an API key and is not used by default. If both tile services fail or block requests, route and stop overlays still render on the map canvas with an availability notice.

The application caches successful geocoding and route results for one hour in Django's local-memory cache. Cache entries are process-local and are not shared across multiple workers. Cache hits reduce calls; a first-time optimization with two text locations uses two Photon requests and one OSRM request. Database filtering and fuel-stop optimization are local.

Public services can rate-limit or change availability without notice. Respect their usage policies, show required attribution, and do not treat public endpoints as guaranteed infrastructure. For sustained traffic, switch to an appropriate hosted service or self-host the providers.

## Development checks

```bash
python manage.py check
python manage.py test api.tests optimizer.tests routing.tests
```
