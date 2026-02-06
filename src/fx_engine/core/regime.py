from __future__ import annotations

import logging
from dataclasses import dataclass

import pandas as pd

from fx_engine.config import pairs as pairs_config
from fx_engine.config import thresholds
from fx_engine.data.fred_client import FredClient, series_asof_date_iso
from fx_engine.models.schemas import RegimeState, RegimeLabel, TrendState

LOGGER = logging.getLogger(__name__)


USD_DTWEXBGS = "DTWEXBGS"
USD_DGS2 = "DGS2"
OIL_WTI = "DCOILWTICO"


@dataclass(frozen=True)
class TrendScore:
    trend_state: TrendState
    score: float


def _trend_score_from_series(
    series_id: str,
    series: pd.Series,
    *,
    lookback_observations: int,
    flat_threshold: float,
) -> TrendScore:
    if series is None or series.empty or len(series) < max(3, lookback_observations):
        state = TrendState(
            series_id=series_id,
            lookback_observations=lookback_observations,
            asof_date_iso=series_asof_date_iso(series),
            slope_per_observation=None,
            rel_slope_per_observation=None,
            direction="unknown",
            trend_score=0.0,
        )
        return TrendScore(trend_state=state, score=0.0)

    window = series.dropna().iloc[-lookback_observations:]
    if window.empty or len(window) < 3:
        state = TrendState(
            series_id=series_id,
            lookback_observations=lookback_observations,
            asof_date_iso=series_asof_date_iso(series),
            slope_per_observation=None,
            rel_slope_per_observation=None,
            direction="unknown",
            trend_score=0.0,
        )
        return TrendScore(trend_state=state, score=0.0)

    y0 = float(window.iloc[0])
    y1 = float(window.iloc[-1])
    denom = max(1.0, float(len(window) - 1))
    slope = (y1 - y0) / denom
    rel = slope / abs(y0) if y0 != 0 else slope

    direction = "flat"
    score = 0.0
    if abs(rel) < flat_threshold:
        direction = "flat"
        score = 0.0
    elif rel > 0:
        direction = "up"
        score = 1.0
    else:
        direction = "down"
        score = -1.0

    state = TrendState(
        series_id=series_id,
        lookback_observations=lookback_observations,
        asof_date_iso=series_asof_date_iso(series),
        slope_per_observation=slope,
        rel_slope_per_observation=rel,
        direction=direction,
        trend_score=score,
    )
    return TrendScore(trend_state=state, score=score)


def _usd_pressure(
    fred: FredClient,
    *,
    lookback_observations: int,
    flat_threshold: float,
    include_oil_adjustment: bool,
) -> tuple[float, list[TrendState], list[str]]:
    drivers: list[TrendState] = []
    warnings: list[str] = []

    series_needed = [USD_DTWEXBGS, USD_DGS2]
    if include_oil_adjustment:
        series_needed.append(OIL_WTI)

    series_by_id: dict[str, pd.Series] = {}
    for sid in series_needed:
        try:
            series_by_id[sid] = fred.get_series(sid, frequency="daily").series
        except Exception as exc:
            warnings.append(f"fred_fetch_failed:{sid}")
            LOGGER.debug("FRED fetch failed for %s: %s", sid, exc)
            series_by_id[sid] = pd.Series(dtype="float64")

    dtw = _trend_score_from_series(
        USD_DTWEXBGS, series_by_id[USD_DTWEXBGS], lookback_observations=lookback_observations, flat_threshold=flat_threshold
    )
    dgs2 = _trend_score_from_series(
        USD_DGS2, series_by_id[USD_DGS2], lookback_observations=lookback_observations, flat_threshold=flat_threshold
    )
    drivers.extend([dtw.trend_state, dgs2.trend_state])

    score = thresholds.USD_DTWEXBGS_WEIGHT * dtw.score + thresholds.USD_DGS2_WEIGHT * dgs2.score

    if include_oil_adjustment:
        oil = _trend_score_from_series(
            OIL_WTI, series_by_id[OIL_WTI], lookback_observations=lookback_observations, flat_threshold=flat_threshold
        )
        drivers.append(oil.trend_state)
        score -= thresholds.USD_CAD_OIL_WEIGHT * oil.score

    return score, drivers, warnings


def _proxy_pressure(
    fred: FredClient,
    *,
    currency: str,
    lookback_observations: int,
    flat_threshold: float,
) -> tuple[float, list[TrendState], list[str]]:
    proxies = pairs_config.CURRENCY_FRED_PROXIES.get(currency, [])
    if not proxies:
        return 0.0, [], [f"missing_currency_proxies:{currency}"]

    drivers: list[TrendState] = []
    warnings: list[str] = []
    total = 0.0
    for proxy in proxies:
        try:
            series = fred.get_series(proxy.series_id, frequency=proxy.frequency).series
            scored = _trend_score_from_series(
                proxy.series_id,
                series,
                lookback_observations=lookback_observations,
                flat_threshold=flat_threshold,
            )
            drivers.append(scored.trend_state)
            total += float(proxy.weight) * scored.score
        except Exception as exc:
            warnings.append(f"fred_fetch_failed:{proxy.series_id}")
            LOGGER.debug("FRED fetch failed for %s: %s", proxy.series_id, exc)
            continue
    return total, drivers, warnings


def _regime_from_pressures(
    *,
    base_pressure: float,
    quote_pressure: float,
    score_threshold: float,
) -> tuple[RegimeLabel, float]:
    diff = base_pressure - quote_pressure
    if abs(diff) < score_threshold:
        return "Neutral_transition", 0.0
    regime: RegimeLabel = "base_dominant" if diff > 0 else "quote_dominant"
    confidence = min(1.0, abs(diff) / max(1e-9, score_threshold * 2.0))
    return regime, confidence


def compute_regime_state(
    *,
    pair: str,
    base_currency: str,
    quote_currency: str,
    fred: FredClient,
    lookback_observations: int | None = None,
    flat_threshold: float | None = None,
    score_threshold: float | None = None,
) -> RegimeState:
    lookback = thresholds.LOOKBACK_TREND_OBSERVATIONS if lookback_observations is None else int(lookback_observations)
    flat = thresholds.REL_SLOPE_FLAT_THRESHOLD if flat_threshold is None else float(flat_threshold)
    score_t = thresholds.REGIME_SCORE_THRESHOLD if score_threshold is None else float(score_threshold)

    warnings: list[str] = []
    drivers: list[TrendState] = []

    if not fred.enabled:
        return RegimeState(
            available=False,
            error="fred_api_key_missing",
            base_currency=base_currency,
            quote_currency=quote_currency,
            lookback_trend_observations=lookback,
            flat_threshold=flat,
            score_threshold=score_t,
            base_pressure=0.0,
            quote_pressure=0.0,
            regime="Neutral_transition",
            confidence=0.0,
            drivers=[],
            warnings=["fred_api_key_missing"],
        )

    include_oil_adjustment = set([base_currency, quote_currency]) == {"USD", "CAD"}

    def pressure_for(currency: str) -> tuple[float, list[TrendState], list[str]]:
        if currency == "USD":
            return _usd_pressure(
                fred,
                lookback_observations=lookback,
                flat_threshold=flat,
                include_oil_adjustment=include_oil_adjustment,
            )
        return _proxy_pressure(
            fred,
            currency=currency,
            lookback_observations=lookback,
            flat_threshold=flat,
        )

    base_pressure, base_drivers, base_warnings = pressure_for(base_currency)
    quote_pressure, quote_drivers, quote_warnings = pressure_for(quote_currency)
    drivers.extend(base_drivers)
    drivers.extend(quote_drivers)
    warnings.extend(base_warnings)
    warnings.extend(quote_warnings)

    regime, confidence = _regime_from_pressures(
        base_pressure=base_pressure,
        quote_pressure=quote_pressure,
        score_threshold=score_t,
    )

    expected_driver_min = 2  # DTWEXBGS + DGS2 for USD
    if include_oil_adjustment:
        expected_driver_min = 3
    if base_currency != "USD":
        expected_driver_min += max(1, len(pairs_config.CURRENCY_FRED_PROXIES.get(base_currency, [])))
    if quote_currency != "USD":
        expected_driver_min += max(1, len(pairs_config.CURRENCY_FRED_PROXIES.get(quote_currency, [])))
    completeness = min(1.0, len([d for d in drivers if d.direction != "unknown"]) / max(1, expected_driver_min))
    confidence = confidence * completeness

    return RegimeState(
        available=True,
        base_currency=base_currency,
        quote_currency=quote_currency,
        lookback_trend_observations=lookback,
        flat_threshold=flat,
        score_threshold=score_t,
        base_pressure=base_pressure,
        quote_pressure=quote_pressure,
        regime=regime,
        confidence=confidence,
        drivers=drivers,
        warnings=warnings,
    )

