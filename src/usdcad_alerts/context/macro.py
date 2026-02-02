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


def _trend_label(values: list[float]) -> str | None:
    if len(values) < 5:
        return None
    recent = values[-5:]
    delta = recent[-1] - recent[0]
    if abs(delta) < 1e-9:
        return "flat"
    return "up" if delta > 0 else "down"


def _pct_change(values: list[float]) -> float | None:
    if len(values) < 5:
        return None
    start = values[-5]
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
        rate_diff_latest = us_policy[-1][1] - ca_policy[-1][1]
        drivers["rate_diff_latest"] = rate_diff_latest
        trend = _trend_label([v for _, v in us_policy])
        trend_ca = _trend_label([v for _, v in ca_policy])
        if trend and trend_ca:
            combined = us_policy[-5:]
            combined_ca = ca_policy[-5:]
            values = [u[1] - c[1] for u, c in zip(combined, combined_ca)]
            drivers["rate_diff_trend_5"] = _trend_label(values)
        elif trend:
            drivers["rate_diff_trend_5"] = trend

    oil_series = series_values.get("oil")
    if oil_series:
        oil_values = [v for _, v in oil_series]
        oil_change = _pct_change(oil_values)
        if oil_change is not None:
            drivers["oil_5d_pct"] = oil_change

    us_inflation = series_values.get("us_inflation_proxy")
    ca_inflation = series_values.get("ca_inflation_proxy")
    if us_inflation and ca_inflation:
        inflation_diff_latest = us_inflation[-1][1] - ca_inflation[-1][1]
        drivers["inflation_diff_latest"] = inflation_diff_latest
        values = [u[1] - c[1] for u, c in zip(us_inflation[-5:], ca_inflation[-5:])]
        trend = _trend_label(values)
        if trend:
            drivers["inflation_diff_trend_5"] = trend

    result["drivers"] = drivers
    result["series_meta"] = series_meta
    result["warnings"] = warnings
    return result
