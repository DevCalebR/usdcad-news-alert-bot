from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timezone
import json
from pathlib import Path
from typing import Any

from .. import config
from ..health import HealthNotifier
from ..integrations import boc_valet, fred


@dataclass
class MacroSeries:
    fred: dict[str, str]
    boc: dict[str, str]


def _load_config() -> tuple[MacroSeries, bool]:
    base = Path(__file__).resolve().parents[3]
    path = base / "config" / "macro_series.json"
    if not path.exists():
        return MacroSeries(fred={}, boc={}), True
    try:
        raw = json.loads(path.read_text(encoding="utf-8") or "{}") or {}
        fred_block = raw.get("fred", {}) if isinstance(raw, dict) else {}
        boc_block = raw.get("boc", {}) if isinstance(raw, dict) else {}
        if not isinstance(fred_block, dict):
            fred_block = {}
        if not isinstance(boc_block, dict):
            boc_block = {}
        series = MacroSeries(
            fred={str(k): str(v) for k, v in fred_block.items() if v},
            boc={str(k): str(v) for k, v in boc_block.items() if v},
        )
        is_empty = not series.fred and not series.boc
        return series, is_empty
    except Exception:
        return MacroSeries(fred={}, boc={}), True


def _trend_direction(values: list[float], window: int = 5) -> tuple[int, float] | None:
    if len(values) < 2:
        return None
    count = min(window, len(values))
    start = values[-count]
    end = values[-1]
    delta = end - start
    if abs(delta) < 1e-9:
        return 0, 0.0
    direction = 1 if delta > 0 else -1
    return direction, abs(delta)


def _pct_change(values: list[float], window: int = 5) -> float | None:
    if len(values) < 2:
        return None
    count = min(window, len(values))
    start = values[-count]
    end = values[-1]
    if start == 0:
        return None
    return (end - start) / abs(start) * 100.0


def _series_meta(series: list[tuple[date, float]]) -> dict[str, Any] | None:
    if not series:
        return None
    last_date = series[-1][0]
    last_dt = datetime.combine(last_date, time.min, tzinfo=timezone.utc)
    staleness_minutes = int((datetime.now(timezone.utc) - last_dt).total_seconds() / 60)
    return {
        "last_date": last_date.isoformat(),
        "staleness_minutes": staleness_minutes,
        "points": len(series),
    }


def _warn_if_stale(series_id: str, meta: dict[str, Any] | None, refresh_minutes: int) -> str | None:
    if not meta:
        return None
    staleness = meta.get("staleness_minutes")
    if staleness is None:
        return None
    if staleness > 2 * refresh_minutes:
        return f"{series_id} stale ({staleness}m)"
    return None


def _series_age_minutes(series: list[tuple[date, float]]) -> int | None:
    if not series:
        return None
    last_date = series[-1][0]
    last_dt = datetime.combine(last_date, time.min, tzinfo=timezone.utc)
    return int((datetime.now(timezone.utc) - last_dt).total_seconds() / 60)


def _driver_payload(direction: int, strength: float, age_minutes: int | None) -> dict[str, Any]:
    return {
        "direction": direction,
        "strength": max(0.0, min(1.0, strength)),
        "age_minutes": age_minutes,
    }


def compute_macro_context(health_notifier: HealthNotifier | None = None) -> dict[str, Any]:
    enabled = config.get_macro_context_enabled()
    result = {
        "enabled": enabled,
        "drivers": {},
        "series_meta": {},
        "warnings": [],
    }
    if not enabled:
        return result

    refresh_minutes = config.get_macro_refresh_minutes()
    series_config, config_missing_or_empty = _load_config()
    warnings: list[str] = []
    if config_missing_or_empty:
        warnings.append("Macro series config missing or empty; macro drivers disabled")
    series_meta: dict[str, dict[str, Any]] = {}
    series_values: dict[str, list[tuple[date, float]]] = {}

    fred_failed = False
    boc_failed = False
    attempted_fred = bool(series_config.fred)
    attempted_boc = bool(series_config.boc)

    if series_config.fred and not config.get_fred_api_key():
        warnings.append("FRED_API_KEY missing; FRED series skipped")
        attempted_fred = True
        fred_failed = True
    else:
        for key, series_id in series_config.fred.items():
            try:
                data = fred.get_series(series_id)
                series_values[key] = data
                meta = _series_meta(data)
                if meta:
                    series_meta[series_id] = meta
                    stale_warning = _warn_if_stale(series_id, meta, refresh_minutes)
                    if stale_warning:
                        warnings.append(stale_warning)
            except Exception as exc:
                warnings.append(f"FRED {series_id} fetch failed: {exc}")
                fred_failed = True

    for key, series_id in series_config.boc.items():
        try:
            data = boc_valet.get_series(series_id)
            series_values[key] = data
            meta = _series_meta(data)
            if meta:
                series_meta[series_id] = meta
                stale_warning = _warn_if_stale(series_id, meta, refresh_minutes)
                if stale_warning:
                    warnings.append(stale_warning)
        except Exception as exc:
            warnings.append(f"BOC {series_id} fetch failed: {exc}")
            boc_failed = True

    if attempted_fred and attempted_boc and fred_failed and boc_failed:
        if health_notifier is not None and config.get_health_alerts_enabled():
            try:
                health_notifier.notify_once_per_cooldown(
                    key="macro_fetch_failed",
                    message="Macro context failed for both FRED and BOC series.",
                    level="WARN",
                )
            except Exception:
                pass

    drivers: dict[str, Any] = {}

    us_policy = series_values.get("us_policy_proxy")
    ca_policy = series_values.get("ca_policy_proxy")
    if us_policy and ca_policy:
        diff_values = [u[1] - c[1] for u, c in zip(us_policy, ca_policy)]
        trend = _trend_direction(diff_values, window=5)
        if trend:
            direction, magnitude = trend
            strength = min(1.0, magnitude / 0.25)
            age = max(_series_age_minutes(us_policy) or 0, _series_age_minutes(ca_policy) or 0)
            drivers["rate_diff_trend"] = _driver_payload(direction, strength, age)

    oil_series = series_values.get("oil")
    if oil_series:
        oil_values = [v for _, v in oil_series]
        oil_change = _pct_change(oil_values, window=5)
        if oil_change is not None:
            direction = -1 if oil_change > 0 else 1 if oil_change < 0 else 0
            strength = min(1.0, abs(oil_change) / 5.0)
            age = _series_age_minutes(oil_series)
            drivers["oil_trend"] = _driver_payload(direction, strength, age)

    us_inflation = series_values.get("us_inflation_proxy")
    ca_inflation = series_values.get("ca_inflation_proxy")
    if us_inflation and ca_inflation:
        diff_values = [u[1] - c[1] for u, c in zip(us_inflation, ca_inflation)]
        trend = _trend_direction(diff_values, window=5)
        if trend:
            direction, magnitude = trend
            strength = min(1.0, magnitude / 0.3)
            age = max(_series_age_minutes(us_inflation) or 0, _series_age_minutes(ca_inflation) or 0)
            drivers["inflation_diff_trend"] = _driver_payload(direction, strength, age)

    result["drivers"] = drivers
    result["series_meta"] = series_meta
    result["warnings"] = warnings
    return result
