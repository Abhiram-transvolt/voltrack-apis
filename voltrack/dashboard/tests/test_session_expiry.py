from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse


class SessionExpiryTests(TestCase):
    URL = "/ultratech/dashboard/"

    def test_background_request_without_a_session_gets_json_401(self):
        response = self.client.get(self.URL, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(response.status_code, 401)
        body = response.json()
        self.assertTrue(body["session_expired"])
        self.assertIn("sign in", body["error"].lower())

    def test_fetch_mode_header_alone_is_enough(self):
        response = self.client.get(self.URL, HTTP_SEC_FETCH_MODE="cors")
        self.assertEqual(response.status_code, 401)

    def test_a_normal_page_load_still_redirects_to_sign_in(self):
        response = self.client.get(self.URL, HTTP_SEC_FETCH_MODE="navigate")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])

    def test_the_login_page_itself_is_not_turned_into_an_error(self):
        response = self.client.get(reverse("dashboard:login"), HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertNotEqual(response.status_code, 401)

    def test_csrf_failure_for_a_signed_out_fetch_says_session_expired(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post("/login/", {}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(response.status_code, 401)
        self.assertTrue(response.json()["session_expired"])

    def test_csrf_failure_for_a_signed_in_fetch_asks_for_a_reload(self):
        user = get_user_model().objects.create_user("expiry_user", password="x")
        client = Client(enforce_csrf_checks=True)
        client.force_login(user)
        response = client.post("/login/", {}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(response.status_code, 403)
        self.assertTrue(response.json()["stale_page"])

    def test_csrf_failure_for_a_normal_form_keeps_the_standard_page(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post("/login/", {}, HTTP_SEC_FETCH_MODE="navigate")
        self.assertEqual(response.status_code, 403)
        self.assertNotEqual(response["Content-Type"], "application/json")
