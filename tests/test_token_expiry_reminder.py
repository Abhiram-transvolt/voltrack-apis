from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

import token_expiry_reminder as t

NOW = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("TOKEN_EXPIRY_REFRESH_BASE_URL", "https://voltrack.transvolt.org/")
    monkeypatch.setenv("CNS_ACCESS_KEY", "secret-cns-key")
    monkeypatch.delenv("CNS_BASE_URL", raising=False)
    monkeypatch.delenv("TOKEN_EXPIRY_SYSTEM_NAME", raising=False)


@pytest.fixture(autouse=True)
def no_retry_sleep(monkeypatch):
    monkeypatch.setattr(t.time, "sleep", lambda _s: None)


def _engine(rows):
    engine = MagicMock()
    engine.connect.return_value.__enter__.return_value.execute.return_value.all.return_value = rows
    return engine


def _row(id, username, ttl):
    r = MagicMock()
    r.id, r.username, r.ttl = id, username, ttl
    return r


def _resp(status_code=200, body=None):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = body or {"status": "sent"}
    r.text = str(body)
    return r


@pytest.mark.parametrize("url,ok", [
    ("https://voltrack.transvolt.org", True),
    ("https://voltrack.transvolt.org/", True),
    ("http://localhost:8000", True),
    ("http://127.0.0.1:9099", True),
    ("http://voltrack.transvolt.org", False),
    ("", False),
    ("voltrack.transvolt.org", False),
])
def test_validate_refresh_base_url(url, ok):
    if ok:
        assert not t.validate_refresh_base_url(url).endswith("/")
    else:
        with pytest.raises(t.ConfigError):
            t.validate_refresh_base_url(url)


def test_build_payload_uses_row_id_never_the_access_key():
    p = t.build_payload({"id": 7, "username": "ravi.k", "ttl": NOW}, "Voltrack APIs", "https://h.example")
    assert p == {
        "system": "Voltrack APIs",
        "username": "ravi.k",
        "expires_at": "2026-11-01T12:00:00+00:00",
        "refresh_url": "https://h.example/admin/access_control/apiauth/7/change/",
    }


def test_build_payload_naive_ttl_is_utc():
    p = t.build_payload({"id": 1, "username": "u", "ttl": datetime(2026, 11, 5, 17, 0)}, "S", "https://h.example")
    assert p["expires_at"].endswith("+00:00")


def test_find_expiring_keys_queries_window():
    engine = _engine([_row(1, "a", NOW + timedelta(days=2))])
    keys = t.find_expiring_keys(engine, 7, now=NOW)
    params = engine.connect.return_value.__enter__.return_value.execute.call_args[0][1]
    assert params == {"now": NOW, "until": NOW + timedelta(days=7)}
    assert keys == [{"id": 1, "username": "a", "ttl": NOW + timedelta(days=2)}]


def test_run_sends_one_reminder_per_key():
    session = MagicMock()
    session.post.return_value = _resp(200, {"status": "sent"})
    engine = _engine([_row(1, "a", NOW), _row(2, "b", NOW)])
    counts = t.run(engine=engine, session=session)
    assert counts == {"failed": 0, "sent": 2}
    url = session.post.call_args.args[0]
    assert url == "https://notifications.transvolt.org/api/notifications/token-expiry/"
    assert session.post.call_args.kwargs["headers"] == {"X-Access-Key": "secret-cns-key"}
    assert session.post.call_args.kwargs["timeout"] == t.REQUEST_TIMEOUT_SECONDS
    assert session.post.call_args.kwargs["json"]["refresh_url"] == (
        "https://voltrack.transvolt.org/admin/access_control/apiauth/2/change/"
    )


@pytest.mark.parametrize("status", ["already_sent", "not_a_reminder_day", "expired"])
def test_non_sent_statuses_are_not_failures(status):
    session = MagicMock()
    session.post.return_value = _resp(200, {"status": status})
    counts = t.run(engine=_engine([_row(1, "a", NOW)]), session=session)
    assert counts["failed"] == 0 and counts[status] == 1


def test_http_error_counts_as_failure_and_continues():
    session = MagicMock()
    session.post.side_effect = [_resp(400, {"error": "Invalid request"}), _resp(200, {"status": "sent"})]
    counts = t.run(engine=_engine([_row(1, "a", NOW), _row(2, "b", NOW)]), session=session)
    assert counts == {"failed": 1, "sent": 1}


def test_network_error_counts_as_failure():
    session = MagicMock()
    session.post.side_effect = TimeoutError("timed out")
    counts = t.run(engine=_engine([_row(1, "a", NOW)]), session=session)
    assert counts["failed"] == 1


def test_transient_failure_is_retried_then_succeeds():
    session = MagicMock()
    session.post.side_effect = [TimeoutError("t"), _resp(503, {"error": "x"}), _resp(200, {"status": "sent"})]
    counts = t.run(engine=_engine([_row(1, "a", NOW)]), session=session)
    assert counts == {"failed": 0, "sent": 1}
    assert session.post.call_count == 3


def test_persistent_transient_failure_gives_up_after_retries():
    session = MagicMock()
    session.post.side_effect = TimeoutError("t")
    counts = t.run(engine=_engine([_row(1, "a", NOW)]), session=session)
    assert counts["failed"] == 1
    assert session.post.call_count == 1 + len(t.RETRY_DELAYS_SECONDS)


def test_client_error_is_not_retried():
    session = MagicMock()
    session.post.return_value = _resp(403, {"error": "no permission"})
    assert t.run(engine=_engine([_row(1, "a", NOW)]), session=session)["failed"] == 1
    assert session.post.call_count == 1


def test_unknown_status_is_a_failure():
    session = MagicMock()
    session.post.return_value = _resp(200, {"status": "weird"})
    assert t.run(engine=_engine([_row(1, "a", NOW)]), session=session)["failed"] == 1


def test_dry_run_sends_nothing_and_needs_no_cns_key(monkeypatch):
    monkeypatch.delenv("CNS_ACCESS_KEY")
    session = MagicMock()
    counts = t.run(dry_run=True, engine=_engine([_row(1, "a", NOW)]), session=session)
    session.post.assert_not_called()
    assert counts["dry_run"] == 1


def test_missing_cns_key_is_config_error(monkeypatch):
    monkeypatch.delenv("CNS_ACCESS_KEY")
    with pytest.raises(t.ConfigError):
        t.run(engine=_engine([]), session=MagicMock())


def test_bad_refresh_url_is_config_error(monkeypatch):
    monkeypatch.setenv("TOKEN_EXPIRY_REFRESH_BASE_URL", "http://example.com")
    with pytest.raises(t.ConfigError):
        t.run(engine=_engine([]), session=MagicMock())


def test_no_keys_is_success():
    session = MagicMock()
    assert t.run(engine=_engine([]), session=session) == {"failed": 0}
    session.post.assert_not_called()


def test_custom_cns_url_and_system_name(monkeypatch):
    monkeypatch.setenv("CNS_BASE_URL", "http://localhost:8001/")
    monkeypatch.setenv("TOKEN_EXPIRY_SYSTEM_NAME", "Voltrack UAT")
    session = MagicMock()
    session.post.return_value = _resp()
    t.run(engine=_engine([_row(1, "a", NOW)]), session=session)
    assert session.post.call_args.args[0] == "http://localhost:8001/api/notifications/token-expiry/"
    assert session.post.call_args.kwargs["json"]["system"] == "Voltrack UAT"


def test_main_exit_codes(monkeypatch):
    monkeypatch.setattr("sys.argv", ["x"])
    monkeypatch.setattr(t, "run", lambda **k: {"failed": 1})
    with pytest.raises(SystemExit) as e:
        t.main()
    assert e.value.code == 1
    monkeypatch.setattr(t, "run", lambda **k: {"failed": 0})
    with pytest.raises(SystemExit) as e:
        t.main()
    assert e.value.code == 0

    def boom(**k):
        raise t.ConfigError("x")

    monkeypatch.setattr(t, "run", boom)
    with pytest.raises(SystemExit) as e:
        t.main()
    assert e.value.code == 2
