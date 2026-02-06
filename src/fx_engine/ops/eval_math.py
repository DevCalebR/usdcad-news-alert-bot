from __future__ import annotations

from typing import Iterable

from fx_engine.config import pairs as pairs_config


def _round_pips(value: float) -> float:
    # Avoid float noise; pips are discrete at the instrument quote precision.
    return round(float(value), 6)


def midpoint(bid: float, ask: float) -> float:
    return (float(bid) + float(ask)) / 2.0


def pip_multiplier_for_pair(pair: str) -> int:
    """
    Prefer configured pip multipliers, but degrade gracefully for new pairs.
    """

    try:
        cfg = pairs_config.get_pair_config(pair)
        return int(cfg.pip_multiplier)
    except Exception:
        parts = str(pair or "").upper().split("_")
        if len(parts) == 2 and ("JPY" in parts):
            return 100
        return 10000


def compute_mfe_mae(
    prices: Iterable[float],
    *,
    ref: float,
    pip_multiplier: int,
) -> tuple[float, float, float, float]:
    """
    Computes two-sided excursions vs ref (no trade-direction assumption):
    - max_up_pips: maximum positive move vs ref (>= 0)
    - max_down_pips: most negative move vs ref (<= 0)
    - mfe_pips: alias for max_up_pips
    - mae_pips: absolute value of max_down_pips
    """

    deltas: list[float] = []
    ref_f = float(ref)
    pm = int(pip_multiplier)
    for p in prices:
        deltas.append(_round_pips((float(p) - ref_f) * pm))

    if not deltas:
        return 0.0, 0.0, 0.0, 0.0

    max_up = max(deltas)
    max_down = min(deltas)

    max_up_pips = _round_pips(max(0.0, float(max_up)))
    max_down_pips = _round_pips(min(0.0, float(max_down)))

    mfe_pips = max_up_pips
    mae_pips = _round_pips(abs(max_down_pips))

    return mfe_pips, mae_pips, max_up_pips, max_down_pips


def compute_abs_move(*, ref: float, end: float, pip_multiplier: int) -> float:
    return _round_pips(abs(float(end) - float(ref)) * int(pip_multiplier))


def classify_outcome(abs_move_atr_60m: float | None) -> str:
    if abs_move_atr_60m is None:
        return "unavailable"
    v = float(abs_move_atr_60m)
    if v >= 0.8:
        return "big_move"
    if v >= 0.4:
        return "small_move"
    return "noisy"
