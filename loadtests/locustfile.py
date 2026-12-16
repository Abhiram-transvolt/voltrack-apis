"""
Voltrack load test (read-only).

What it does
  Logs in a pool of test users, then browses the app the way real users do: dashboard, vehicle
  search, alerts, intervention list, reports and the notification poll. It only sends GET requests
  after login, so it creates no tickets, sends no emails and starts no exports.

Run it ONLY against UAT/staging first (see the safety checks below).

  pip install locust
  # 1. smoke test (1 user, 2 minutes), watch the Failures tab
  LOAD_CONFIRM_HOST=https://uat.example.com LOAD_USERS="loadtest1:pass1" \
      locust -f loadtests/locustfile.py --host https://uat.example.com --headless -u 1 -r 1 -t 2m
  # 2. web UI (pick users and ramp by hand, open http://localhost:8089)
  locust -f loadtests/locustfile.py --host https://uat.example.com
  # 3. staged run: ramp, hold, then step up until it breaks (about 36 minutes)
  LOAD_SHAPE=staged locust -f loadtests/locustfile.py --host https://uat.example.com --headless

Environment variables
  LOAD_CONFIRM_HOST   must equal --host exactly. Stops you hitting the wrong environment by accident.
  LOAD_USERS          "user1:pass1,user2:pass2"  test accounts that log in through /login/.
  LOAD_SESSION_IDS    "sessionid1,sessionid2"    use instead of LOAD_USERS when login cannot be
                      scripted (production, Microsoft sign-in, reCAPTCHA). Copy the `sessionid`
                      cookie from a browser that is already logged in with a test account.
  LOAD_PROJECT        project code in the URL, such as "ultratech". Found automatically when empty.
  LOAD_SPV            SPV name sent to the live fleet alerts API. Defaults to the project in upper case.
  LOAD_VEHICLE_QUERIES  search prefixes for the vehicle search, default "MH,MH12,MH04".
  LOAD_IGNORE_WINDOW  set to 1 to allow a run between 05:00 and 08:30 IST (see below).
  LOAD_SHAPE          set to "staged" for the ramp / hold / step-up shape at the bottom.

Login needs the reCAPTCHA to pass. On UAT/staging set CAPTCHA_SITE_KEY and CAPTCHA_SECRET_KEY to
Google's published test keys (they accept every response). Never do that in production; use
LOAD_SESSION_IDS there. Failed logins lock the account, so use correct passwords and few accounts.
"""
import itertools
import os
import re
from datetime import datetime, timedelta, timezone

import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from safe_target import require_safe_target  # noqa: E402

import gevent
from locust import HttpUser, LoadTestShape, between, events, task

USERS = [u.split(":", 1) for u in os.getenv("LOAD_USERS", "").split(",") if ":" in u]
SESSION_IDS = [s.strip() for s in os.getenv("LOAD_SESSION_IDS", "").split(",") if s.strip()]
VEHICLE_QUERIES = [q.strip() for q in os.getenv("LOAD_VEHICLE_QUERIES", "MH,MH12,MH04").split(",") if q.strip()]

_next_identity = itertools.count()


# ---------------------------------------------------------------------------
# Safety checks, run once before the test starts
# ---------------------------------------------------------------------------
@events.test_start.add_listener
def _safety_checks(environment, **_):
    host = (environment.host or "").rstrip("/")
    require_safe_target(host)
    if os.getenv("LOAD_CONFIRM_HOST", "").rstrip("/") != host:
        raise SystemExit(
            f"Refusing to run. Set LOAD_CONFIRM_HOST={host} to confirm this is the environment you mean to test."
        )
    if not USERS and not SESSION_IDS:
        raise SystemExit("Set LOAD_USERS=user:pass,... or LOAD_SESSION_IDS=... so the test can log in.")

    # 05:00-08:30 IST is when the MIS pipeline, the 06:00 ticket scan and the 08:00 digests run
    # inside the web processes. A load test then makes real failures and test failures look the same.
    now = datetime.now(timezone(timedelta(hours=5, minutes=30)))  # IST, no tzdata needed
    minutes = now.hour * 60 + now.minute
    if 5 * 60 <= minutes <= 8 * 60 + 30 and os.getenv("LOAD_IGNORE_WINDOW") != "1":
        raise SystemExit(
            "It is between 05:00 and 08:30 IST, when scheduled jobs run. Run later, or set LOAD_IGNORE_WINDOW=1."
        )


# ---------------------------------------------------------------------------
# The simulated user
# ---------------------------------------------------------------------------
class VoltrackUser(HttpUser):
    # Real users read the page before the next click.
    wait_time = between(2, 6)

    def on_start(self):
        self.logged_in = False
        index = next(_next_identity)
        if SESSION_IDS:
            self.client.cookies.set("sessionid", SESSION_IDS[index % len(SESSION_IDS)])
            self.logged_in = True
        else:
            username, password = USERS[index % len(USERS)]
            self._login(username, password)
        self.prefix = os.getenv("LOAD_PROJECT", "").strip("/")
        if self.logged_in and not self.prefix:
            self._discover_project_prefix()

    def _login(self, username, password):
        with self.client.get("/login/", name="login: form", catch_response=True) as page:
            match = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page.text or "")
            if page.status_code != 200 or not match:
                page.failure("login page did not load or has no CSRF token")
                return
            token = match.group(1)
        with self.client.post(
            "/login/",
            data={
                "username": username,
                "password": password,
                "csrfmiddlewaretoken": token,
                # Accepted only when the server uses Google's reCAPTCHA test keys (UAT/staging).
                "g-recaptcha-response": "test",
            },
            headers={"Referer": f"{self.host.rstrip('/')}/login/"},
            name="login: submit",
            allow_redirects=False,
            catch_response=True,
        ) as response:
            if response.status_code in (301, 302) and "/login" not in response.headers.get("Location", ""):
                self.logged_in = True
                response.success()
            else:
                response.failure(f"login failed for {username} (status {response.status_code})")

    def _discover_project_prefix(self):
        """Pages redirect to /<project>/... (for example /ultratech/dashboard/). Find that prefix once,
        so the test measures the real pages and not the redirect."""
        with self.client.get("/dashboard/", name="setup: find project", allow_redirects=False,
                             catch_response=True) as response:
            location = response.headers.get("Location", "")
            match = re.match(r"^(?:https?://[^/]+)?/([^/]+)/dashboard/", location)
            if match and match.group(1) != "login":
                self.prefix = match.group(1)
                response.success()
            elif response.status_code == 200:
                self.prefix = ""
                response.success()
            else:
                response.failure(f"cannot find the project (status {response.status_code}, to {location or 'nowhere'}). "
                                 "Check the session is valid or set LOAD_PROJECT.")
                self.logged_in = False

    def _get(self, path, name=None, params=None):
        """GET a page or API. Counts as a failure when the session is lost or the status is not OK."""
        if not self.logged_in:
            self.stop()  # a user that could not log in must not keep sending requests
            return
        full_path = f"/{self.prefix}{path}" if self.prefix else path
        with self.client.get(
            full_path, params=params, name=name or full_path, allow_redirects=False, catch_response=True
        ) as response:
            location = response.headers.get("Location", "")
            if response.status_code == 200:
                response.success()
            elif response.status_code in (301, 302) and "/login" in location:
                response.failure("session lost: redirected to login")
            elif response.status_code in (301, 302, 307, 308):
                response.failure(f"unexpected redirect to {location}")
            else:
                response.failure(f"status {response.status_code}")

    # Task weights are relative: 10 means ten times as often as 1.

    @task(10)
    def dashboard(self):
        self._get("/dashboard/")

    @task(4)
    def notifications_poll(self):
        # Pages poll this in the background, so it adds steady load all day.
        self._get("/api/notifications/")

    @task(6)
    def vehicle_search(self):
        self._get("/vehicle-dashboard/api/search/", name="/vehicle-dashboard/api/search/?q=",
                  params={"q": self._pick(VEHICLE_QUERIES)})

    @task(4)
    def vehicle_dashboard(self):
        self._get("/vehicle-dashboard/")

    @task(3)
    def live_fleet_alerts(self):
        """Same calls the page makes: the page, then live OBD and DTC data in parallel."""
        self._get("/live-fleet-alerts/")
        spv = os.getenv("LOAD_SPV") or self.prefix.upper()
        api = "/live-fleet-alerts/api/"
        gevent.joinall([
            gevent.spawn(self._get, api, "live-fleet-alerts/api live obd",
                         {"mode": "live", "source": "obd", "spv": spv}),
            gevent.spawn(self._get, api, "live-fleet-alerts/api live dtc",
                         {"mode": "live", "source": "dtc", "spv": spv}),
        ])

    @task(1)
    def live_fleet_alerts_24h(self):
        """The 24 Hours tab: five upstream calls on the server, none cached."""
        spv = os.getenv("LOAD_SPV") or self.prefix.upper()
        api = "/live-fleet-alerts/api/"
        gevent.joinall([
            gevent.spawn(self._get, api, "live-fleet-alerts/api 24h obd",
                         {"mode": "24h", "source": "obd", "spv": spv}),
            gevent.spawn(self._get, api, "live-fleet-alerts/api 24h dtc",
                         {"mode": "24h", "source": "dtc", "spv": spv}),
        ])

    @task(2)
    def alert_summaries(self):
        self._get("/vehicle/alerts/api/summary-data/")

    @task(4)
    def vehicle_alerts(self):
        self._get("/vehicle/alerts/")

    @task(5)
    def intervention_logs(self):
        self._get("/vehicle/battery-intervention-logs/")

    @task(3)
    def intervention_report(self):
        # One of the heavier pages: filters and aggregates the whole log table.
        self._get("/reports/battery-intervention/")

    @task(2)
    def analytics_reports(self):
        # Heavy report pages that depend on the analytics API and large tables.
        self._get(self._pick([
            "/reports/voltage-differential/",
            "/reports/soc-jumps-drops/",
            "/reports/high-temperature-events/",
            "/reports/temperature-differential/",
        ]))

    @staticmethod
    def _pick(options):
        import random
        return random.choice(options)


# ---------------------------------------------------------------------------
# Optional staged shape: LOAD_SHAPE=staged
# Each stage: (end time in seconds, users, users added per second)
# ---------------------------------------------------------------------------
if os.getenv("LOAD_SHAPE") == "staged":
    class StagedShape(LoadTestShape):
        stages = [
            (120, 10, 1),     # warm up
            (720, 20, 1),     # baseline: hold 10 minutes at normal load
            (1320, 40, 1),    # load: 2x for 10 minutes
            (1920, 80, 2),    # stress: 4x for 10 minutes, watch for the first failure
            (2160, 0, 5),     # ramp down
        ]

        def tick(self):
            run_time = self.get_run_time()
            for end, users, rate in self.stages:
                if run_time < end:
                    return users, rate
            return None
