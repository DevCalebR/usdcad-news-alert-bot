from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

EvalSchemaVersion = Literal["1.0"]
AlertMode = Literal["trend", "range"]
EventImpact = Literal["high", "medium", "low"]
OutcomeLabel = Literal["big_move", "small_move", "noisy", "unavailable"]


class EvalBaseModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AlertEvalRecord(EvalBaseModel):
    """
    Post-event evaluation record for an EngineResult alert signal.

    NOTE: This schema is intentionally separate from EngineResult and must not
    require any EngineResult schema changes.
    """

    schema_version: EvalSchemaVersion = "1.0"

    eval_timestamp_utc: str
    engine_timestamp_utc: str

    pair: str
    mode: AlertMode

    event_name: str
    event_currency: str
    event_impact: EventImpact
    event_time_local_iso: str

    tte_minutes_at_signal: int | None = None

    pre_windows_minutes: list[int] = Field(default_factory=lambda: [60, 15, 1])
    post_windows_minutes: list[int] = Field(default_factory=lambda: [5, 15, 60, 240])

    # Keys like "T-60m","T0","T+60m"... values are mid prices.
    price_points: dict[str, float] = Field(default_factory=dict)

    atr_pips_at_signal: float | None = None
    spread_pips_at_signal: float | None = None
    extension_atr_at_signal: float | None = None

    mfe_pips_60m: float | None = None
    mae_pips_60m: float | None = None
    move_pips_60m: float | None = None
    abs_move_pips_60m: float | None = None

    mfe_atr_60m: float | None = None
    mae_atr_60m: float | None = None
    abs_move_atr_60m: float | None = None

    hit_thresholds: dict[str, bool] = Field(default_factory=dict)
    outcome_label_60m: OutcomeLabel = "unavailable"

    availability: bool
    availability_reason: str | None = None

