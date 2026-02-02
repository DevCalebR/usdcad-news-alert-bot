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
        lambda: (html, {"calendar_source": "live", "calendar_source_age_minutes": 0}),
    )

    events = calendar_ff.fetch_events_usdcad_ff(days_ahead=36500)

    assert len(events) >= 3
    assert all(e["country"] in {"United States", "Canada"} for e in events)
    assert all(e["source"] == "forexfactory" for e in events)
    assert all(e["datetime_et"].tzinfo == ZoneInfo("America/New_York") for e in events)
    assert all(e["importance"] in {1, 2, 3} for e in events)
    assert {e["importance"] for e in events} == {1, 2, 3}
