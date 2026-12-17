from django.test import SimpleTestCase

from optimizer.services import optimize_fuel_stops


class FuelCostReportingTests(SimpleTestCase):
    def test_short_trip_cost_includes_consumed_starting_fuel(self):
        route = {
            "geometry": {
                "type": "LineString",
                "coordinates": [[0, 0], [1.447, 0]],
            }
        }
        station = {
            "opis_id": 1,
            "name": "Nearby Fuel",
            "address": "1 Main St",
            "city": "Test City",
            "state": "TX",
            "latitude": 0,
            "longitude": 0.7,
            "price_per_gallon": 3.5,
        }

        result = optimize_fuel_stops(route, [station])

        self.assertTrue(result["success"])
        self.assertEqual(result["total_stops"], 0)
        self.assertEqual(result["additional_stop_spend"], 0)
        self.assertAlmostEqual(result["total_gallons_consumed"], 10, delta=0.1)
        self.assertAlmostEqual(result["estimated_trip_fuel_cost"], 35, delta=0.5)

    def test_short_trip_without_candidate_prices_has_no_cost_estimate(self):
        route = {
            "geometry": {
                "type": "LineString",
                "coordinates": [[0, 0], [1.447, 0]],
            }
        }

        result = optimize_fuel_stops(route, [])

        self.assertTrue(result["success"])
        self.assertIsNone(result["estimated_trip_fuel_cost"])
        self.assertIsNone(
            result["trip_fuel_cost_price_basis_per_gallon"]
        )
