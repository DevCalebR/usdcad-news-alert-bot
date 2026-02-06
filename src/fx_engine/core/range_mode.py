from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from fx_engine.models.schemas import StructureState, VolatilityState


RangeEdge = Literal["near_high", "near_low"]


@dataclass(frozen=True)
class RangeEdgeProximity:
    range_edge: RangeEdge | None
    dist_edge_atr: float | None
    dist_high_atr: float | None = None
    dist_low_atr: float | None = None


def range_edge_proximity(
    *,
    structure: StructureState,
    volatility: VolatilityState,
    edge_atr_max: float,
) -> RangeEdgeProximity:
    swing_high = structure.swing_high
    swing_low = structure.swing_low
    atr_value = volatility.atr
    mid = volatility.current_mid
    if swing_high is None or swing_low is None or atr_value is None or mid is None:
        return RangeEdgeProximity(range_edge=None, dist_edge_atr=None, dist_high_atr=None, dist_low_atr=None)
    if atr_value <= 0:
        return RangeEdgeProximity(range_edge=None, dist_edge_atr=None, dist_high_atr=None, dist_low_atr=None)

    dist_high = abs(float(swing_high) - float(mid)) / float(atr_value)
    dist_low = abs(float(mid) - float(swing_low)) / float(atr_value)
    dist_edge = min(dist_high, dist_low)
    if dist_edge > float(edge_atr_max):
        return RangeEdgeProximity(
            range_edge=None,
            dist_edge_atr=None,
            dist_high_atr=dist_high,
            dist_low_atr=dist_low,
        )

    edge: RangeEdge = "near_high" if dist_high <= dist_low else "near_low"
    return RangeEdgeProximity(
        range_edge=edge,
        dist_edge_atr=dist_edge,
        dist_high_atr=dist_high,
        dist_low_atr=dist_low,
    )

