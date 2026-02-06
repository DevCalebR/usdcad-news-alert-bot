from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from fx_engine.config import thresholds
from fx_engine.core.structure import Candle
from fx_engine.models.schemas import StructureState, VolatilityState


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


def reference_level_from_structure(structure: StructureState) -> float | None:
    if structure.weekly_bias == "bullish":
        return structure.swing_low
    if structure.weekly_bias == "bearish":
        return structure.swing_high
    return structure.range_mid


def compute_volatility_state(
    *,
    pip_multiplier: int,
    max_spread_pips: float,
    extension_atr_max: float | None,
    pricing: Pricing,
    daily_candles: list[Candle],
    structure: StructureState,
    atr_periods: int | None = None,
) -> VolatilityState:
    periods = thresholds.ATR_PERIODS if atr_periods is None else int(atr_periods)
    atr_value = atr(daily_candles, periods=periods)
    spread = spread_pips(bid=pricing.bid, ask=pricing.ask, pip_multiplier=pip_multiplier)
    ref_level = reference_level_from_structure(structure)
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
    if ref_level is None:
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
        extension_atr=ext,
        extension_atr_max=ext_max,
        filters=filters,
        warnings=warnings,
    )
