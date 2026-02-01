import re
from zoneinfo import ZoneInfo

from usdcad_alerts import calendar_te


class DummyResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or []

    def json(self):
        return self._payload


def test_fetch_events_us_ca_parses_events(monkeypatch):
    fixture = [
        {
            "Country": "United States",
            "Category": "GDP",
            "Event": "GDP Growth Rate QoQ",
            "Importance": 3,
            "Date": "2026-02-01T13:30:00Z",
            "Forecast": "2.1",
            "Previous": "1.9",
            "Actual": "2.0",
        },
        {
            "Country": "Canada",
            "Category": "Employment",
            "Event": "Unemployment Rate",
            "Importance": "2",
            "Date": "2026-02-02T08:00:00",
        },
        {
            "Country": "Mexico",
            "Category": "GDP",
            "Event": "GDP Annual Growth Rate",
            "Importance": 2,
            "Date": "2026-02-01T12:00:00Z",
        },
        {
            "Country": "Sweden",
            "Category": "CPI",
            "Event": "Inflation Rate YoY",
            "Importance": 3,
            "Date": "2026-02-03T09:00:00+00:00",
        },
        {
            "Country": "Thailand",
            "Category": "PPI",
            "Event": "Producer Prices",
            "Importance": 1,
            "Date": "2026-02-04T10:00:00+00:00",
        },
    ]

    def fake_get(url, params, timeout):
        assert re.match(
            r"^https://api\.tradingeconomics\.com/calendar/country/united%20states,canada/\d{4}-\d{2}-\d{2}/\d{4}-\d{2}-\d{2}$",
            url,
        )
        assert params["c"] == "key"
        assert params["f"] == "json"
        return DummyResponse(payload=fixture)

    monkeypatch.setattr(calendar_te, "_get_te_api_key", lambda: "key")
    monkeypatch.setattr(calendar_te.requests, "get", fake_get)

    events = calendar_te.fetch_events_us_ca(days_ahead=1)

    assert len(events) == 2
    assert {event["country"] for event in events} == {"United States", "Canada"}
    for event in events:
        assert event["source"] == "tradingeconomics"
        assert isinstance(event["importance"], int)
        assert event["datetime_et"].tzinfo is not None
        assert event["datetime_et"].tzinfo == ZoneInfo("America/New_York")
        assert "country" in event
        assert "category" in event
        assert "event" in event
        assert "forecast" in event
        assert "previous" in event
        assert "actual" in event

    assert events[0]["forecast"] == 2.1
    assert events[0]["previous"] == 1.9
    assert events[0]["actual"] == 2.0
    assert events[1]["forecast"] is None
    assert events[1]["previous"] is None
    assert events[1]["actual"] is None


def test_fetch_events_us_ca_accepts_country_variants(monkeypatch):
    fixture = [
        {
            "Country": " USA ",
            "Category": "Jobs",
            "Event": "NFP",
            "Importance": 3,
            "Date": "2026-02-05T13:30:00Z",
        },
        {
            "Country": "United States of America",
            "Category": "CPI",
            "Event": "Inflation Rate YoY",
            "Importance": 3,
            "Date": "2026-02-06T13:30:00Z",
        },
        {
            "Country": "Mexico",
            "Category": "GDP",
            "Event": "GDP Annual Growth Rate",
            "Importance": 2,
            "Date": "2026-02-06T12:00:00Z",
        },
    ]

    monkeypatch.setattr(calendar_te, "_get_te_api_key", lambda: "key")
    monkeypatch.setattr(calendar_te.requests, "get", lambda url, params, timeout: DummyResponse(payload=fixture))

    events = calendar_te.fetch_events_us_ca(days_ahead=1)

    assert len(events) == 2
    assert {calendar_te.normalize_country(e["country"]) for e in events} == {
        "usa",
        "united states of america",
    }
