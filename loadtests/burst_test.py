"""
Capped concurrency burst test — the safe stand-in for "DDoS-like" testing.

This is NOT a real denial-of-service test. A real volumetric test needs sign-off from whoever
runs the network in front of the app (cloud provider, CDN, WAF) and can trip their abuse
detection or break their terms of service even when you own the application behind it. This
script instead answers the two questions a DDoS test is usually asked to answer, without ever
sending attack-scale traffic:

  1. Is there ANY rate limiting or throttling at all, on an unauthenticated and an
     authenticated endpoint? (a flat, unthrottled response count at every burst size means no)
  2. Does a short, sudden spike of concurrent requests degrade gracefully (slower, queued,
     a clean 503/429) or does it take the whole pod down (connection refused, 502/504 for
     requests sent well after the spike ended)?

It fires a small number of truly concurrent requests (default 50) for a short, fixed duration
(default 15s) at ONE endpoint you choose, using threads from this one machine -- nowhere near
the scale, distribution or sustained duration of a real attack. Raise --concurrency only in
small steps and only on an environment you are allowed to degrade.

Usage
    pip install requests
    export BURST_CONFIRM_HOST=https://dev-voltrack.transvolt.org

    # unauthenticated endpoint (most exposed: no login needed to hit it)
    python loadtests/burst_test.py --host $BURST_CONFIRM_HOST --path /login/ --concurrency 50 --duration 15

    # authenticated endpoint, with a cookie from a logged-in test account
    python loadtests/burst_test.py --host $BURST_CONFIRM_HOST --path /ultratech/dashboard/ \
        --session-id <sessionid> --concurrency 50 --duration 15

Only run this against dev or staging, and tell whoever else is using that environment first --
it WILL make it slow or briefly unusable for everyone else, by design.
"""
import argparse
import os
import statistics
import sys
import threading
import time

import requests

RESULTS_LOCK = threading.Lock()


def _worker(url, cookies, stop_at, results, timeout):
    session = requests.Session()
    if cookies:
        session.cookies.update(cookies)
    while time.monotonic() < stop_at:
        started = time.monotonic()
        try:
            resp = session.get(url, timeout=timeout, allow_redirects=False)
            elapsed = time.monotonic() - started
            outcome = ("status", resp.status_code, elapsed)
        except requests.exceptions.Timeout:
            outcome = ("timeout", None, time.monotonic() - started)
        except requests.exceptions.ConnectionError as exc:
            outcome = ("connection_error", str(exc)[:120], time.monotonic() - started)
        except requests.RequestException as exc:
            outcome = ("other_error", str(exc)[:120], time.monotonic() - started)
        with RESULTS_LOCK:
            results.append(outcome)


def _recovery_check(url, cookies, timeout=15):
    """One ordinary request, a few seconds after the burst ends, to see if the pod came back."""
    session = requests.Session()
    if cookies:
        session.cookies.update(cookies)
    started = time.monotonic()
    try:
        resp = session.get(url, timeout=timeout, allow_redirects=False)
        return resp.status_code, time.monotonic() - started
    except requests.RequestException as exc:
        return f"error: {exc}", time.monotonic() - started


def run_burst(url, cookies, concurrency, duration):
    results = []
    stop_at = time.monotonic() + duration
    threads = [
        threading.Thread(target=_worker, args=(url, cookies, stop_at, results, min(20, duration + 10)))
        for _ in range(concurrency)
    ]
    print(f"Starting {concurrency} concurrent workers against {url} for {duration}s ...")
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def summarise(results, baseline_time=None):
    total = len(results)
    if total == 0:
        print("No requests completed at all -- the target may have been unreachable from the first request.")
        return
    by_kind = {}
    status_times = [r[2] for r in results if r[0] == "status" and r[1] < 400]
    for kind, detail, _elapsed in results:
        key = kind if kind != "status" else f"status {detail}"
        by_kind[key] = by_kind.get(key, 0) + 1

    print(f"\n{total} requests completed in the window.")
    for key, count in sorted(by_kind.items(), key=lambda kv: -kv[1]):
        pct = 100 * count / total
        print(f"  {key:<22} {count:>5}  ({pct:5.1f}%)")

    if status_times:
        status_times.sort()
        p50 = statistics.median(status_times)
        p95 = status_times[min(len(status_times) - 1, int(len(status_times) * 0.95))]
        print(f"\nSuccessful requests: p50 {p50*1000:.0f} ms, p95 {p95*1000:.0f} ms, max {max(status_times)*1000:.0f} ms")
        if baseline_time:
            slowdown = p50 / baseline_time if baseline_time else None
            if slowdown and slowdown > 3:
                print(f"NOTE: p50 under burst is {slowdown:.1f}x the single-request baseline "
                     f"({baseline_time*1000:.0f} ms) -- the endpoint queues under load rather than rejecting it.")

    throttled = sum(c for k, c in by_kind.items() if k in ("status 429", "status 503"))
    failed_hard = sum(c for k, c in by_kind.items() if k in ("timeout", "connection_error"))
    if throttled == 0 and failed_hard == 0:
        print("\nNo 429/503 and no connection failures at this burst size: either capacity held, "
             "or there is no rate limiting at all and a bigger spike would behave very differently. "
             "This script will not tell you which -- only a planned, authorized test at larger "
             "scale could, and that needs sign-off beyond this script.")
    elif throttled and not failed_hard:
        print(f"\n{throttled} request(s) were throttled (429/503) and the rest still succeeded: "
             "this looks like graceful degradation.")
    if failed_hard:
        print(f"\n{failed_hard} request(s) failed outright (timeout or connection error): "
             "the target could not keep up with this burst size.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host", default=os.getenv("BURST_CONFIRM_HOST"))
    parser.add_argument("--path", required=True, help="e.g. /login/ or /ultratech/dashboard/")
    parser.add_argument("--session-id", default=os.getenv("BURST_SESSION_ID", ""))
    parser.add_argument("--concurrency", type=int, default=50, help="concurrent workers, default 50")
    parser.add_argument("--duration", type=int, default=15, help="seconds the burst runs, default 15")
    parser.add_argument("--max-concurrency", type=int, default=200,
                        help="hard ceiling this script will refuse to exceed, default 200")
    args = parser.parse_args()

    if not args.host:
        sys.exit("Set --host or BURST_CONFIRM_HOST. Never point this at a production host.")
    if "transvolt.org" in args.host and not args.host.startswith(("https://dev-", "https://uat-", "https://staging-")):
        sys.exit(f"Refusing to run against {args.host}: its name does not look like dev/uat/staging.")
    if args.concurrency > args.max_concurrency:
        sys.exit(f"--concurrency {args.concurrency} is above the safety ceiling of {args.max_concurrency}. "
                 "Raise --max-concurrency only if you mean it and have told everyone using this environment.")
    if args.duration > 120:
        sys.exit("--duration is capped in spirit at 120s in this script's design; a longer 'burst' is a "
                 "soak test, not a spike test, and deserves a deliberate run, not a quick flag change.")

    url = args.host.rstrip("/") + args.path
    cookies = {"sessionid": args.session_id} if args.session_id else None

    print(f"Baseline: one ordinary request to {url} ...")
    baseline_status, baseline_time = _recovery_check(url, cookies)
    print(f"  -> {baseline_status} in {baseline_time*1000:.0f} ms")

    results = run_burst(url, cookies, args.concurrency, args.duration)
    summarise(results, baseline_time if isinstance(baseline_status, int) else None)

    print("\nRecovery check: one ordinary request, 5s after the burst ended ...")
    time.sleep(5)
    status, elapsed = _recovery_check(url, cookies)
    print(f"  -> {status} in {elapsed*1000:.0f} ms")
    if isinstance(status, int) and status < 400 and (baseline_time is None or elapsed < baseline_time * 3):
        print("Recovered to roughly normal response time.")
    else:
        print("Still degraded 5s after the burst -- check again in another 30-60s before assuming the worst.")


if __name__ == "__main__":
    main()
