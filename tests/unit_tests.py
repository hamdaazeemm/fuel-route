import unittest
from api.serializers import RouteRequestSerializer
from api.services import calculate_cost

class SerializerTests(unittest.TestCase):
    def test_defaults_and_valid(self):
        data = {
            'start_lng': -74.0060,
            'start_lat': 40.7128,
            'finish_lng': -118.2437,
            'finish_lat': 34.0522,
        }
        serializer = RouteRequestSerializer(data=data)
        self.assertTrue(serializer.is_valid(), msg=serializer.errors)
        validated = serializer.validated_data
        self.assertIn('mpg', validated)
        self.assertIn('range_miles', validated)

    def test_invalid_mpg(self):
        data = {
            'start_lng': -74.0060,
            'start_lat': 40.7128,
            'finish_lng': -118.2437,
            'finish_lat': 34.0522,
            'mpg': -5,
        }
        serializer = RouteRequestSerializer(data=data)
        self.assertFalse(serializer.is_valid())
        self.assertIn('mpg', str(serializer.errors))

    def test_invalid_range(self):
        data = {
            'start_lng': -74.0060,
            'start_lat': 40.7128,
            'finish_lng': -118.2437,
            'finish_lat': 34.0522,
            'range_miles': 10000,
        }
        serializer = RouteRequestSerializer(data=data)
        self.assertFalse(serializer.is_valid())
        self.assertIn('range_miles', str(serializer.errors))

class ServicesTests(unittest.TestCase):
    def test_calculate_cost_respects_mpg(self):
        # Two stops at mile markers 100 and 300, prices $3 and $3.5
        stops = [
            {'mile_marker': 100, 'price_per_gallon': 3.0},
            {'mile_marker': 300, 'price_per_gallon': 3.5},
        ]
        total_miles = 400

        cost_mpg10 = calculate_cost(stops, total_miles, mpg=10)
        cost_mpg20 = calculate_cost(stops, total_miles, mpg=20)

        self.assertGreater(cost_mpg10, 0)
        self.assertAlmostEqual(cost_mpg10, 2 * cost_mpg20, places=3)

if __name__ == '__main__':
    unittest.main()
