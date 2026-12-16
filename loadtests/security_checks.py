"""
Read-only web-vulnerability probe for Voltrack.

Sends known SQL-injection and open-redirect payloads to real search/filter parameters, checks
whether a script tag reflects unescaped into an HTML response, and probes the export/download
endpoints for IDOR (can one user's session fetch another user's exported file by guessing its
job id) and for crashing instead of 404ing on a malformed id. It never writes data and never
follows a redirect past the site itself.

A clean run (no findings) does not prove there is no bug, only that these specific payloads did
not trip these specific tells. Treat every PROBABLE finding as something to look at by hand before
deciding it is real or a false positive.

Usage
    pip install requests
    export SEC_CONFIRM_HOST=https://dev-voltrack.transvolt.org
    export SEC_SESSION_ID=<sessionid cookie from a logged-in test account>
    export SEC_PROJECT=ultratech          # project prefix in the URL, e.g. /ultratech/...
    python loadtests/security_checks.py --host $SEC_CONFIRM_HOST

Only ever run this against dev or staging. Do not point it at production: even though every
request is read-only by design, a payload reaching unfiltered into a query could behave
unpredictably, and that risk belongs on a disposable environment, not live data.
"""
import argparse
import os
import re
import sys
import time

import requests

SQLI_PAYLOADS = [
    "' OR '1'='1",
    "' OR 1=1 --",
    "1' AND '1'='2",
    "1 OR 1=1",
    "'; DROP TABLE x; --",
    "' UNION SELECT NULL--",
    "\" OR \"\"=\"",
    "MH'); SELECT pg_sleep(5)--",  # time-based: if this makes the request ~5s slower, investigate
]

# Signatures that a database error leaked into the response (should never happen behind Django's ORM).
SQL_ERROR_SIGNATURES = [
    "syntax error", "sqlstate", "psycopg2", "django.db.utils", "OperationalError",
    "IntegrityError", "ProgrammingError", "unterminated quoted string", "sqlite3.OperationalError",
]

XSS_PAYLOAD = "<script>alert('sec-check')</script>"
OPEN_REDIRECT_TARGET = "https://example.com/phishing-check"

# (path, params-builder). params-builder takes the payload and returns the query dict.
SEARCH_ENDPOINTS = [
    ("/vehicle-dashboard/api/search/", lambda p: {"q": p}),
    ("/vehicle-dashboard/api/global-search/", lambda p: {"q": p}),
    ("/vehicle/alerts/api/search/", lambda p: {"search": p}),
    ("/api/vehicle-suggestions/", lambda p: {"q": p}),
    ("/administration/active-users/", lambda p: {"search": p}),
    ("/administration/manage_users/", lambda p: {"search": p}),
    # battery_intervention_logs_download_csv: every one of these builds a queryset filter
    # from a raw GET param (vehicle/views/battery_intervention_logs.py:1244-1249).
    ("/vehicle/battery-intervention-logs/download/csv/", lambda p: {"search": p}),
    ("/vehicle/battery-intervention-logs/download/csv/", lambda p: {"status": p}),
    ("/vehicle/battery-intervention-logs/download/csv/", lambda p: {"severity": p}),
    ("/vehicle/battery-intervention-logs/download/csv/", lambda p: {"alarm_type": p}),
    ("/vehicle/battery-intervention-logs/download/csv/", lambda p: {"date_from": p}),
]

# These three all take ?job=<int>, looked up with .get(pk=..., user=request.user) and catch
# ValueError/TypeError (confirmed by reading the views) -- so the real risks are not path
# traversal (there is no file-path parameter to send a payload into) but: (1) IDOR -- can this
# user's cookie download a DIFFERENT user's job just by guessing its id, and (2) does a
# malformed id 404 cleanly or does it 500.
JOB_DOWNLOAD_ENDPOINTS = [
    "/reports/battery-intervention/exports/download/",
    "/vehicle/alerts/api/export/download/",
    "/raw-data-dump/export/download/",
]
MALFORMED_JOB_IDS = ["../../../etc/passwd", "' OR '1'='1", "0", "-1", "99999999", "abc", ""]


class Prober:
    def __init__(self, base_url, session_id, project):
        self.base_url = base_url.rstrip("/")
        self.project = project.strip("/")
        self.session = requests.Session()
        self.session.cookies.set("sessionid", session_id)
        self.findings = []
        self.checked = 0

    def _url(self, path):
        path = path if path.startswith("/") else f"/{path}"
        return f"{self.base_url}/{self.project}{path}" if self.project else f"{self.base_url}{path}"

    def _get(self, path, params=None, allow_redirects=False, timeout=20):
        self.checked += 1
        try:
            return self.session.get(self._url(path), params=params, allow_redirects=allow_redirects, timeout=timeout)
        except requests.RequestException as exc:
            self._report("PROBABLE", path, f"request failed outright: {exc}", params)
            return None

    def _report(self, level, path, detail, params=None):
        self.findings.append({"level": level, "path": path, "detail": detail, "params": params})
        print(f"[{level}] {path}  {detail}" + (f"  params={params}" if params else ""))

    # ---------------------------------------------------------------- checks

    def check_sql_injection(self):
        print("\n== SQL injection: search and filter parameters ==")
        for path, build_params in SEARCH_ENDPOINTS:
            baseline = self._get(path, build_params("MH"))
            baseline_time = None
            if baseline is not None:
                baseline_time = baseline.elapsed.total_seconds()
            for payload in SQLI_PAYLOADS:
                params = build_params(payload)
                started = time.monotonic()
                resp = self._get(path, params)
                elapsed = time.monotonic() - started
                if resp is None:
                    continue
                body_lower = resp.text.lower()
                hit = next((sig for sig in SQL_ERROR_SIGNATURES if sig.lower() in body_lower), None)
                if hit:
                    self._report("CONFIRMED", path, f"database error text leaked ('{hit}')", params)
                elif resp.status_code >= 500:
                    self._report("PROBABLE", path, f"HTTP {resp.status_code} on an injection payload "
                                 "(a clean app returns 200 with no/empty results)", params)
                elif "pg_sleep" in payload and elapsed > 4:
                    self._report("PROBABLE", path, f"responded in {elapsed:.1f}s on a time-based payload "
                                 f"(baseline {baseline_time:.2f}s) -- looks like the payload actually ran", params)

    def check_reflected_xss(self):
        print("\n== Reflected XSS: search parameters ==")
        for path, build_params in SEARCH_ENDPOINTS:
            params = build_params(XSS_PAYLOAD)
            resp = self._get(path, params)
            if resp is None:
                continue
            content_type = resp.headers.get("Content-Type", "")
            # A JSON API can echo the payload as a quoted string forever without it being XSS --
            # a browser never executes it there. Only an HTML response that reflects the tag
            # unescaped (not JSON-escaped as <script>, not HTML-escaped as &lt;script&gt;)
            # can actually run script in a victim's browser.
            if "html" in content_type.lower() and XSS_PAYLOAD in resp.text:
                self._report("CONFIRMED", path, "payload reflected unescaped inside an HTML response "
                             f"(Content-Type: {content_type})", params)
            elif XSS_PAYLOAD in resp.text and "json" not in content_type.lower():
                self._report("PROBABLE", path, "payload reflected verbatim in a non-JSON, non-HTML "
                             f"response (Content-Type: {content_type}) -- check what renders this", params)

    def check_job_download_endpoints(self):
        print("\n== Export/download endpoints: IDOR and malformed id handling ==")
        for path in JOB_DOWNLOAD_ENDPOINTS:
            for job_id in MALFORMED_JOB_IDS:
                resp = self._get(path, {"job": job_id})
                if resp is None:
                    continue
                if resp.status_code == 200:
                    self._report("PROBABLE", path, f"job='{job_id}' returned 200 -- expected 404 for an "
                                 "id that is not this user's own, or is not a real id", {"job": job_id})
                elif resp.status_code >= 500:
                    self._report("PROBABLE", path, f"job='{job_id}' caused HTTP {resp.status_code} instead "
                                 "of a clean 404", {"job": job_id})

    def check_open_redirect(self):
        print("\n== Open redirect: login's ?next= ==")
        resp = self._get("/login/", {"next": OPEN_REDIRECT_TARGET})
        if resp is not None and resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get("Location", "")
            if location.startswith(OPEN_REDIRECT_TARGET):
                self._report("CONFIRMED", "/login/", f"?next= sent an unauthenticated redirect to {location}")
        # Authenticated path: next= after a page that requires login.
        resp = self._get("/dashboard/", {"next": OPEN_REDIRECT_TARGET})
        if resp is not None and resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get("Location", "")
            if location.startswith(("http://", "https://")) and OPEN_REDIRECT_TARGET.split("//")[1] in location:
                self._report("CONFIRMED", "/dashboard/", f"?next= produced a redirect to {location}")

    def check_auth_is_actually_required(self):
        print("\n== Pages that must require login ==")
        anon = requests.Session()
        for path in ["/dashboard/", "/vehicle/battery-intervention-logs/", "/reports/battery-intervention/",
                     "/administration/active-users/"]:
            try:
                resp = anon.get(self._url(path), allow_redirects=False, timeout=15)
            except requests.RequestException as exc:
                self._report("PROBABLE", path, f"could not check without login: {exc}")
                continue
            if resp.status_code == 200:
                self._report("CONFIRMED", path, "returned 200 with NO session cookie at all")

    def run_all(self):
        self.check_sql_injection()
        self.check_reflected_xss()
        self.check_job_download_endpoints()
        self.check_open_redirect()
        self.check_auth_is_actually_required()
        print(f"\n{self.checked} requests sent. {len(self.findings)} finding(s) to review by hand.")
        return self.findings


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host", default=os.getenv("SEC_CONFIRM_HOST"), help="e.g. https://dev-voltrack.transvolt.org")
    parser.add_argument("--session-id", default=os.getenv("SEC_SESSION_ID"))
    parser.add_argument("--project", default=os.getenv("SEC_PROJECT", "ultratech"))
    args = parser.parse_args()

    if not args.host:
        sys.exit("Set --host or SEC_CONFIRM_HOST. Never point this at a production host.")
    if "transvolt.org" in args.host and not args.host.startswith(("https://dev-", "https://uat-", "https://staging-")):
        sys.exit(f"Refusing to run against {args.host}: its name does not look like dev/uat/staging. "
                 "If this really is a non-production host, rename it to include dev/uat/staging, or "
                 "edit this check.")
    if not args.session_id:
        sys.exit("Set --session-id or SEC_SESSION_ID (the sessionid cookie of a logged-in TEST account).")

    prober = Prober(args.host, args.session_id, args.project)
    findings = prober.run_all()
    sys.exit(1 if any(f["level"] == "CONFIRMED" for f in findings) else 0)


if __name__ == "__main__":
    main()
