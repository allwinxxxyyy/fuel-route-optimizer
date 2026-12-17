from unittest.mock import Mock, patch

from django.test import SimpleTestCase, override_settings

from routing.ors_service import geocode_location
from routing.services import _reverse_geocode_region


class GeocodingProviderTests(SimpleTestCase):
    @override_settings(
        GEOCODING_PROVIDER="ors",
        OPENROUTE_API_KEY="ors-test-key",
    )
    @patch("routing.ors_service._request")
    def test_forward_geocoding_uses_ors_by_default(self, request):
        request.return_value = {
            "features": [
                {
                    "geometry": {"coordinates": [-98.5, 39.5]},
                    "properties": {"label": "United States"},
                }
            ]
        }

        result = geocode_location("United States", country="US")

        self.assertEqual(result["latitude"], 39.5)
        self.assertEqual(result["longitude"], -98.5)
        self.assertEqual(result["provider"], "ors")
        self.assertEqual(
            request.call_args.kwargs["params"]["boundary.country"],
            "USA",
        )

    @override_settings(
        GEOCODING_PROVIDER="locationiq",
        LOCATIONIQ_API_KEY="locationiq-test-key",
    )
    @patch("routing.ors_service.requests.get")
    def test_forward_geocoding_uses_locationiq(self, get):
        response = Mock(status_code=200)
        response.json.return_value = [
            {
                "lat": "39.5",
                "lon": "-98.5",
                "display_name": "United States",
            }
        ]
        get.return_value = response

        result = geocode_location("United States")

        self.assertEqual(result["latitude"], 39.5)
        self.assertEqual(result["longitude"], -98.5)
        self.assertEqual(result["provider"], "locationiq")
        self.assertEqual(
            get.call_args.kwargs["params"]["key"],
            "locationiq-test-key",
        )

    @override_settings(
        GEOCODING_PROVIDER="locationiq",
        LOCATIONIQ_API_KEY="locationiq-test-key",
    )
    @patch("routing.ors_service.requests.get")
    def test_forward_geocoding_retries_without_parenthetical_text(self, get):
        no_results = Mock(status_code=200)
        no_results.json.return_value = []
        found = Mock(status_code=200)
        found.json.return_value = [
            {"lat": "39.5", "lon": "-98.5"}
        ]
        get.side_effect = [no_results, found]

        result = geocode_location(
            "US Hwy 50 (Old Route 6), Exit 17",
            country="US",
        )

        self.assertEqual(get.call_count, 2)
        self.assertEqual(
            get.call_args_list[1].kwargs["params"]["q"],
            "US Hwy 50, Exit 17",
        )
        self.assertEqual(result["provider"], "locationiq")

    @override_settings(
        GEOCODING_PROVIDER="locationiq",
        LOCATIONIQ_API_KEY="locationiq-test-key",
    )
    @patch("routing.ors_service.requests.get")
    def test_forward_geocoding_returns_none_when_no_result(self, get):
        no_results = Mock(status_code=200)
        no_results.json.return_value = []
        get.return_value = no_results

        result = geocode_location(
            "US Hwy 50 (Old Route 6), Exit 17"
        )

        self.assertIsNone(result)
        self.assertEqual(get.call_count, 2)

    @override_settings(
        GEOCODING_PROVIDER="locationiq",
        LOCATIONIQ_API_KEY="locationiq-test-key",
    )
    @patch("routing.services.requests.get")
    def test_reverse_geocoding_uses_locationiq(self, get):
        response = Mock(status_code=200)
        response.json.return_value = {
            "address": {
                "state": "California",
                "state_code": "US-CA",
            }
        }
        get.return_value = response

        with (
            patch("routing.services.cache.get", return_value=None),
            patch("routing.services.cache.set"),
        ):
            region = _reverse_geocode_region(-119.4, 36.8)

        self.assertEqual(region, "CA")
        self.assertIn("locationiq.com/v1/reverse", get.call_args.args[0])
        self.assertEqual(
            get.call_args.kwargs["params"]["key"],
            "locationiq-test-key",
        )

    @override_settings(
        GEOCODING_PROVIDER="ors",
        OPENROUTE_API_KEY="ors-test-key",
    )
    @patch("routing.services.requests.get")
    def test_reverse_geocoding_keeps_ors_fallback(self, get):
        response = Mock(status_code=200)
        response.json.return_value = {
            "features": [
                {
                    "properties": {
                        "region_a": "US-NY",
                        "region": "New York",
                    }
                }
            ]
        }
        get.return_value = response

        with (
            patch("routing.services.cache.get", return_value=None),
            patch("routing.services.cache.set"),
        ):
            region = _reverse_geocode_region(-75.0, 43.0)

        self.assertEqual(region, "NY")
        self.assertIn(
            "api.heigit.org/pelias/v1/reverse",
            get.call_args.args[0],
        )
