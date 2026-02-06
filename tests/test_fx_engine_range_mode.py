from __future__ import annotations

from datetime import datetime, timezone

from fx_engine.core.decision import should_alert
from fx_engine.models.schemas import (
    CatalystState,
    DecisionState,
    EconomicEvent,
    RegimeState,
    StructureState,
    VolatilityState,
)


def _base_states(*, current_mid: float, atr: float, filters: list[str] | None = None, swing_high: float | None = 1.10, swing_low: float | None = 1.00):
    regime = RegimeState(
        available=True,
        base_currency="EUR",
        quote_currency="USD",
        lookback_trend_observations=20,
        flat_threshold=0.0005,
        score_threshold=0.35,
        base_pressure=1.0,
        quote_pressure=0.0,
        regime="base_dominant",
        confidence=0.8,
        drivers=[],
        warnings=[],
    )
    structure = StructureState(
        available=True,
        weekly_bias="neutral",
        swing_left=3,
        swing_right=3,
        recent_swing_highs=[],
        recent_swing_lows=[],
        swing_high=swing_high,
        swing_low=swing_low,
        range_mid=((swing_high + swing_low) / 2.0) if swing_high is not None and swing_low is not None else None,
        invalidation_level=None,
        warnings=[],
    )
    catalyst = CatalystState(
        available=True,
        calendar_source="cache",
        calendar_source_age_minutes=1,
        lookahead_hours=72,
        relevance_threshold=0.75,
        next_event=EconomicEvent(
            name="CPI y/y",
            currency="USD",
            impact="high",
            time_local_iso="2026-02-06T08:30:00-05:00",
            forecast=2.0,
            previous=1.9,
            actual=None,
        ),
        relevance_score=0.9,
        time_to_event_minutes=120,
        blackout_pre_minutes=30,
        blackout_post_minutes=15,
        within_blackout_window=False,
        warnings=[],
    )
    vol = VolatilityState(
        available=True,
        current_bid=current_mid,
        current_ask=current_mid,
        current_mid=current_mid,
        pip_multiplier=10000,
        max_spread_pips=3.0,
        spread_pips=1.0,
        atr_periods=14,
        atr=atr,
        atr_pips=atr * 10000,
        reference_level=structure.range_mid,
        extension_atr=0.6,
        extension_atr_max=1.8,
        filters=list(filters or []),
        warnings=[],
    )
    return regime, structure, catalyst, vol


def test_range_mode_alert_triggers_near_edge_when_all_gates_pass():
    # swing_high=1.10, current_mid=1.08, atr=0.05 -> 0.40 ATR from range high.
    regime, structure, catalyst, vol = _base_states(current_mid=1.08, atr=0.05)
    decision = should_alert(regime=regime, structure=structure, catalyst=catalyst, volatility=vol)
    assert decision.should_alert is True
    assert decision.telegram_message
    assert "MODE: RANGE (event-risk)" in decision.telegram_message
    assert "Near edge:" in decision.telegram_message


def test_range_mode_does_not_trigger_mid_range():
    # current_mid at mid -> 1.0 ATR from each edge (atr=0.05, half-range=0.05).
    regime, structure, catalyst, vol = _base_states(current_mid=1.05, atr=0.05)
    decision = should_alert(regime=regime, structure=structure, catalyst=catalyst, volatility=vol)
    assert decision.should_alert is False
    assert "weekly_bias_neutral" in decision.reasons
    assert "range_mode_not_near_edge" in decision.reasons


def test_range_mode_still_requires_extension_ok():
    regime, structure, catalyst, vol = _base_states(current_mid=1.08, atr=0.05, filters=["too_extended"])
    decision = should_alert(regime=regime, structure=structure, catalyst=catalyst, volatility=vol)
    assert decision.should_alert is False
    assert "too_extended" in decision.reasons
    assert "range_mode_not_near_edge" not in decision.reasons


def test_range_mode_missing_levels_suppresses():
    regime, structure, catalyst, vol = _base_states(current_mid=1.08, atr=0.05, swing_high=None, swing_low=1.00)
    decision = should_alert(regime=regime, structure=structure, catalyst=catalyst, volatility=vol)
    assert decision.should_alert is False
    assert "weekly_bias_neutral" in decision.reasons
    assert "range_mode_missing_levels" in decision.reasons

