"""
One shared check for "is this host safe to load-test?", used by locustfile.py, burst_test.py and
security_checks.py.

The old check only looked at how the URL started, so https://dev-voltrack.transvolt.org.evil.com or
https://dev-x@voltrack.transvolt.org passed. This one parses the URL and compares the exact host name
against an allow-list.

  Default allow-list: dev-voltrack.transvolt.org, uat-voltrack.transvolt.org, localhost, 127.0.0.1
  Add more with LOAD_ALLOWED_HOSTS="host1,host2" (exact host names, no scheme).
  The production host is refused even if someone adds it to the list.

Login rate limit: the app limits /login/ per client IP (LOGIN_PAGE_RATE_LIMIT, default 120 per 60 s).
A load test comes from one IP, so on the TARGET environment (never production) set
LOGIN_PAGE_RATE_LIMIT and LOGIN_SUBMIT_RATE_LIMIT to a high number for the test, and put them back after.
"""
import os
from urllib.parse import urlparse

DEFAULT_ALLOWED = {"dev-voltrack.transvolt.org", "uat-voltrack.transvolt.org", "localhost", "127.0.0.1"}
NEVER_ALLOWED = {"voltrack.transvolt.org"}


def require_safe_target(host):
    """Exit with a clear message unless ``host`` (a URL) is an allowed non-production target."""
    parsed = urlparse(host or "")
    name = (parsed.hostname or "").lower()
    extra = {h.strip().lower() for h in os.getenv("LOAD_ALLOWED_HOSTS", "").split(",") if h.strip()}
    problem = None
    if parsed.scheme not in ("http", "https") or not name:
        problem = "it is not a full URL such as https://dev-voltrack.transvolt.org"
    elif parsed.username or parsed.password:
        problem = "it contains a user name or password part, which can hide the real host"
    elif name in NEVER_ALLOWED or name.startswith("www.") and name[4:] in NEVER_ALLOWED:
        problem = "it is the production host"
    elif name not in (DEFAULT_ALLOWED | extra):
        problem = "its host name is not on the allow-list (set LOAD_ALLOWED_HOSTS=<host> if it is a test environment)"
    elif parsed.scheme == "http" and name not in ("localhost", "127.0.0.1"):
        problem = "it uses plain http"
    if problem:
        raise SystemExit(f"Refusing to run against {host}: {problem}.")
