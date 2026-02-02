from datetime import datetime
from zoneinfo import ZoneInfo

from usdcad_alerts import formatters


def _event():
    return {
        "event": "CPI y/y",
        "country": "United States",
        "importance": 3,
        "datetime_et": datetime(2026, 2, 3, 8, 30, tzinfo=ZoneInfo("America/New_York")),
        "forecast": 2.5,
        "previous": 2.3,
    }


def _bias():
    return {"bias": "BUY", "confidence": 0.7}


def test_tradeable_message_contains_conditional_plan(monkeypatch):
    monkeypatch.setattr(formatters.config, "get_plan_mode", lambda: "conditional")
    monkeypatch.setattr(formatters.config, "get_spread_max_pips", lambda: 2.5)
    message = formatters.format_pre_event_alert(
        _event(),
        {"available": True, "current_price": 1.35, "spread_pips": 1.1, "atr_pips": 9.5, "extension_ratio": 0.8},
        _bias(),
        60,
        {"tradeable": True, "reasons": []},
    )
    assert "Plan: CONDITIONAL PLAN" in message
    assert "If actual beats forecast materially" in message
    assert "spread widens above 2.5 pips" in message


def test_non_tradeable_or_unavailable_context_forces_no_trade(monkeypatch):
    monkeypatch.setattr(formatters.config, "get_plan_mode", lambda: "conditional")
    message = formatters.format_pre_event_alert(
        _event(),
        {"available": False, "reason": "oanda unavailable"},
        _bias(),
        15,
        {"tradeable": False, "reasons": ["Price context unavailable: oanda unavailable"]},
    )
    assert "Plan: NO-TRADE" in message
    assert "Price context unavailable" in message
    assert "Market context: unavailable" in message


def test_calendar_source_not_included_by_default():
    event = _event()
    event["calendar_source_line"] = "Calendar source: live (forexfactory)"
    message = formatters.format_pre_event_alert(
        event,
        {"available": True, "current_price": 1.35, "spread_pips": 1.1, "atr_pips": 9.5, "extension_ratio": 0.8},
        _bias(),
        60,
        {"tradeable": True, "reasons": []},
    )
    assert "Calendar source:" not in message
