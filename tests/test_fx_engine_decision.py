from __future__ import annotations

from fx_engine.core.decision import should_alert
from fx_engine.models.schemas import CatalystState, RegimeState, StructureState, VolatilityState


def _base_states():
    regime = RegimeState(
        available=True,
        base_currency="USD",
        quote_currency="CAD",
        lookback_trend_observations=20,
        flat_threshold=0.0005,
        score_threshold=0.35,
        base_pressure=1.0,
        quote_pressure=0.0,
        regime="base_dominant",
        confidence=0.9,
        drivers=[],
        warnings=[],
    )
    structure = StructureState(
        available=True,
        weekly_bias="bullish",
        swing_left=3,
        swing_right=3,
        recent_swing_highs=[],
        recent_swing_lows=[],
        swing_high=1.40,
        swing_low=1.30,
        range_mid=1.35,
        invalidation_level=1.30,
        warnings=[],
    )
    catalyst = CatalystState(
        available=True,
        calendar_source="cache",
        calendar_source_age_minutes=5,
        lookahead_hours=72,
        relevance_threshold=0.75,
        next_event=None,
        relevance_score=0.90,
        time_to_event_minutes=120,
        blackout_pre_minutes=30,
        blackout_post_minutes=15,
        within_blackout_window=False,
        warnings=[],
    )
    vol = VolatilityState(
        available=True,
        current_bid=1.3499,
        current_ask=1.3501,
        current_mid=1.3500,
        pip_multiplier=10000,
        max_spread_pips=2.5,
        spread_pips=2.0,
        atr_periods=14,
        atr=0.0010,
        atr_pips=10.0,
        reference_level=1.30,
        extension_atr=1.0,
        extension_atr_max=1.8,
        filters=[],
        warnings=[],
    )
    return regime, structure, catalyst, vol


def test_decision_alerts_when_all_gates_pass():
    regime, structure, catalyst, vol = _base_states()
    decision = should_alert(regime=regime, structure=structure, catalyst=catalyst, volatility=vol)
    assert decision.should_alert is True
    assert decision.telegram_message


def test_decision_suppresses_on_neutral_regime():
    regime, structure, catalyst, vol = _base_states()
    regime = regime.model_copy(update={"regime": "Neutral_transition"})
    decision = should_alert(regime=regime, structure=structure, catalyst=catalyst, volatility=vol)
    assert decision.should_alert is False
    assert "regime_neutral_transition" in decision.reasons


def test_decision_suppresses_on_wide_spread():
    regime, structure, catalyst, vol = _base_states()
    vol = vol.model_copy(update={"filters": ["spread_wide"]})
    decision = should_alert(regime=regime, structure=structure, catalyst=catalyst, volatility=vol)
    assert decision.should_alert is False
    assert "spread_wide" in decision.reasons

