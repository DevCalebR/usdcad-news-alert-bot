from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fx_engine.ops import dedupe
from fx_engine.models.schemas import CatalystState, DecisionState, EconomicEvent, EngineResult, RegimeState, StructureState, VolatilityState


def _event(*, name: str, time_iso: str) -> EconomicEvent:
    return EconomicEvent(
        name=name,
        currency="USD",
        impact="high",
        time_local_iso=time_iso,
        forecast=None,
        previous=None,
        actual=None,
    )


def test_dedupe_suppresses_second_send_within_window(tmp_path: Path):
    state_path = tmp_path / "last_alerts.json"
    now = datetime(2026, 2, 5, 14, 0, tzinfo=timezone.utc)
    event = _event(name="CPI y/y", time_iso="2026-02-05T08:30:00-05:00")
    key = dedupe.build_dedupe_key(pair="USD_CAD", event=event)

    decision1 = dedupe.check_dedupe(dedupe_key=key, now_utc=now, window_seconds=21600, state_path=state_path)
    assert decision1.should_send is True

    dedupe.mark_sent(dedupe_key=key, sent_at_utc=now, state_path=state_path)

    decision2 = dedupe.check_dedupe(
        dedupe_key=key,
        now_utc=now + timedelta(minutes=5),
        window_seconds=21600,
        state_path=state_path,
    )
    assert decision2.should_send is False
    assert decision2.age_seconds is not None
    assert decision2.age_seconds < 21600


def test_dedupe_allows_different_event_key(tmp_path: Path):
    state_path = tmp_path / "last_alerts.json"
    now = datetime(2026, 2, 5, 14, 0, tzinfo=timezone.utc)
    event1 = _event(name="CPI y/y", time_iso="2026-02-05T08:30:00-05:00")
    key1 = dedupe.build_dedupe_key(pair="USD_CAD", event=event1)
    dedupe.mark_sent(dedupe_key=key1, sent_at_utc=now, state_path=state_path)

    # Different event time -> different key -> should send.
    event2 = _event(name="CPI y/y", time_iso="2026-02-05T10:00:00-05:00")
    key2 = dedupe.build_dedupe_key(pair="USD_CAD", event=event2)
    decision = dedupe.check_dedupe(
        dedupe_key=key2,
        now_utc=now + timedelta(minutes=5),
        window_seconds=21600,
        state_path=state_path,
    )
    assert decision.should_send is True


def test_dedupe_key_differs_between_range_and_trend_modes():
    now = datetime(2026, 2, 5, 14, 0, tzinfo=timezone.utc)
    event = _event(name="CPI y/y", time_iso="2026-02-05T08:30:00-05:00")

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
    catalyst = CatalystState(
        available=True,
        calendar_source="cache",
        calendar_source_age_minutes=1,
        lookahead_hours=72,
        relevance_threshold=0.75,
        next_event=event,
        relevance_score=0.9,
        time_to_event_minutes=60,
        blackout_pre_minutes=30,
        blackout_post_minutes=15,
        within_blackout_window=False,
        warnings=[],
    )
    vol = VolatilityState(
        available=True,
        current_bid=1.0,
        current_ask=1.0,
        current_mid=1.0,
        pip_multiplier=10000,
        max_spread_pips=3.0,
        spread_pips=1.0,
        atr_periods=14,
        atr=0.01,
        atr_pips=100.0,
        reference_level=1.0,
        extension_atr=0.5,
        extension_atr_max=1.8,
        filters=[],
        warnings=[],
    )
    decision = DecisionState(should_alert=True, reasons=[], gates={}, telegram_message="ok")

    trend = EngineResult(
        timestamp=now,
        pair="EUR_USD",
        base_currency="EUR",
        quote_currency="USD",
        regime=regime,
        structure=StructureState(
            available=True,
            weekly_bias="bullish",
            swing_left=3,
            swing_right=3,
            recent_swing_highs=[],
            recent_swing_lows=[],
            swing_high=1.2,
            swing_low=1.0,
            range_mid=1.1,
            invalidation_level=1.0,
            warnings=[],
        ),
        catalyst=catalyst,
        volatility=vol,
        decision=decision,
    )

    range_ = trend.model_copy(
        update={
            "structure": trend.structure.model_copy(update={"weekly_bias": "neutral", "invalidation_level": None}),
        }
    )

    key_trend = dedupe.dedupe_key_from_result(trend)
    key_range = dedupe.dedupe_key_from_result(range_)

    assert key_trend is not None and key_range is not None
    assert key_trend != key_range
    assert "|mode=trend" in key_trend
    assert "|mode=range" in key_range
