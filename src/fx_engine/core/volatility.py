from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from fx_engine.config import thresholds
from fx_engine.core.structure import Candle
from fx_engine.models.schemas import StructureState, VolatilityState

ExtensionModeUsed = Literal["RANGE", "TREND", "INFERRED_RANGE", "INFERRED_TREND"]
ReferenceLevelSource = Literal["range_mid", "swing_high", "swing_low", "disabled"]

_INFERRED_RANGE_MID_FRACTION = 0.25


@dataclass(frozen=True)
class Pricing:
    bid: float
    ask: float
    mid: float
    time: datetime | None = None


def _true_range(current: Candle, prev_close: float) -> float:
    return max(
        current.high - current.low,
        abs(current.high - prev_close),
        abs(current.low - prev_close),
    )


def atr(candles: list[Candle], *, periods: int) -> float | None:
    if len(candles) <= periods:
        return None
    trs: list[float] = []
    for idx in range(-periods, 0):
        current = candles[idx]
        prev_close = candles[idx - 1].close
        trs.append(_true_range(current, prev_close))
    if not trs:
        return None
    return sum(trs) / len(trs)


def spread_pips(*, bid: float, ask: float, pip_multiplier: int) -> float:
    return (ask - bid) * pip_multiplier


def extension_atr(*, current_mid: float, reference_level: float, atr_value: float) -> float:
    if atr_value <= 0:
        return 0.0
    return abs(current_mid - reference_level) / atr_value


@dataclass(frozen=True)
class ExtensionAnchor:
    reference_level: float | None
    reference_level_source: ReferenceLevelSource
    mode_used: ExtensionModeUsed


def _normalize_mode(mode: str | None) -> Literal["RANGE", "TREND"] | None:
    if not mode:
        return None
    text = str(mode).strip().lower()
    if text == "range":
        return "RANGE"
    if text == "trend":
        return "TREND"
    return None


def _infer_extension_mode(
    *,
    structure: StructureState,
    current_mid: float | None,
) -> ExtensionModeUsed:
    if structure.weekly_bias == "neutral":
        return "INFERRED_RANGE"

    swing_high = structure.swing_high
    swing_low = structure.swing_low
    range_mid = structure.range_mid
    if current_mid is None or swing_high is None or swing_low is None or range_mid is None:
        return "INFERRED_TREND"

    high = max(float(swing_high), float(swing_low))
    low = min(float(swing_high), float(swing_low))
    if not (low <= float(current_mid) <= high):
        return "INFERRED_TREND"

    span = high - low
    if span <= 0:
        return "INFERRED_TREND"

    mid_dist = abs(float(current_mid) - float(range_mid))
    if mid_dist <= span * _INFERRED_RANGE_MID_FRACTION:
        return "INFERRED_RANGE"
    return "INFERRED_TREND"


def choose_extension_anchor(
    *,
    structure: StructureState,
    current_mid: float | None,
    mode: str | None = None,
) -> ExtensionAnchor:
    # Extension anchor rules:
    # - RANGE: anchor to range_mid.
    # - TREND: bullish -> swing_high, bearish -> swing_low, neutral -> range_mid or disabled.
    # - If mode is missing, infer RANGE when weekly bias is neutral or price is near mid within the swing range.
    mode_hint = _normalize_mode(mode or getattr(structure, "mode", None))
    if mode_hint is None:
        mode_used: ExtensionModeUsed = _infer_extension_mode(structure=structure, current_mid=current_mid)
    else:
        mode_used = mode_hint

    if mode_used in {"RANGE", "INFERRED_RANGE"}:
        return ExtensionAnchor(
            reference_level=structure.range_mid,
            reference_level_source="range_mid",
            mode_used=mode_used,
        )

    if structure.weekly_bias == "bullish":
        return ExtensionAnchor(
            reference_level=structure.swing_high,
            reference_level_source="swing_high",
            mode_used=mode_used,
        )
    if structure.weekly_bias == "bearish":
        return ExtensionAnchor(
            reference_level=structure.swing_low,
            reference_level_source="swing_low",
            mode_used=mode_used,
        )

    if structure.range_mid is None:
        return ExtensionAnchor(
            reference_level=None,
            reference_level_source="disabled",
            mode_used=mode_used,
        )
    return ExtensionAnchor(
        reference_level=structure.range_mid,
        reference_level_source="range_mid",
        mode_used=mode_used,
    )


def compute_volatility_state(
    *,
    pip_multiplier: int,
    max_spread_pips: float,
    extension_atr_max: float | None,
    pricing: Pricing,
    daily_candles: list[Candle],
    structure: StructureState,
    atr_periods: int | None = None,
    mode: str | None = None,
) -> VolatilityState:
    periods = thresholds.ATR_PERIODS if atr_periods is None else int(atr_periods)
    atr_value = atr(daily_candles, periods=periods)
    spread = spread_pips(bid=pricing.bid, ask=pricing.ask, pip_multiplier=pip_multiplier)
    anchor = choose_extension_anchor(structure=structure, current_mid=pricing.mid, mode=mode)
    ref_level = anchor.reference_level
    ext_max = thresholds.EXTENSION_ATR_MAX if extension_atr_max is None else float(extension_atr_max)

    ext = None
    if atr_value is not None and ref_level is not None:
        ext = extension_atr(current_mid=pricing.mid, reference_level=ref_level, atr_value=atr_value)

    filters: list[str] = []
    warnings: list[str] = []

    if spread > max_spread_pips:
        filters.append("spread_wide")
    if atr_value is None:
        warnings.append("atr_unavailable")
    if ref_level is None and anchor.reference_level_source != "disabled":
        warnings.append("reference_level_unavailable")
    if ext is not None and ext > 4.0:
        filters.append("extreme_extension")
    if ext is not None and ext > ext_max:
        filters.append("too_extended")

    atr_pips = atr_value * pip_multiplier if atr_value is not None else None

    return VolatilityState(
        available=True,
        current_bid=pricing.bid,
        current_ask=pricing.ask,
        current_mid=pricing.mid,
        pip_multiplier=pip_multiplier,
        max_spread_pips=max_spread_pips,
        spread_pips=spread,
        atr_periods=periods,
        atr=atr_value,
        atr_pips=atr_pips,
        reference_level=ref_level,
        reference_level_source=anchor.reference_level_source,
        mode_used=anchor.mode_used,
        extension_atr=ext,
        extension_atr_max=ext_max,
        filters=filters,
        warnings=warnings,
    )
