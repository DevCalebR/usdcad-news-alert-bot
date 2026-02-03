import json
import os
from datetime import datetime

import pytest

from usdcad_alerts.integrations import fred
from usdcad_alerts.signals import macro_bias
from usdcad_alerts import config


@pytest.fixture()
def macro_cache_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "get_macro_cache_dir", lambda: str(tmp_path))
    monkeypatch.setattr(config, "get_macro_refresh_minutes", lambda: 360)
    monkeypatch.setattr(config, "get_fred_api_key", lambda: "test")
    return tmp_path


def test_fred_cache_fresh_skips_http(macro_cache_dir, monkeypatch):
    series_id = "TESTSERIES"
    cache_path = macro_cache_dir / "fred" / f"{series_id}.json"
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "observations": [
            {"date": "2024-01-01", "value": "1.5"},
            {"date": "2024-01-02", "value": "1.6"},
        ]
    }
    cache_path.write_text(json.dumps(payload), encoding="utf-8")
    now = datetime.now().timestamp()
    os.utime(cache_path, (now, now))

    def _boom(*args, **kwargs):
        raise AssertionError("HTTP call should not occur when cache is fresh")

    monkeypatch.setattr(fred.requests, "get", _boom)

    series = fred.get_series(series_id)
    assert series == [
        (datetime.strptime("2024-01-01", "%Y-%m-%d").date(), 1.5),
        (datetime.strptime("2024-01-02", "%Y-%m-%d").date(), 1.6),
    ]


def test_fred_parsing_ignores_missing_values(macro_cache_dir, monkeypatch):
    series_id = "TESTSERIES2"
    cache_path = macro_cache_dir / "fred" / f"{series_id}.json"
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "observations": [
            {"date": "2024-01-01", "value": "."},
            {"date": "2024-01-02", "value": ""},
            {"date": "2024-01-03", "value": "2.1"},
        ]
    }
    cache_path.write_text(json.dumps(payload), encoding="utf-8")
    now = datetime.now().timestamp()
    os.utime(cache_path, (now, now))

    monkeypatch.setattr(fred.requests, "get", lambda *args, **kwargs: None)

    series = fred.get_series(series_id)
    assert series == [(datetime.strptime("2024-01-03", "%Y-%m-%d").date(), 2.1)]


def test_macro_bias_scoring_deterministic():
    drivers = {
        "rate_diff_trend": {"direction": 1, "strength": 0.8, "age_minutes": 30},
        "oil_trend": {"direction": 1, "strength": 0.6, "age_minutes": 30},
        "inflation_diff_trend": {"direction": -1, "strength": 0.4, "age_minutes": 30},
    }
    result = macro_bias.score_macro(drivers, warnings=[])
    assert result["bias"] == "BULLISH_USDCAD"
    assert result["action"] == "BUY USD/CAD"
    assert result["confidence"] >= 0
    assert "rate diff" in result["top_drivers"][0]


def test_macro_bias_stale_driver_reduces_confidence(monkeypatch):
    monkeypatch.setattr(config, "get_macro_refresh_minutes", lambda: 360)
    fresh = {
        "rate_diff_trend": {"direction": 1, "strength": 1.0, "age_minutes": 30},
        "oil_trend": {"direction": 1, "strength": 0.6, "age_minutes": 30},
        "inflation_diff_trend": {"direction": 1, "strength": 0.5, "age_minutes": 30},
    }
    stale = {
        "rate_diff_trend": {"direction": 1, "strength": 1.0, "age_minutes": 720},
        "oil_trend": {"direction": 1, "strength": 0.6, "age_minutes": 720},
        "inflation_diff_trend": {"direction": 1, "strength": 0.5, "age_minutes": 720},
    }
    fresh_result = macro_bias.score_macro(fresh, warnings=[])
    stale_result = macro_bias.score_macro(stale, warnings=[])
    assert stale_result["confidence"] < fresh_result["confidence"]


def test_macro_bias_conflict_reduces_confidence(monkeypatch):
    monkeypatch.setattr(config, "get_macro_refresh_minutes", lambda: 360)
    aligned = {
        "rate_diff_trend": {"direction": 1, "strength": 0.9, "age_minutes": 30},
        "oil_trend": {"direction": 1, "strength": 0.7, "age_minutes": 30},
        "inflation_diff_trend": {"direction": 1, "strength": 0.6, "age_minutes": 30},
    }
    mixed = {
        "rate_diff_trend": {"direction": 1, "strength": 0.9, "age_minutes": 30},
        "oil_trend": {"direction": -1, "strength": 0.7, "age_minutes": 30},
        "inflation_diff_trend": {"direction": 1, "strength": 0.6, "age_minutes": 30},
    }
    aligned_result = macro_bias.score_macro(aligned, warnings=[])
    mixed_result = macro_bias.score_macro(mixed, warnings=[])
    assert mixed_result["confidence"] < aligned_result["confidence"]
    assert "MIXED" in " ".join(mixed_result["warnings"])


def test_macro_bias_dominant_driver_keeps_bias(monkeypatch):
    monkeypatch.setattr(config, "get_macro_refresh_minutes", lambda: 360)
    drivers = {
        "rate_diff_trend": {"direction": 1, "strength": 1.0, "age_minutes": 30},
        "oil_trend": {"direction": -1, "strength": 0.2, "age_minutes": 30},
        "inflation_diff_trend": {"direction": -1, "strength": 0.1, "age_minutes": 30},
    }
    result = macro_bias.score_macro(drivers, warnings=[])
    assert result["bias"] == "BULLISH_USDCAD"
