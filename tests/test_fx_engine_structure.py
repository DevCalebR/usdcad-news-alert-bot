from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fx_engine.core import structure


def _candle(t: datetime, price: float) -> structure.Candle:
    return structure.Candle(time=t, open=price, high=price + 0.2, low=price - 0.2, close=price)


def test_detect_swings_and_classify_bullish():
    # Zig-zag higher highs + higher lows.
    prices = [1, 3, 2, 4, 3, 5, 4, 6, 5]
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    candles = [_candle(start + timedelta(weeks=i), p) for i, p in enumerate(prices)]

    highs, lows = structure.detect_swings(candles, left=1, right=1)
    bias = structure.classify_weekly_bias(highs, lows)

    assert len(highs) >= 3
    assert len(lows) >= 3
    assert bias == "bullish"


def test_compute_structure_state_outputs_invalidation():
    prices = [10, 12, 11, 13, 12, 14, 13, 15, 14]
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    candles = [_candle(start + timedelta(weeks=i), p) for i, p in enumerate(prices)]

    state = structure.compute_structure_state(candles, swing_left=1, swing_right=1)

    assert state.available is True
    assert state.weekly_bias == "bullish"
    assert state.invalidation_level == state.swing_low
    assert state.swing_high is not None
    assert state.swing_low is not None

