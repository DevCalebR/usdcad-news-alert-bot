from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fx_engine.core import structure, volatility
from fx_engine.models.schemas import StructureState


def _daily_candle(t: datetime, high: float, low: float, close: float) -> structure.Candle:
    return structure.Candle(time=t, open=close, high=high, low=low, close=close)


def test_atr_constant_range_is_expected_value():
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    candles = [_daily_candle(start + timedelta(days=i), high=10.0, low=9.0, close=9.5) for i in range(20)]
    value = volatility.atr(candles, periods=14)
    assert value == 1.0


def test_extension_filter_flags_too_extended():
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    daily = [_daily_candle(start + timedelta(days=i), high=10.0, low=9.0, close=9.5) for i in range(20)]

    structure_state = StructureState(
        available=True,
        weekly_bias="bullish",
        swing_left=3,
        swing_right=3,
        recent_swing_highs=[],
        recent_swing_lows=[],
        swing_high=15.0,
        swing_low=10.0,
        range_mid=12.5,
        invalidation_level=10.0,
        warnings=[],
    )

    pricing = volatility.Pricing(bid=11.9999, ask=12.0001, mid=12.0)
    state = volatility.compute_volatility_state(
        pip_multiplier=10000,
        max_spread_pips=2.5,
        extension_atr_max=1.8,
        pricing=pricing,
        daily_candles=daily,
        structure=structure_state,
        atr_periods=14,
    )

    assert state.available is True
    assert state.extension_atr is not None
    assert state.extension_atr > 1.8
    assert "too_extended" in state.filters


def test_spread_filter_flags_wide_spread():
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    daily = [_daily_candle(start + timedelta(days=i), high=2.0, low=1.0, close=1.5) for i in range(20)]

    structure_state = StructureState(
        available=True,
        weekly_bias="neutral",
        swing_left=3,
        swing_right=3,
        recent_swing_highs=[],
        recent_swing_lows=[],
        swing_high=2.0,
        swing_low=1.0,
        range_mid=1.5,
        invalidation_level=None,
        warnings=[],
    )

    # 5 pips spread with pip_multiplier=10000.
    pricing = volatility.Pricing(bid=1.0000, ask=1.0005, mid=1.00025)
    state = volatility.compute_volatility_state(
        pip_multiplier=10000,
        max_spread_pips=2.5,
        extension_atr_max=1.8,
        pricing=pricing,
        daily_candles=daily,
        structure=structure_state,
        atr_periods=14,
    )

    assert "spread_wide" in state.filters


def test_usdjpy_spread_3pips_ok_when_max_4pips():
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    daily = [_daily_candle(start + timedelta(days=i), high=151.0, low=149.0, close=150.0) for i in range(20)]

    pricing = volatility.Pricing(bid=150.00, ask=150.03, mid=150.015)  # 3.0 pips with pip_multiplier=100
    structure_state = StructureState(
        available=True,
        weekly_bias="neutral",
        swing_left=3,
        swing_right=3,
        recent_swing_highs=[],
        recent_swing_lows=[],
        swing_high=151.0,
        swing_low=149.0,
        range_mid=pricing.mid,
        invalidation_level=None,
        warnings=[],
    )

    state = volatility.compute_volatility_state(
        pip_multiplier=100,
        max_spread_pips=4.0,
        extension_atr_max=1.8,
        pricing=pricing,
        daily_candles=daily,
        structure=structure_state,
        atr_periods=14,
    )

    assert "spread_wide" not in state.filters


def test_gbpusd_spread_4pips_ok_when_max_5pips():
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    daily = [_daily_candle(start + timedelta(days=i), high=1.3100, low=1.2900, close=1.3000) for i in range(20)]

    pricing = volatility.Pricing(bid=1.3000, ask=1.3004, mid=1.3002)  # 4.0 pips with pip_multiplier=10000
    structure_state = StructureState(
        available=True,
        weekly_bias="neutral",
        swing_left=3,
        swing_right=3,
        recent_swing_highs=[],
        recent_swing_lows=[],
        swing_high=1.31,
        swing_low=1.29,
        range_mid=pricing.mid,
        invalidation_level=None,
        warnings=[],
    )

    state = volatility.compute_volatility_state(
        pip_multiplier=10000,
        max_spread_pips=5.0,
        extension_atr_max=1.8,
        pricing=pricing,
        daily_candles=daily,
        structure=structure_state,
        atr_periods=14,
    )

    assert "spread_wide" not in state.filters
