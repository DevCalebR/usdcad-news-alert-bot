import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from usdcad_alerts import calendar_ff


def test_parse_number_variants():
    assert calendar_ff.parse_number("235K") == 235000
    assert calendar_ff.parse_number("1.2M") == 1200000
    assert calendar_ff.parse_number("3B") == 3000000000
    assert calendar_ff.parse_number("0.3%") == 0.3
    assert calendar_ff.parse_number("1.234") == 1.234
    assert calendar_ff.parse_number("—") is None


def test_fetch_events_usdcad_ff_parses_and_filters(monkeypatch):
    fixture_path = Path("tests/fixtures/forexfactory_calendar_sample.html")
    html = fixture_path.read_text(encoding="utf-8")
    monkeypatch.setattr(
        calendar_ff,
        "_fetch_calendar_html_with_meta",
        lambda *args, **kwargs: (
            html,
            {
                "calendar_source": "live",
                "calendar_source_age_minutes": 0,
                "cache_stale": False,
                "live_fetch_ok": True,
            },
        ),
    )

    events = calendar_ff.fetch_events_usdcad_ff(days_ahead=36500)

    assert len(events) >= 3
    assert all(e["country"] in {"United States", "Canada"} for e in events)
    assert all(e["source"] == "forexfactory" for e in events)
    assert all(e["datetime_et"].tzinfo == ZoneInfo("America/New_York") for e in events)
    assert all(e["importance"] in {1, 2, 3} for e in events)
    assert {e["importance"] for e in events} == {1, 2, 3}


def test_snapshot_written_after_successful_parse(monkeypatch, tmp_path):
    fixture_path = Path("tests/fixtures/forexfactory_calendar_sample.html")
    html = fixture_path.read_text(encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        calendar_ff,
        "_fetch_calendar_html_with_meta",
        lambda *args, **kwargs: (
            html,
            {
                "calendar_source": "live",
                "calendar_source_age_minutes": 0,
                "cache_stale": False,
                "live_fetch_ok": True,
            },
        ),
    )

    events, meta = calendar_ff.fetch_events_usdcad_ff_with_meta(days_ahead=36500)

    assert events
    snapshot_path = tmp_path / ".state" / "calendar_snapshot.json"
    assert snapshot_path.exists()
    payload = json.loads(snapshot_path.read_text(encoding="utf-8"))
    assert payload["source"] == "forexfactory_live"
    assert payload["events"]
    assert isinstance(payload["events"][0]["datetime_et"], str)
    assert meta["calendar_source"] == "live"


def test_snapshot_fallback_used_when_live_fails_and_cache_missing(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    now = datetime.now(timezone.utc)
    snapshot_path = tmp_path / ".state" / "calendar_snapshot.json"
    snapshot_path.parent.mkdir(parents=True, exist_ok=True)
    snapshot_path.write_text(
        json.dumps(
            {
                "generated_at": now.isoformat(),
                "source": "forexfactory_live",
                "events": [
                    {
                        "country": "United States",
                        "category": "",
                        "event": "Test Event",
                        "importance": 3,
                        "datetime_et": now.astimezone(ZoneInfo("America/New_York")).isoformat(),
                        "forecast": 1.0,
                        "previous": 0.9,
                        "actual": None,
                        "source": "forexfactory",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(calendar_ff.config, "get_calendar_snapshot_max_age_minutes", lambda: 1440)
    monkeypatch.setattr(
        calendar_ff,
        "_fetch_calendar_html_with_meta",
        lambda *args, **kwargs: ("", {"calendar_source": "unavailable", "calendar_source_age_minutes": None, "live_fetch_ok": False}),
    )

    events, meta = calendar_ff.fetch_events_usdcad_ff_with_meta(days_ahead=1)

    assert events
    assert meta["calendar_source"] == "snapshot"
    assert meta["calendar_source_age_minutes"] is not None


def test_snapshot_too_old_returns_unavailable(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    old_time = datetime.now(timezone.utc) - timedelta(minutes=2000)
    snapshot_path = tmp_path / ".state" / "calendar_snapshot.json"
    snapshot_path.parent.mkdir(parents=True, exist_ok=True)
    snapshot_path.write_text(
        json.dumps(
            {
                "generated_at": old_time.isoformat(),
                "source": "forexfactory_live",
                "events": [
                    {
                        "country": "United States",
                        "category": "",
                        "event": "Old Event",
                        "importance": 3,
                        "datetime_et": old_time.astimezone(ZoneInfo("America/New_York")).isoformat(),
                        "forecast": 1.0,
                        "previous": 0.9,
                        "actual": None,
                        "source": "forexfactory",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(calendar_ff.config, "get_calendar_snapshot_max_age_minutes", lambda: 60)
    monkeypatch.setattr(
        calendar_ff,
        "_fetch_calendar_html_with_meta",
        lambda *args, **kwargs: ("", {"calendar_source": "unavailable", "calendar_source_age_minutes": None, "live_fetch_ok": False}),
    )

    events, meta = calendar_ff.fetch_events_usdcad_ff_with_meta(days_ahead=1)

    assert events == []
    assert meta["calendar_source"] == "unavailable"


def test_calendar_audit_meta_parses_timezone_and_fetch_url(monkeypatch, tmp_path):
    fixture_path = Path("tests/fixtures/forexfactory_calendar_sample.html")
    html = fixture_path.read_text(encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(calendar_ff, "CACHE_PATH", tmp_path / "ff_cache.html")
    monkeypatch.setattr(
        calendar_ff,
        "_fetch_calendar_html_live",
        lambda url=None: (html, 200, "https://www.forexfactory.com/calendar?week=this"),
    )
    monkeypatch.setattr(calendar_ff, "_validate_calendar_html", lambda html, now_et=None: (True, {}))

    html_out, meta = calendar_ff._fetch_calendar_html_with_meta(force_live=True)

    assert html_out == html
    assert meta["fetch_url"] == "https://www.forexfactory.com/calendar?week=this"
    assert meta["page_reported_timezone"] == "America/New_York"
    assert meta["printed_at_text"] == "Printed Feb 8, 2026 at 7:31pm"
    assert meta["calendar_html_hash"]
    assert meta["fetched_at_utc"]
