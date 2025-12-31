from django.test import TestCase, Client
from django.core.cache import cache
from unittest.mock import patch, MagicMock
import time


class ReverseGeocodeTestCase(TestCase):
    """Test cases for the reverse geocoding API endpoint."""

    def setUp(self):
        """Set up test client and clear cache before each test."""
        self.client = Client()
        cache.clear()

    def tearDown(self):
        """Clear cache after each test."""
        cache.clear()

    def test_geocode_missing_parameters(self):
        """Test that missing lat or lon returns 400 error."""
        response = self.client.get('/livetracker/api/geocode/')
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertFalse(data['success'])
        self.assertIn('Missing lat or lon', data['error'])

    def test_geocode_invalid_latitude(self):
        """Test that invalid latitude returns 400 error."""
        response = self.client.get('/livetracker/api/geocode/?lat=invalid&lon=75.15613')
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertFalse(data['success'])

    def test_geocode_out_of_range_latitude(self):
        """Test that latitude outside -90 to 90 range returns 400 error."""
        response = self.client.get('/livetracker/api/geocode/?lat=91.0&lon=75.15613')
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertFalse(data['success'])
        self.assertIn('between -90 and 90', data['error'])

    def test_geocode_out_of_range_longitude(self):
        """Test that longitude outside -180 to 180 range returns 400 error."""
        response = self.client.get('/livetracker/api/geocode/?lat=21.7561&lon=181.0')
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertFalse(data['success'])
        self.assertIn('between -180 and 180', data['error'])

    @patch('livetracker.views.requests.get')
    def test_geocode_success(self, mock_get):
        """Test successful geocoding request."""
        # Mock Nominatim API response
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            'display_name': 'Test Address, Test City, Test Country',
            'address': {
                'city': 'Test City',
                'country': 'Test Country'
            }
        }
        mock_get.return_value = mock_response

        response = self.client.get('/livetracker/api/geocode/?lat=21.7561&lon=75.15613')
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['success'])
        self.assertEqual(data['address'], 'Test Address, Test City, Test Country')
        
        # Verify User-Agent header was sent
        call_kwargs = mock_get.call_args[1]
        self.assertIn('User-Agent', call_kwargs['headers'])
        self.assertEqual(call_kwargs['headers']['User-Agent'], 'Voltrack/1.0 (Vehicle Tracking Application)')

    @patch('livetracker.views.requests.get')
    def test_geocode_caching(self, mock_get):
        """Test that successful results are cached."""
        # Mock Nominatim API response
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            'display_name': 'Test Address',
        }
        mock_get.return_value = mock_response

        # First request - should hit API
        response1 = self.client.get('/livetracker/api/geocode/?lat=21.7561&lon=75.15613')
        self.assertEqual(response1.status_code, 200)
        self.assertEqual(mock_get.call_count, 1)

        # Second request - should use cache
        response2 = self.client.get('/livetracker/api/geocode/?lat=21.7561&lon=75.15613')
        self.assertEqual(response2.status_code, 200)
        self.assertEqual(mock_get.call_count, 1)  # Still 1 - cache was used

        # Verify both responses are identical
        self.assertEqual(response1.json(), response2.json())

    @patch('livetracker.views.requests.get')
    def test_geocode_timeout_with_retry(self, mock_get):
        """Test that timeout triggers retry logic."""
        import requests
        # First two attempts timeout, third succeeds
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {'display_name': 'Test Address'}
        
        mock_get.side_effect = [
            requests.exceptions.Timeout(),
            requests.exceptions.Timeout(),
            mock_response
        ]

        response = self.client.get('/livetracker/api/geocode/?lat=21.7561&lon=75.15613')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(mock_get.call_count, 3)  # 2 retries + 1 success

    @patch('livetracker.views.requests.get')
    def test_geocode_timeout_all_retries_fail(self, mock_get):
        """Test that all retries failing returns 504 error."""
        import requests
        mock_get.side_effect = requests.exceptions.Timeout()

        response = self.client.get('/livetracker/api/geocode/?lat=21.7561&lon=75.15613')
        self.assertEqual(response.status_code, 504)
        data = response.json()
        self.assertFalse(data['success'])
        self.assertIn('timeout', data['error'].lower())

    @patch('livetracker.views.requests.get')
    def test_geocode_rate_limit_429(self, mock_get):
        """Test handling of 429 Too Many Requests error."""
        mock_response = MagicMock()
        mock_response.status_code = 429
        mock_get.return_value = mock_response

        response = self.client.get('/livetracker/api/geocode/?lat=21.7561&lon=75.15613')
        self.assertEqual(response.status_code, 429)
        data = response.json()
        self.assertFalse(data['success'])

    @patch('livetracker.views.requests.get')
    def test_geocode_coordinate_rounding_cache(self, mock_get):
        """Test that nearby coordinates use the same cache entry."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {'display_name': 'Test Address'}
        mock_get.return_value = mock_response

        # Request with 5 decimal places
        response1 = self.client.get('/livetracker/api/geocode/?lat=21.75610&lon=75.15613')
        self.assertEqual(response1.status_code, 200)
        self.assertEqual(mock_get.call_count, 1)

        # Request with slightly different coordinates (within 11m)
        # Should use cache due to rounding to 4 decimal places
        response2 = self.client.get('/livetracker/api/geocode/?lat=21.75614&lon=75.15618')
        self.assertEqual(response2.status_code, 200)
        self.assertEqual(mock_get.call_count, 1)  # Still 1 - cache was used
