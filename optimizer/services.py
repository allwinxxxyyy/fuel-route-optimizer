
import math

# Default vehicle configuration. These values are used when
# the API request does not provide custom vehicle settings.
MAX_RANGE_MILES = 500
FUEL_ECONOMY_MPG = 10
TANK_CAPACITY_GALLONS = 50
MAX_STATION_DETOUR_MILES = 15

# One DP fuel unit represents one mile of driving range.
FUEL_STEP_MILES = 1


def haversine(lat1, lon1, lat2, lon2):
    """Calculate straight-line distance between coordinates in miles."""
    radius = 3958.8

    lat1, lon1, lat2, lon2 = map(
        math.radians, [lat1, lon1, lat2, lon2]
    )

    dlat = lat2 - lat1
    dlon = lon2 - lon1

    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(lat1)
        * math.cos(lat2)
        * math.sin(dlon / 2) ** 2
    )

    return 2 * radius * math.asin(
        math.sqrt(min(1.0, a))
    )


def route_coordinates(route):
    """Accept a coordinate list or a route dictionary."""
    if isinstance(route, list):
        return route

    if not isinstance(route, dict):
        raise ValueError("Invalid route format.")

    geometry = route.get("geometry", {})

    if isinstance(geometry, dict):
        return geometry.get("coordinates", [])

    return geometry


def build_route_distances(coordinates):
    """Calculate cumulative distance along the route."""
    if not isinstance(coordinates, (list, tuple)) or len(coordinates) < 2:
        raise ValueError("Route must contain at least two coordinates.")

    cumulative = [0.0]

    for i in range(1, len(coordinates)):
        lon1, lat1 = coordinates[i - 1]
        lon2, lat2 = coordinates[i]

        distance = haversine(lat1, lon1, lat2, lon2)
        cumulative.append(cumulative[-1] + distance)

    return cumulative


def project_station_onto_route(station, coordinates, cumulative):
    """Find a station's nearest position on the route."""
    lat = float(station_value(station, "latitude"))
    lon = float(station_value(station, "longitude"))

    best_distance = float("inf")
    best_position = None

    for i in range(len(coordinates) - 1):
        lon1, lat1 = coordinates[i]
        lon2, lat2 = coordinates[i + 1]

        reference_lat = math.radians((lat1 + lat2 + lat) / 3)

        x_scale = 69.172 * math.cos(reference_lat)
        y_scale = 69.0

        ax, ay = lon1 * x_scale, lat1 * y_scale
        bx, by = lon2 * x_scale, lat2 * y_scale
        px, py = lon * x_scale, lat * y_scale

        dx = bx - ax
        dy = by - ay

        length_squared = dx * dx + dy * dy

        if length_squared == 0:
            fraction = 0.0
        else:
            fraction = (
                ((px - ax) * dx + (py - ay) * dy)
                / length_squared
            )
            fraction = max(0.0, min(1.0, fraction))

        projected_lat = lat1 + fraction * (lat2 - lat1)
        projected_lon = lon1 + fraction * (lon2 - lon1)

        distance = haversine(
            lat, lon, projected_lat, projected_lon
        )

        if distance < best_distance:
            best_distance = distance
            segment_distance = cumulative[i + 1] - cumulative[i]

            best_position = (
                cumulative[i] + fraction * segment_distance
            )

    return best_position, best_distance


def station_value(station, field):
    """Read a field from either a model instance or dictionary."""
    if isinstance(station, dict):
        return station.get(field)

    return getattr(station, field, None)


def prepare_route_stations(
    route,
    stations,
    max_detour_miles=MAX_STATION_DETOUR_MILES,
):
    """Project stations onto a route and retain nearby candidates."""
    coordinates = route_coordinates(route)
    cumulative = build_route_distances(coordinates)

    candidates = []

    for station in stations:
        latitude = station_value(station, "latitude")
        longitude = station_value(station, "longitude")
        price = station_value(station, "price_per_gallon")

        if latitude is None or longitude is None or price is None:
            continue

        try:
            price = float(price)

            if not math.isfinite(price) or price <= 0:
                continue

            position, lateral = project_station_onto_route(
                station, coordinates, cumulative
            )

            if lateral > max_detour_miles:
                continue

            candidates.append({
                "station": station,
                "position": position,
                "lateral": lateral,
                "price": price,
            })

        except (ValueError, TypeError, AttributeError):
            continue

    candidates.sort(
        key=lambda item: (
            item["position"],
            item["lateral"],
            item["price"],
        )
    )

    return candidates


def optimize_fuel_stops(
    route,
    stations,
    mpg=FUEL_ECONOMY_MPG,
    tank_capacity_gallons=TANK_CAPACITY_GALLONS,
    max_range_miles=MAX_RANGE_MILES,
    max_detour_miles=MAX_STATION_DETOUR_MILES,
):
    """
    Dynamic programming fuel optimizer.

    The vehicle starts with a full tank. The algorithm minimizes
    fuel purchases along the route, using station prices and
    approximate straight-line station detours.

    total_fuel_cost covers purchases at planned stops. The estimated
    trip fuel cost additionally values fuel consumed from the starting
    tank using the planned stop price basis.
    """
    # Validate settings even if the function is called outside the API.
    values = [mpg, tank_capacity_gallons, max_range_miles, max_detour_miles]

    try:
        mpg, tank_capacity_gallons, max_range_miles, max_detour_miles = (
            float(value) for value in values
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("Vehicle configuration must contain numbers.") from exc

    if not all(math.isfinite(value) for value in (
        mpg, tank_capacity_gallons, max_range_miles, max_detour_miles
    )):
        raise ValueError("Vehicle configuration must contain finite numbers.")

    if mpg <= 0 or tank_capacity_gallons <= 0 or max_range_miles <= 0:
        raise ValueError("MPG, tank capacity and maximum range must be positive.")

    if max_detour_miles < 0:
        raise ValueError("Maximum detour cannot be negative.")

    # A vehicle cannot travel farther than either its configured
    # maximum range or the range supported by its tank and MPG.
    effective_range = min(
        max_range_miles,
        tank_capacity_gallons * mpg,
    )

    max_fuel = int(effective_range / FUEL_STEP_MILES)

    if max_fuel < 1:
        raise ValueError("Configured vehicle range is too small.")

    coordinates = route_coordinates(route)
    cumulative = build_route_distances(coordinates)
    total_route_distance = cumulative[-1]

    candidates = prepare_route_stations(
        route,
        stations,
        max_detour_miles=max_detour_miles,
    )

    candidates = [
        item for item in candidates
        if 0 <= item["position"] <= total_route_distance
    ]

    nodes = [{
        "type": "start",
        "position": 0.0,
        "lateral": 0.0,
        "price": 0.0,
        "station": None,
    }]

    for candidate in candidates:
        nodes.append({
            "type": "station",
            **candidate,
        })

    nodes.append({
        "type": "destination",
        "position": total_route_distance,
        "lateral": 0.0,
        "price": 0.0,
        "station": None,
    })

    node_count = len(nodes)
    destination_index = node_count - 1

    dp = [
        [float("inf")] * (max_fuel + 1)
        for _ in range(node_count)
    ]

    parent = [
        [None] * (max_fuel + 1)
        for _ in range(node_count)
    ]

    # Start with a full tank.
    dp[0][max_fuel] = 0.0

    for i in range(node_count - 1):
        current = nodes[i]

        if current["type"] == "station":
            price_per_gallon = current["price"]

            best_adjusted_cost = float("inf")
            best_arrival_fuel = None

            departure_costs = [float("inf")] * (max_fuel + 1)
            departure_sources = [None] * (max_fuel + 1)

            # Prefix minimum: choose the cheapest arrival fuel level
            # for every possible departure fuel level.
            for departure_fuel in range(max_fuel + 1):
                arrival_cost = dp[i][departure_fuel]

                if arrival_cost < float("inf"):
                    adjusted_cost = (
                        arrival_cost
                        - departure_fuel
                        * FUEL_STEP_MILES
                        * price_per_gallon / mpg
                    )

                    if adjusted_cost < best_adjusted_cost:
                        best_adjusted_cost = adjusted_cost
                        best_arrival_fuel = departure_fuel

                if best_arrival_fuel is not None:
                    departure_costs[departure_fuel] = (
                        best_adjusted_cost
                        + departure_fuel
                        * FUEL_STEP_MILES
                        * price_per_gallon / mpg
                    )

                    departure_sources[departure_fuel] = best_arrival_fuel

        else:
            departure_costs = dp[i][:]
            departure_sources = list(range(max_fuel + 1))

        for j in range(i + 1, node_count):
            target = nodes[j]

            route_gap = target["position"] - current["position"]

            travel_distance = (
                route_gap
                + current["lateral"]
                + target["lateral"]
            )

            required_fuel = math.ceil(
                travel_distance / FUEL_STEP_MILES
            )

            # Continue, rather than break: a later station can have
            # a smaller detour than the current station.
            if required_fuel > max_fuel:
                continue

            for departure_fuel in range(required_fuel, max_fuel + 1):
                cost = departure_costs[departure_fuel]

                if cost == float("inf"):
                    continue

                remaining_fuel = departure_fuel - required_fuel

                if cost < dp[j][remaining_fuel]:
                    dp[j][remaining_fuel] = cost

                    source_fuel = departure_sources[departure_fuel]

                    bought_miles = (
                        departure_fuel - source_fuel
                        if current["type"] == "station"
                        else 0
                    )

                    parent[j][remaining_fuel] = {
                        "previous_node": i,
                        "previous_fuel": source_fuel,
                        "departure_fuel": departure_fuel,
                        "bought_miles": bought_miles,
                        "travel_miles": required_fuel,
                    }

    final_fuel = min(
        range(max_fuel + 1),
        key=lambda fuel: dp[destination_index][fuel],
    )

    total_cost = dp[destination_index][final_fuel]

    if total_cost == float("inf"):
        return {
            "success": False,
            "message": (
                "No feasible fuel-stop sequence was found. "
                "Check station coordinate coverage and vehicle range."
            ),
            "total_fuel_cost": 0.0,
            "total_gallons": 0.0,
            "stops": [],
            "candidate_station_count": len(candidates),
            "vehicle_config": {
                "mpg": mpg,
                "tank_capacity_gallons": tank_capacity_gallons,
                "max_range_miles": max_range_miles,
                "effective_range_miles": effective_range,
                "max_detour_miles": max_detour_miles,
            },
        }

    # Reconstruct the selected stops from the DP parent pointers.
    stops = []
    node_index = destination_index
    fuel = final_fuel

    while node_index != 0:
        step = parent[node_index][fuel]

        if step is None:
            return {
                "success": False,
                "message": "Could not reconstruct the DP solution.",
                "total_fuel_cost": 0.0,
                "total_gallons": 0.0,
                "stops": [],
                "candidate_station_count": len(candidates),
            }

        previous_node = step["previous_node"]
        previous_fuel = step["previous_fuel"]
        current = nodes[previous_node]

        if current["type"] == "station":
            bought_miles = step["bought_miles"]

            gallons = (
                bought_miles * FUEL_STEP_MILES / mpg
            )

            if gallons > 0:
                station = current["station"]

                stops.append({
                    "opis_id": station_value(station, "opis_id"),
                    "name": station_value(station, "name"),
                    "address": station_value(station, "address"),
                    "city": station_value(station, "city"),
                    "state": station_value(station, "state"),
                    "latitude": station_value(station, "latitude"),
                    "longitude": station_value(station, "longitude"),
                    "price_per_gallon": current["price"],
                    "gallons_to_buy": round(gallons, 3),
                    "fuel_cost": round(gallons * current["price"], 2),
                    "route_position_miles": round(current["position"], 2),
                    "detour_miles_one_way": round(current["lateral"], 2),
                })

        node_index = previous_node
        fuel = previous_fuel

    stops.reverse()

    total_gallons = sum(stop["gallons_to_buy"] for stop in stops)
    estimated_trip_distance = (
        total_route_distance
        + 2 * sum(stop["detour_miles_one_way"] for stop in stops)
    )
    gallons_consumed = estimated_trip_distance / mpg

    purchased_gallons = sum(
        stop["gallons_to_buy"] for stop in stops
    )

    if purchased_gallons:
        price_basis = sum(
            stop["gallons_to_buy"] * stop["price_per_gallon"]
            for stop in stops
        ) / purchased_gallons
    elif candidates:
        price_basis = min(item["price"] for item in candidates)
    else:
        price_basis = None

    estimated_trip_cost = (
        gallons_consumed * price_basis
        if price_basis is not None
        else None
    )

    return {
        "success": True,
        "algorithm": "Dynamic Programming",
        "route_distance_miles": round(total_route_distance, 2),
        "estimated_trip_distance_miles": round(estimated_trip_distance, 2),
        "candidate_station_count": len(candidates),
        "total_stops": len(stops),
        "total_gallons": round(total_gallons, 3),
        "total_fuel_cost": round(total_cost, 2),
        "additional_stop_spend": round(total_cost, 2),
        "total_gallons_consumed": round(gallons_consumed, 3),
        "estimated_trip_fuel_cost": (
            round(estimated_trip_cost, 2)
            if estimated_trip_cost is not None
            else None
        ),
        "trip_fuel_cost_price_basis_per_gallon": (
            round(price_basis, 5)
            if price_basis is not None
            else None
        ),
        "trip_fuel_cost_note": (
            "Estimated trip consumption cost includes fuel burned from "
            "the full starting tank and fuel purchased en route. It uses "
            "the weighted average of planned stop prices, or the lowest "
            "route-candidate price when no stop is needed. Additional stop "
            "spend is reported separately."
        ),
        "remaining_range_miles": round(
            final_fuel * FUEL_STEP_MILES, 2
        ),
        "vehicle_config": {
            "mpg": mpg,
            "tank_capacity_gallons": tank_capacity_gallons,
            "max_range_miles": max_range_miles,
            "effective_range_miles": effective_range,
            "max_detour_miles": max_detour_miles,
            "starting_tank": "Full",
        },
        "stops": stops,
    }


def find_route_candidates(
    route,
    stations,
    max_detour_miles=MAX_STATION_DETOUR_MILES,
):
    """Backward-compatible helper for the API."""
    return prepare_route_stations(
        route,
        stations,
        max_detour_miles=max_detour_miles,
    )
