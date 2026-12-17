from decimal import Decimal
from unittest.mock import Mock, patch

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings

from api.gemini_service import GeminiServiceError, generate_trip_guidance
from routing.osm_service import get_driving_route
from stations.models import FuelStation


def provider_response(data):
    response = Mock()
    response.json.return_value = data
    response.raise_for_status.return_value = None
    return response


@override_settings(GEMINI_API_KEY="")
class FuelRouteOptimizationApiTests(TestCase):
    def setUp(self):
        cache.clear()
        FuelStation.objects.create(
            opis_id=900001,
            name="Route Test Fuel",
            address="Test Road",
            city="Test City",
            state="TX",
            price_per_gallon=Decimal("3.30"),
            latitude=0,
            longitude=4.35,
        )

    def tearDown(self):
        cache.clear()

    def test_map_page_renders_route_and_cost_fields(self):
        response = self.client.get("/api/map/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="fuelCost"')
        self.assertContains(response, 'id="stopSpend"')

    def test_project_root_renders_the_map(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="landingView"')
        self.assertContains(response, 'id="loginForm"')
        self.assertContains(response, 'id="loginEmail"')
        self.assertContains(response, 'type="email"')
        self.assertContains(response, 'id="loginPassword"')
        self.assertContains(response, 'type="password"')
        self.assertContains(response, "Prototype access only.")
        self.assertContains(response, 'id="plannerView" class="planner-view" hidden')
        self.assertContains(response, 'id="routeForm"')

    @patch("api.v1_views.get_driving_route")
    @patch("api.v1_views.geocode_location")
    def test_short_trip_succeeds_when_no_stations_are_nearby(
        self,
        geocode,
        route,
    ):
        FuelStation.objects.all().delete()
        geocode.side_effect = [
            {"latitude": 0, "longitude": 0},
            {"latitude": 0, "longitude": 1.447},
        ]
        route.return_value = {
            "coordinates": [[0, 0], [1.447, 0]],
            "geometry": {
                "type": "LineString",
                "coordinates": [[0, 0], [1.447, 0]],
            },
            "distance_miles": 100,
            "distance_meters": 160934.4,
            "duration_minutes": 100,
            "duration_seconds": 6000,
            "profile": "driving-car",
            "provider": "OSRM / OpenStreetMap",
        }

        response = self.client.post(
            "/api/v1/optimize/",
            {"start": "Start", "finish": "Finish"},
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["candidate_station_count"], 0)
        self.assertEqual(body["optimization"]["total_stops"], 0)
        self.assertIsNone(
            body["optimization"]["estimated_trip_fuel_cost"]
        )
        self.assertFalse(body["ai_summary"]["available"])
        self.assertIn("GEMINI_API_KEY", body["ai_summary"]["error"])

    @patch("routing.osm_service.requests.get")
    def test_optimize_uses_at_most_three_calls_and_caches_results(self, get):
        get.side_effect = [
            provider_response({
                "features": [{
                    "geometry": {"coordinates": [0, 0]},
                    "properties": {
                        "name": "Start",
                        "country": "United States",
                        "countrycode": "US",
                    },
                }],
            }),
            provider_response({
                "features": [{
                    "geometry": {"coordinates": [8.7, 0]},
                    "properties": {
                        "name": "Finish",
                        "country": "United States",
                        "countrycode": "US",
                    },
                }],
            }),
            provider_response({
                "code": "Ok",
                "routes": [{
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [[0, 0], [8.7, 0]],
                    },
                    "distance": 965606.4,
                    "duration": 36000,
                }],
            }),
        ]
        payload = {
            "start": "Test Start",
            "finish": "Test Finish",
        }

        response = self.client.post(
            "/api/v1/optimize/",
            payload,
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200, response.content)
        first_result = response.json()
        self.assertEqual(get.call_count, 3)
        self.assertEqual(
            first_result["route"]["provider"],
            "OSRM / OpenStreetMap",
        )
        self.assertEqual(
            first_result["route"]["geometry"]["type"],
            "LineString",
        )
        self.assertGreater(
            first_result["optimization"]["estimated_trip_fuel_cost"],
            first_result["optimization"]["additional_stop_spend"],
        )
        self.assertEqual(
            first_result["optimization"]["total_stops"],
            1,
        )

        repeated_response = self.client.post(
            "/api/v1/optimize/",
            payload,
            content_type="application/json",
        )

        self.assertEqual(repeated_response.status_code, 200)
        self.assertEqual(get.call_count, 3)


class GeminiTripGuidanceTests(SimpleTestCase):
    def test_missing_api_key_returns_clear_status_without_a_provider_call(self):
        with (
            override_settings(GEMINI_API_KEY=""),
            patch("api.gemini_service.requests.post") as post,
        ):
            result = generate_trip_guidance({"start": "Austin"})

        self.assertFalse(result["available"])
        self.assertIn("GEMINI_API_KEY", result["error"])
        post.assert_not_called()

    @override_settings(
        GEMINI_API_KEY="test-key-not-a-real-secret",
        GEMINI_MODEL="gemini-3.5-flash-lite",
    )
    @patch("api.gemini_service.cache.set")
    @patch("api.gemini_service.cache.get", return_value=None)
    @patch("api.gemini_service.requests.post")
    def test_gemini_request_keeps_key_in_header_and_returns_text(
        self,
        post,
        cache_get,
        cache_set,
    ):
        response = provider_response({
            "candidates": [{
                "content": {
                    "parts": [{
                        "text": "Take the main road, then stop in Tucson."
                    }],
                },
            }],
        })
        response.ok = True
        response.status_code = 200
        post.return_value = response

        result = generate_trip_guidance({
            "start": "Phoenix",
            "finish": "San Diego",
            "directions": [{"instruction": "Turn right onto I-8"}],
        })

        self.assertTrue(result["available"])
        self.assertEqual(result["provider"], "Gemini")
        self.assertEqual(
            result["text"],
            "Take the main road, then stop in Tucson.",
        )
        self.assertNotIn(
            "test-key-not-a-real-secret",
            post.call_args.args[0],
        )
        self.assertEqual(
            post.call_args.kwargs["headers"]["x-goog-api-key"],
            "test-key-not-a-real-secret",
        )
        self.assertEqual(
            post.call_args.args[0],
            (
                "https://generativelanguage.googleapis.com/v1beta/models/"
                "gemini-3.5-flash-lite:generateContent"
            ),
        )
        self.assertEqual(
            post.call_args.kwargs["json"]["generationConfig"]["maxOutputTokens"],
            450,
        )
        thinking_config = post.call_args.kwargs["json"]["generationConfig"][
            "thinkingConfig"
        ]
        self.assertEqual(thinking_config["thinkingLevel"], "low")
        cache_set.assert_called_once()

    @override_settings(GEMINI_API_KEY="test-key-not-a-real-secret")
    @patch("api.gemini_service.cache.get", return_value=None)
    @patch("api.gemini_service.requests.post")
    def test_invalid_provider_response_raises_a_service_error(
        self,
        post,
        cache_get,
    ):
        response = provider_response([])
        response.ok = True
        response.status_code = 200
        post.return_value = response

        with self.assertRaisesMessage(
            GeminiServiceError,
            "Gemini did not return usable trip guidance.",
        ):
            generate_trip_guidance({"start": "Phoenix"})

    @override_settings(
        GEMINI_API_KEY="test-key-not-a-real-secret",
        GEMINI_MODEL="gemini-missing-test-model",
    )
    @patch("api.gemini_service.cache.get", return_value=None)
    @patch("api.gemini_service.requests.post")
    def test_unknown_model_404_reports_model_configuration(
        self,
        post,
        cache_get,
    ):
        response = provider_response({})
        response.ok = False
        response.status_code = 404
        post.return_value = response

        with self.assertRaisesMessage(
            GeminiServiceError,
            "Gemini model 'gemini-missing-test-model' was not found",
        ):
            generate_trip_guidance({"start": "Phoenix"})


class OsrmDirectionsTests(SimpleTestCase):
    @patch("routing.osm_service.cache.set")
    @patch("routing.osm_service.cache.get", return_value=None)
    @patch("routing.osm_service.requests.get")
    def test_route_request_returns_road_maneuvers(self, get, cache_get, cache_set):
        response = provider_response({
            "code": "Ok",
            "routes": [{
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[-112, 33], [-111, 32]],
                },
                "distance": 150000,
                "duration": 5400,
                "legs": [{
                    "steps": [{
                        "maneuver": {"type": "turn", "modifier": "right"},
                        "name": "I-8",
                        "distance": 50000,
                    }, {
                        "maneuver": {"type": "arrive"},
                        "name": "",
                        "distance": 0,
                    }],
                }],
            }],
        })
        get.return_value = response

        route = get_driving_route(
            {"longitude": -112, "latitude": 33},
            {"longitude": -111, "latitude": 32},
        )

        self.assertEqual(
            route["directions"],
            [
                {
                    "instruction": "Turn right onto I-8",
                    "road": "I-8",
                    "distance_miles": 31.07,
                },
                {
                    "instruction": "Arrive at the destination",
                    "road": None,
                    "distance_miles": 0,
                },
            ],
        )
        self.assertEqual(
            get.call_args.kwargs["params"]["steps"],
            "true",
        )
