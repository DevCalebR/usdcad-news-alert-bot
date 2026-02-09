from __future__ import annotations

import pytest

from fx_engine.core import volatility
from fx_engine.models.schemas import StructureState


def _structure(*, weekly_bias: str, swing_high: float, swing_low: float, range_mid: float | None = None) -> StructureState:
    return StructureState(
        available=True,
        weekly_bias=weekly_bias,  # type: ignore[arg-type]
        swing_left=3,
        swing_right=3,
        recent_swing_highs=[],
        recent_swing_lows=[],
        swing_high=swing_high,
        swing_low=swing_low,
        range_mid=range_mid if range_mid is not None else (swing_high + swing_low) / 2.0,
        invalidation_level=None,
        warnings=[],
    )


def test_extension_anchor_bullish_uses_swing_high():
    structure = _structure(weekly_bias="bullish", swing_high=110.0, swing_low=90.0)
    anchor = volatility.choose_extension_anchor(structure=structure, current_mid=112.0)

    assert anchor.reference_level == 110.0
    assert anchor.reference_level_source == "swing_high"
    assert anchor.mode_used == "INFERRED_TREND"

    ext_from_high = volatility.extension_atr(current_mid=112.0, reference_level=anchor.reference_level, atr_value=5.0)
    ext_from_low = volatility.extension_atr(current_mid=112.0, reference_level=90.0, atr_value=5.0)
    assert ext_from_high < ext_from_low


def test_extension_anchor_bearish_uses_swing_low():
    structure = _structure(weekly_bias="bearish", swing_high=1.40, swing_low=1.30)
    anchor = volatility.choose_extension_anchor(structure=structure, current_mid=1.28)

    assert anchor.reference_level == 1.30
    assert anchor.reference_level_source == "swing_low"
    assert anchor.mode_used == "INFERRED_TREND"


def test_extension_anchor_range_mode_uses_range_mid_symmetry():
    structure = _structure(weekly_bias="neutral", swing_high=1.20, swing_low=1.00, range_mid=1.10)
    anchor = volatility.choose_extension_anchor(structure=structure, current_mid=1.08, mode="RANGE")

    assert anchor.reference_level == 1.10
    assert anchor.reference_level_source == "range_mid"
    assert anchor.mode_used == "RANGE"

    ext_down = volatility.extension_atr(current_mid=1.08, reference_level=anchor.reference_level, atr_value=0.05)
    ext_up = volatility.extension_atr(current_mid=1.12, reference_level=anchor.reference_level, atr_value=0.05)
    assert ext_down == pytest.approx(ext_up)
