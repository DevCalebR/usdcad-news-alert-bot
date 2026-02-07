from __future__ import annotations

# Regime layer
LOOKBACK_TREND_OBSERVATIONS = 20

# We compute a *relative* slope per observation and treat it as "flat" below this value.
REL_SLOPE_FLAT_THRESHOLD = 0.0005

# Base-vs-quote pressure score threshold for a non-neutral regime.
REGIME_SCORE_THRESHOLD = 0.35

# USD pressure weights (deterministic, explainable).
USD_DTWEXBGS_WEIGHT = 0.6
USD_DGS2_WEIGHT = 0.4

# If the pair is USD<->CAD, oil is treated as a CAD tailwind (oil up reduces USD dominance vs CAD).
USD_CAD_OIL_WEIGHT = 0.4

# Structure layer
SWING_LEFT = 3
SWING_RIGHT = 3

# Catalyst layer
RELEVANCE_THRESHOLD = 0.60
CATALYST_LOOKAHEAD_HOURS = 72
DAILY_OUTLOOK_LOOKAHEAD_DAYS = 7

IMPACT_BASE_SCORES = {
    "high": 1.0,
    "medium": 0.6,
    "low": 0.2,
}

KEYWORD_BOOST = 0.15
REGIME_ALIGNMENT_BOOST = 0.10
NEUTRAL_REGIME_RELEVANCE_CAP = 0.70

BLACKOUT_WINDOWS_MINUTES = {
    "high": (30, 15),
    "medium": (15, 10),
    "low": (0, 0),
}

# Volatility layer
ATR_PERIODS = 14
EXTENSION_ATR_MAX = 2.8
MAX_SPREAD_PIPS = 2.5

# Range-mode (event-risk) alerts when weekly structure is neutral.
RANGE_MODE_ENABLED = True
RANGE_EDGE_ATR_MAX = 1.2  # trigger if within this many ATRs of a range edge
RANGE_MODE_REQUIRES_EVENT = True
RANGE_MODE_REQUIRES_REGIME_NON_NEUTRAL = False

# Runner / scheduler
ENGINE_INTERVAL_MINUTES = 5

# Alert dedupe/cooldown (integration-layer; EngineResult schema remains unchanged)
ALERT_DEDUPE_WINDOW_SECONDS = 21600  # 6h
DAILY_OUTLOOK_DEDUPE_WINDOW_SECONDS = 86400  # 24h
POST_EVENT_DEDUPE_WINDOW_SECONDS = 604800  # 7d

# Post-event confirmation alerts
POST_EVENT_ENABLED = True
POST_EVENT_MOVE_ATR_MIN = 0.30
POST_EVENT_MOVE_ATR_FAST_MIN = 0.20
POST_EVENT_REACTION_ONLY_ATR_MIN = 0.40
POST_EVENT_RECHECK_MINUTES = [2, 20, 60]
POST_EVENT_HIGH_RECHECK_MINUTES = 180
POST_EVENT_SURPRISE_PCT_MIN = 0.25
POST_EVENT_SURPRISE_ABS_MIN = 0.10

# Operational health
HEALTH_SUPPRESSION_WINDOW_RUNS = 288  # 24h at 5m intervals
HEALTH_SUMMARY_HOUR_LOCAL = 9
HEALTH_SUMMARY_MINUTE_LOCAL = 0
HEALTH_FAIL_CONSECUTIVE_THRESHOLD = 3
HEALTH_WARN_COOLDOWN_SECONDS = 21600  # 6h

# Expectancy filter (optional; calibrate first via eval subsystem)
EXPECTANCY_FILTER_ENABLED = False
EXPECTANCY_MIN_ABS_MOVE_ATR_60M = 0.4
