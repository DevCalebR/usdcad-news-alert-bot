from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SchemaVersion = Literal["1.0"]

RegimeLabel = Literal["base_dominant", "quote_dominant", "Neutral_transition"]
WeeklyBias = Literal["bullish", "bearish", "neutral"]
TrendDirection = Literal["up", "down", "flat", "unknown"]
EventImpact = Literal["high", "medium", "low"]
ExtensionModeUsed = Literal["RANGE", "TREND", "INFERRED_RANGE", "INFERRED_TREND"]
ReferenceLevelSource = Literal["range_mid", "swing_high", "swing_low", "disabled"]


class FxBaseModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TrendState(FxBaseModel):
    series_id: str
    lookback_observations: int
    asof_date_iso: str | None = None
    slope_per_observation: float | None = None
    rel_slope_per_observation: float | None = None
    direction: TrendDirection = "unknown"
    trend_score: float = 0.0


class RegimeState(FxBaseModel):
    available: bool
    error: str | None = None

    base_currency: str
    quote_currency: str

    lookback_trend_observations: int
    flat_threshold: float
    score_threshold: float

    base_pressure: float = 0.0
    quote_pressure: float = 0.0
    regime: RegimeLabel = "Neutral_transition"
    confidence: float = 0.0

    drivers: list[TrendState] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class SwingLevel(FxBaseModel):
    time_iso: str
    price: float


class StructureState(FxBaseModel):
    available: bool
    error: str | None = None

    weekly_bias: WeeklyBias = "neutral"
    swing_left: int = 3
    swing_right: int = 3

    recent_swing_highs: list[SwingLevel] = Field(default_factory=list)
    recent_swing_lows: list[SwingLevel] = Field(default_factory=list)

    swing_high: float | None = None
    swing_low: float | None = None
    range_mid: float | None = None
    invalidation_level: float | None = None

    warnings: list[str] = Field(default_factory=list)


class EconomicEvent(FxBaseModel):
    name: str
    currency: str
    impact: EventImpact
    time_local_iso: str
    forecast: float | None = None
    previous: float | None = None
    actual: float | None = None


class CalendarFetchEventPreview(FxBaseModel):
    name: str
    currency: str
    impact: EventImpact
    time_local_iso: str


class CalendarFetchMeta(FxBaseModel):
    fetch_url: str | None = None
    fetched_at_utc: str | None = None
    page_reported_timezone: str | None = None
    printed_at_text: str | None = None
    printed_at_utc: str | None = None
    raw_event_count_in_window: int = 0
    top_events_preview: list[CalendarFetchEventPreview] = Field(default_factory=list)
    calendar_html_hash: str | None = None


class CatalystState(FxBaseModel):
    available: bool
    error: str | None = None

    calendar_source: str = "unavailable"
    calendar_source_age_minutes: int | None = None
    calendar_fetch: CalendarFetchMeta | None = None

    lookahead_hours: int = 72
    relevance_threshold: float

    next_event: EconomicEvent | None = None
    relevance_score: float = 0.0
    time_to_event_minutes: int | None = None

    # INFO-tier selection (may differ from trade-bias next_event)
    info_event: EconomicEvent | None = None
    info_relevance_score: float | None = None
    info_time_to_event_minutes: int | None = None

    # Daily outlook (medium/high events only, next 7d)
    daily_outlook_event: EconomicEvent | None = None

    blackout_pre_minutes: int = 0
    blackout_post_minutes: int = 0
    within_blackout_window: bool = False

    warnings: list[str] = Field(default_factory=list)


class VolatilityState(FxBaseModel):
    available: bool
    error: str | None = None

    current_bid: float | None = None
    current_ask: float | None = None
    current_mid: float | None = None

    pip_multiplier: int
    max_spread_pips: float
    spread_pips: float | None = None

    atr_periods: int = 14
    atr: float | None = None
    atr_pips: float | None = None

    reference_level: float | None = None
    reference_level_source: ReferenceLevelSource | None = None
    mode_used: ExtensionModeUsed | None = None
    extension_atr: float | None = None
    extension_atr_max: float

    filters: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class DecisionState(FxBaseModel):
    should_alert: bool
    reasons: list[str] = Field(default_factory=list)
    gates: dict[str, bool] = Field(default_factory=dict)
    telegram_message: str | None = None
    should_info_alert: bool = False
    info_reasons: list[str] = Field(default_factory=list)
    info_message: str | None = None
    should_daily_outlook: bool = False
    daily_outlook_message: str | None = None


class EngineResult(FxBaseModel):
    schema_version: SchemaVersion = "1.0"
    timestamp: datetime
    pair: str
    base_currency: str
    quote_currency: str

    regime: RegimeState
    structure: StructureState
    catalyst: CatalystState
    volatility: VolatilityState
    decision: DecisionState
