"use strict";

const initialMapCenter = [39.5, -98.35];
const map = L.map("map").setView(initialMapCenter, 4);

window.addEventListener("fuel-route:planner-shown", () => {
    map.invalidateSize({ pan: false });
    map.setView(initialMapCenter, 4, { animate: false });
});

const tileSources = [
    {
        url: "https://tile.openstreetmap.de/{z}/{x}/{y}.png",
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>'
    },
    {
        url: "https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}",
        attribution: 'Tiles &copy; <a href="https://www.esri.com/">Esri</a> — Sources: Esri, HERE, Garmin, USGS, Intermap, INCREMENT P, NRCan, Esri Japan, METI, Esri China (Hong Kong), Esri Korea, Esri (Thailand), NGCC, &copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>, and the GIS User Community'
    }
];

const mapNotice = document.getElementById("mapNotice");
let tileSourceIndex = 0;
let tileErrorCount = 0;
let tileLayer;

function showMapNotice(message) {
    mapNotice.textContent = message;
    mapNotice.classList.add("visible");
}

function hideMapNotice() {
    mapNotice.textContent = "";
    mapNotice.classList.remove("visible");
}

function loadTileSource(index) {
    tileSourceIndex = index;
    tileErrorCount = 0;

    const source = tileSources[index];
    const nextLayer = L.tileLayer(source.url, {
        maxZoom: 19,
        attribution: `${source.attribution} | Routing &copy; <a href="https://project-osrm.org/">OSRM</a>`
    });

    nextLayer.on("tileload", () => {
        if (tileLayer === nextLayer) hideMapNotice();
    });
    nextLayer.on("tileerror", () => {
        if (tileLayer !== nextLayer) return;

        tileErrorCount += 1;
        if (tileErrorCount < 3) return;

        if (tileSourceIndex + 1 < tileSources.length) {
            map.removeLayer(nextLayer);
            loadTileSource(tileSourceIndex + 1);
            return;
        }

        showMapNotice(
            "Map imagery is unavailable right now. Route lines and stops will still display."
        );
    });

    tileLayer = nextLayer;
    tileLayer.addTo(map);
}

loadTileSource(0);

let routeLayer = null;
let startMarker = null;
let finishMarker = null;
let stationMarkers = [];

const form = document.getElementById("routeForm");
const button = document.getElementById("optimizeButton");
const statusElement = document.getElementById("mapStatus");
const errorElement = document.getElementById("errorMessage");

function setStatus(message) {
    statusElement.textContent = message;
}

function showError(message) {
    errorElement.textContent = message;
    errorElement.classList.add("visible");
}

function clearError() {
    errorElement.textContent = "";
    errorElement.classList.remove("visible");
}

function clearMap() {
    if (routeLayer) map.removeLayer(routeLayer);
    if (startMarker) map.removeLayer(startMarker);
    if (finishMarker) map.removeLayer(finishMarker);

    stationMarkers.forEach(marker => map.removeLayer(marker));

    routeLayer = null;
    startMarker = null;
    finishMarker = null;
    stationMarkers = [];
}

function money(value) {
    const number = Number(value);
    return Number.isFinite(number) ? "$" + number.toFixed(2) : "--";
}

function getRouteGeoJSON(data) {
    const route = data.route || {};

    const possible = [
        route.geojson,
        route.route_geojson,
        route.geometry,
        data.route_geojson,
        data.geojson
    ];

    for (const value of possible) {
        if (!value) continue;

        if (value.type === "FeatureCollection" ||
            value.type === "Feature") {
            return value;
        }

        if (value.type === "LineString") {
            return {
                type: "Feature",
                properties: {},
                geometry: value
            };
        }

        if (value.geometry &&
            value.geometry.type === "LineString") {
            return value;
        }
    }

    // Support raw [longitude, latitude] route coordinates.
    const coordinates = route.coordinates || data.coordinates;

    if (Array.isArray(coordinates) && coordinates.length >= 2) {
        return {
            type: "Feature",
            properties: {},
            geometry: {
                type: "LineString",
                coordinates: coordinates
            }
        };
    }

    return null;
}

function getStops(data) {
    const optimization = data.optimization || {};

    if (Array.isArray(optimization.stops)) return optimization.stops;
    if (Array.isArray(optimization.fuel_stops)) return optimization.fuel_stops;
    if (Array.isArray(data.fuel_stops)) return data.fuel_stops;
    if (Array.isArray(data.stops)) return data.stops;

    return [];
}

function stationFromStop(stop) {
    return stop.station || stop.fuel_station || stop;
}

function stationCoordinates(stop) {
    const station = stationFromStop(stop);

    if (Array.isArray(station.coordinates) &&
        station.coordinates.length >= 2) {
        return [
            Number(station.coordinates[1]),
            Number(station.coordinates[0])
        ];
    }

    const lat = Number(station.latitude ?? station.lat);
    const lon = Number(station.longitude ?? station.lon ?? station.lng);

    if (
        Number.isFinite(lat) &&
        Number.isFinite(lon) &&
        lat >= -90 && lat <= 90 &&
        lon >= -180 && lon <= 180
    ) {
        return [lat, lon];
    }

    return null;
}

function escapeHTML(value) {
    return String(value).replace(/[&<>"']/g, character => ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#039;"
    })[character]);
}

function drawRoute(data, start, finish) {
    const geojson = getRouteGeoJSON(data);

    if (!geojson) {
        throw new Error("The API did not return route geometry.");
    }

    routeLayer = L.geoJSON(geojson, {
        style: {
            color: "#d17a1d",
            weight: 4,
            opacity: 0.95
        }
    }).addTo(map);

    const bounds = routeLayer.getBounds();

    if (!bounds.isValid()) {
        throw new Error("The route geometry is empty.");
    }

    let coordinates;

    if (geojson.type === "FeatureCollection") {
        const feature = geojson.features.find(
            item => item.geometry?.type === "LineString"
        );
        coordinates = feature?.geometry?.coordinates;
    } else if (geojson.type === "Feature") {
        coordinates = geojson.geometry?.coordinates;
    } else {
        coordinates = geojson.coordinates;
    }

    if (!coordinates || coordinates.length < 2) {
        throw new Error("The route has insufficient coordinates.");
    }

    const first = coordinates[0];
    const last = coordinates[coordinates.length - 1];

    const startIcon = L.divIcon({
        html: '<div style="background:#24425e;width:15px;height:15px;border-radius:50%;border:3px solid #fcfdfe;box-shadow:0 1px 5px #1d2b3966"></div>',
        className: "",
        iconSize: [15, 15],
        iconAnchor: [7, 7]
    });

    const finishIcon = L.divIcon({
        html: '<div style="background:#d17a1d;width:15px;height:15px;border-radius:50%;border:3px solid #fcfdfe;box-shadow:0 1px 5px #1d2b3966"></div>',
        className: "",
        iconSize: [15, 15],
        iconAnchor: [7, 7]
    });

    startMarker = L.marker([first[1], first[0]], {
        icon: startIcon
    }).addTo(map).bindPopup(`<strong>Start:</strong> ${escapeHTML(start)}`);

    finishMarker = L.marker([last[1], last[0]], {
        icon: finishIcon
    }).addTo(map).bindPopup(`<strong>Destination:</strong> ${escapeHTML(finish)}`);

    map.fitBounds(bounds, { padding: [40, 40] });
}

function renderStops(stops) {
    const list = document.getElementById("stationList");
    list.replaceChildren();

    document.getElementById("stationHeading").textContent =
        `${stops.length} Recommended Fuel Stop${stops.length === 1 ? "" : "s"}`;

    stops.forEach((stop, index) => {
        const station = stationFromStop(stop);
        const name = station.name || station.station_name || "Fuel station";
        const city = station.city || "";
        const state = station.state || "";
        const price = station.price_per_gallon ?? stop.price_per_gallon;
        const gallons = stop.gallons_to_buy ?? stop.gallons;
        const mile = stop.mile_marker ?? stop.route_mile;

        const card = document.createElement("div");
        card.className = "station-card";

        const title = document.createElement("strong");
        title.textContent = `Stop ${index + 1}: ${name}`;
        card.appendChild(title);

        const location = document.createElement("p");
        location.textContent = ` — ${[city, state].filter(Boolean).join(", ")}`;
        card.appendChild(location);

        if (price !== undefined && price !== null) {
            const priceText = document.createElement("p");
            priceText.textContent = ` | ${money(price)}/gal`;
            card.appendChild(priceText);
        }

        if (mile !== undefined && mile !== null) {
            const mileText = document.createElement("p");
            mileText.textContent = ` | Mile ${mile}`;
            card.appendChild(mileText);
        }

        list.appendChild(card);

        const position = stationCoordinates(stop);

        if (position) {
            const marker = L.marker(position).addTo(map);

            marker.bindPopup(
                `<strong>${escapeHTML(name)}</strong><br>` +
                `${escapeHTML([city, state].filter(Boolean).join(", "))}<br>` +
                `Price: ${price == null ? "--" : money(price) + "/gal"}` +
                (gallons == null ? "" : `<br>Purchase: ${escapeHTML(gallons)} gallons`)
            );

            stationMarkers.push(marker);
        }
    });

    if (!stops.length) {
        list.innerHTML = '<p class="muted">No fuel stops were recommended.</p>';
    }
}

function updateSummary(data) {
    const route = data.route || {};
    const optimization = data.optimization || {};
    const stops = getStops(data);

    const distance =
        route.distance_miles ??
        data.distance_miles ??
        (route.distance_meters ? route.distance_meters / 1609.344 : null);

    const duration =
        route.duration_minutes ??
        data.duration_minutes ??
        (route.duration_seconds ? route.duration_seconds / 60 : null);

    const cost = Object.prototype.hasOwnProperty.call(
        optimization,
        "estimated_trip_fuel_cost"
    )
        ? optimization.estimated_trip_fuel_cost
        : optimization.total_fuel_cost ??
          optimization.fuel_cost ??
          data.total_fuel_cost;

    const stopSpend =
        optimization.additional_stop_spend ??
        optimization.total_fuel_cost ??
        data.total_fuel_cost;

    const gallons =
        optimization.total_gallons ??
        optimization.gallons_purchased ??
        data.total_gallons;

    document.getElementById("distance").textContent =
        distance == null ? "--" : `${Number(distance).toFixed(1)} mi`;

    document.getElementById("duration").textContent =
        duration == null ? "--" : `${(Number(duration) / 60).toFixed(1)} h`;

    document.getElementById("fuelCost").textContent =
        cost == null ? "--" : money(cost);

    document.getElementById("stopSpend").textContent =
        stopSpend == null ? "--" : money(stopSpend);

    document.getElementById("gallons").textContent =
        gallons == null ? "--" : Number(gallons).toFixed(2);

    document.getElementById("fuelStops").textContent = stops.length;
    renderTripGuidance(data, distance, duration, stops);
}

function renderTripGuidance(data, distance, duration, stops) {
    const tripFacts = document.getElementById("tripFacts");
    const aiSummary = document.getElementById("aiSummary");
    const optimization = data.optimization || {};
    const start = data.start?.label || data.start?.input || "Start";
    const finish = data.finish?.label || data.finish?.input || "Destination";
    const tripCost = optimization.estimated_trip_fuel_cost;
    const stopSpend = optimization.additional_stop_spend;
    const tripCostText = tripCost == null
        ? "unavailable from local fuel prices"
        : money(tripCost);
    const stopSpendText = stopSpend == null ? "--" : money(stopSpend);
    const distanceText = distance == null
        ? "--"
        : `${Number(distance).toFixed(1)} miles`;
    const durationText = duration == null
        ? "--"
        : `${(Number(duration) / 60).toFixed(1)} hours`;

    tripFacts.textContent =
        `${start} to ${finish}: ${distanceText}, about ${durationText}. ` +
        `Estimated trip fuel cost (including the starting tank): ${tripCostText}. ` +
        `Additional fuel bought at ${stops.length} stop${stops.length === 1 ? "" : "s"}: ${stopSpendText}.`;

    const explanation = data.ai_summary || {};
    aiSummary.classList.toggle("unavailable", !explanation.available);
    aiSummary.textContent = explanation.available
        ? explanation.text
        : `AI guidance unavailable: ${explanation.error || "The AI provider did not return an explanation."}`;
}

function apiError(data, status) {
    if (typeof data.error === "string") return data.error;
    if (data.error?.message) return data.error.message;
    if (data.message) return data.message;
    if (data.detail) return data.detail;

    return `Request failed with HTTP ${status}. Check the Django server output.`;
}

form.addEventListener("submit", async event => {
    event.preventDefault();

    const start = document.getElementById("start").value.trim();
    const finish = document.getElementById("finish").value.trim();

    if (!start || !finish) {
        showError("Please enter both locations.");
        return;
    }

    clearError();
    clearMap();
    button.disabled = true;
    button.textContent = "Calculating...";
    setStatus("Planning route");

    try {
        const response = await fetch("/api/v1/optimize/", {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                "Accept": "application/json"
            },
            body: JSON.stringify({
                start,
                finish,
                profile: "driving-car",
                vehicle: {
                    mpg: 10,
                    tank_capacity_gallons: 50,
                    max_range_miles: 500,
                    max_detour_miles: 15
                }
            })
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(apiError(data, response.status));
        }

        drawRoute(data, start, finish);

        const stops = getStops(data);
        renderStops(stops);
        updateSummary(data);

        setStatus("Route ready");

    } catch (error) {
        console.error("Fuel Route Optimizer:", error);
        showError(error.message);
        setStatus("Request failed");
    } finally {
        button.disabled = false;
        button.textContent = "Plan Route";
    }
});

["start", "finish"].forEach(id => {
    document.getElementById(id).addEventListener("keydown", event => {
        if (event.key === "Enter") {
            form.requestSubmit();
        }
    });
});
