from datetime import datetime
from zoneinfo import ZoneInfo

from usdcad_alerts import rules


def _event(importance=3):
    return {
        "event": "CPI y/y",
        "country": "United States",
        "importance": importance,
        "datetime_et": datetime(2026, 2, 3, 8, 30, tzinfo=ZoneInfo("America/New_York")),
    }


def _ctx(**kwargs):
    base = {
        "available": True,
        "spread_pips": 1.2,
        "atr_pips": 10.0,
        "move_since_session_open_pips": 5.0,
    }
    base.update(kwargs)
    return base


def test_no_trade_when_spread_too_high(monkeypatch):
    monkeypatch.setattr(rules.config, "get_spread_max_pips", lambda: 2.5)
    result = rules.evaluate_tradeability(_event(), _ctx(spread_pips=3.1), [])
    assert result["tradeable"] is False
    assert any("Spread too wide" in reason for reason in result["reasons"])


def test_no_trade_when_importance_too_low(monkeypatch):
    monkeypatch.setattr(rules.config, "get_no_trade_importance_min", lambda: 3)
    result = rules.evaluate_tradeability(_event(importance=2), _ctx(), [])
    assert result["tradeable"] is False
    assert any("Importance below threshold" in reason for reason in result["reasons"])


def test_no_trade_when_extended_beyond_atr(monkeypatch):
    monkeypatch.setattr(rules.config, "get_atr_mult_extended", lambda: 1.5)
    result = rules.evaluate_tradeability(
        _event(),
        _ctx(atr_pips=10.0, move_since_session_open_pips=20.0),
        [],
    )
    assert result["tradeable"] is False
    assert any("Already extended" in reason for reason in result["reasons"])


def test_no_trade_when_overlap_high_event(monkeypatch):
    monkeypatch.setattr(rules.config, "get_no_trade_if_overlap_min", lambda: 30)
    base_event = _event()
    neighbor = {
        "event": "Employment Change",
        "country": "Canada",
        "importance": 3,
        "datetime_et": datetime(2026, 2, 3, 8, 45, tzinfo=ZoneInfo("America/New_York")),
    }
    result = rules.evaluate_tradeability(base_event, _ctx(), [base_event, neighbor])
    assert result["tradeable"] is False
    assert any("Overlapping high-impact" in reason for reason in result["reasons"])
