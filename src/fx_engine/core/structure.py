from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from fx_engine.config import thresholds
from fx_engine.models.schemas import StructureState, SwingLevel, WeeklyBias


@dataclass(frozen=True)
class Candle:
    time: datetime
    open: float
    high: float
    low: float
    close: float


SwingKind = Literal["high", "low"]


@dataclass(frozen=True)
class SwingPoint:
    kind: SwingKind
    time: datetime
    price: float
    index: int


def detect_swings(
    candles: list[Candle], *, left: int, right: int
) -> tuple[list[SwingPoint], list[SwingPoint]]:
    if left < 1 or right < 1:
        raise ValueError("left/right must be >= 1")
    highs: list[SwingPoint] = []
    lows: list[SwingPoint] = []
    if len(candles) < left + right + 1:
        return highs, lows

    highs_series = [c.high for c in candles]
    lows_series = [c.low for c in candles]

    for i in range(left, len(candles) - right):
        h = highs_series[i]
        l = lows_series[i]
        if h > max(highs_series[i - left : i]) and h > max(highs_series[i + 1 : i + 1 + right]):
            highs.append(SwingPoint(kind="high", time=candles[i].time, price=h, index=i))
        if l < min(lows_series[i - left : i]) and l < min(lows_series[i + 1 : i + 1 + right]):
            lows.append(SwingPoint(kind="low", time=candles[i].time, price=l, index=i))
    return highs, lows


def classify_weekly_bias(
    swing_highs: list[SwingPoint], swing_lows: list[SwingPoint]
) -> WeeklyBias:
    if len(swing_highs) < 2 or len(swing_lows) < 2:
        return "neutral"

    h1, h2 = swing_highs[-2], swing_highs[-1]
    l1, l2 = swing_lows[-2], swing_lows[-1]

    highs_up = h2.price > h1.price
    lows_up = l2.price > l1.price
    highs_down = h2.price < h1.price
    lows_down = l2.price < l1.price

    if highs_up and lows_up:
        return "bullish"
    if highs_down and lows_down:
        return "bearish"
    return "neutral"


def compute_structure_state(
    weekly_candles: list[Candle],
    *,
    swing_left: int | None = None,
    swing_right: int | None = None,
) -> StructureState:
    left = thresholds.SWING_LEFT if swing_left is None else int(swing_left)
    right = thresholds.SWING_RIGHT if swing_right is None else int(swing_right)
    try:
        swing_highs, swing_lows = detect_swings(weekly_candles, left=left, right=right)
    except Exception as exc:
        return StructureState(
            available=False,
            error=str(exc),
            weekly_bias="neutral",
            swing_left=left,
            swing_right=right,
            warnings=["swing_detection_failed"],
        )

    bias = classify_weekly_bias(swing_highs, swing_lows)

    # Keep output compact: only include the last few swing points.
    recent_highs = swing_highs[-3:]
    recent_lows = swing_lows[-3:]
    recent_swing_highs = [SwingLevel(time_iso=h.time.isoformat(), price=h.price) for h in recent_highs]
    recent_swing_lows = [SwingLevel(time_iso=l.time.isoformat(), price=l.price) for l in recent_lows]

    swing_high = recent_highs[-1].price if recent_highs else None
    swing_low = recent_lows[-1].price if recent_lows else None
    range_mid = (swing_high + swing_low) / 2.0 if swing_high is not None and swing_low is not None else None

    invalidation = None
    if bias == "bullish":
        invalidation = swing_low
    elif bias == "bearish":
        invalidation = swing_high

    warnings: list[str] = []
    if bias != "neutral" and (swing_high is None or swing_low is None):
        warnings.append("missing_swing_levels")

    return StructureState(
        available=True,
        weekly_bias=bias,
        swing_left=left,
        swing_right=right,
        recent_swing_highs=recent_swing_highs,
        recent_swing_lows=recent_swing_lows,
        swing_high=swing_high,
        swing_low=swing_low,
        range_mid=range_mid,
        invalidation_level=invalidation,
        warnings=warnings,
    )

