from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Frequency = Literal["daily", "monthly"]


@dataclass(frozen=True)
class FredProxy:
    series_id: str
    weight: float = 1.0
    frequency: Frequency = "daily"


@dataclass(frozen=True)
class PairConfig:
    instrument: str
    pip_multiplier: int
    max_spread_pips: float | None = None
    alert_dedupe_window_seconds: int | None = None
    extra_event_keywords: dict[str, list[str]] | None = None


# Initial supported pairs. Add more pairs here (no engine code changes required).
PAIRS: dict[str, PairConfig] = {
    "USD_JPY": PairConfig(
        instrument="USD_JPY",
        pip_multiplier=100,
        max_spread_pips=5.0,
        extra_event_keywords={
            "USD": ["CPI", "Core CPI", "PCE", "NFP", "Non-Farm", "Employment", "GDP", "Retail Sales", "FOMC", "Rate Decision"],
            "JPY": ["CPI", "BoJ", "Rate Decision", "GDP", "Tankan", "Employment", "Unemployment", "Retail Sales"],
        },
    ),
    "USD_CAD": PairConfig(
        instrument="USD_CAD",
        pip_multiplier=10000,
        max_spread_pips=6.0,
        extra_event_keywords={
            "USD": ["CPI", "Core CPI", "PCE", "NFP", "Non-Farm", "Employment", "GDP", "Retail Sales", "FOMC", "Rate Decision"],
            "CAD": ["CPI", "BoC", "Rate Decision", "Employment", "GDP", "Retail Sales", "Trade Balance", "Unemployment", "Ivey PMI"],
        },
    ),
    "EUR_USD": PairConfig(
        instrument="EUR_USD",
        pip_multiplier=10000,
        max_spread_pips=4.0,
        extra_event_keywords={
            "EUR": ["CPI", "HICP", "ECB", "Rate Decision", "Press Conf", "PMI", "GDP", "Unemployment", "Retail Sales"],
            "USD": ["CPI", "Core CPI", "PCE", "NFP", "Non-Farm", "Employment", "GDP", "Retail Sales", "FOMC", "Rate Decision"],
        },
    ),
    "GBP_USD": PairConfig(
        instrument="GBP_USD",
        pip_multiplier=10000,
        max_spread_pips=6.0,
        extra_event_keywords={
            "GBP": ["CPI", "BoE", "Rate Decision", "Press Conf", "GDP", "Employment", "Retail Sales", "PMI", "Unemployment"],
            "USD": ["CPI", "Core CPI", "PCE", "NFP", "Non-Farm", "Employment", "GDP", "Retail Sales", "FOMC", "Rate Decision"],
        },
    ),
}


# Currency-aware keyword lists used by catalyst relevance scoring.
# Keep these broad and stable; pair-specific overrides can be added via PairConfig.extra_event_keywords.
CURRENCY_EVENT_KEYWORDS: dict[str, list[str]] = {
    "USD": [
        "CPI",
        "Core CPI",
        "PCE",
        "NFP",
        "Non-Farm",
        "Unemployment",
        "Fed Rate Decision",
        "FOMC",
        "Press Conf",
        "ISM Services",
        "Retail Sales",
    ],
    "CAD": ["CPI", "BoC Rate Decision", "Employment", "GDP"],
    "JPY": ["BoJ Rate Decision", "CPI", "Tankan", "GDP"],
    "EUR": ["ECB Rate Decision", "CPI", "PMI", "GDP"],
    "GBP": ["BoE Rate Decision", "CPI", "Employment", "GDP"],
}


# Best-available (but optional) proxy series for non-USD currencies.
# If a series is missing/unavailable, the regime layer degrades gracefully (lower confidence).
#
# Notes:
# - These are intentionally conservative and easy to change in one place.
# - Many of these are OECD-derived short-term rate series on FRED (identifiers can vary by vintage).
CURRENCY_FRED_PROXIES: dict[str, list[FredProxy]] = {
    # CAD/JPY/EUR/GBP: OECD short-term interest rates (proxy for policy stance / short-rate regime).
    "CAD": [FredProxy(series_id="IRSTCI01CAM156N", weight=1.0, frequency="daily")],
    "JPY": [FredProxy(series_id="IRSTCI01JPM156N", weight=1.0, frequency="daily")],
    "EUR": [FredProxy(series_id="IRSTCI01EZM156N", weight=1.0, frequency="daily")],
    "GBP": [FredProxy(series_id="IRSTCI01GBM156N", weight=1.0, frequency="daily")],
}


def list_instruments() -> list[str]:
    return list(PAIRS.keys())


def get_pair_config(instrument: str) -> PairConfig:
    return PAIRS[instrument]
