from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import pandas as pd
import requests


Frequency = Literal["daily", "monthly"]

FRED_BASE_URL = "https://api.stlouisfed.org/fred/series/observations"


@dataclass(frozen=True)
class FredSeriesResult:
    series_id: str
    frequency: Frequency
    series: pd.Series
    source: Literal["cache", "live"]


class FredClient:
    def __init__(self, *, api_key: str | None = None, cache_dir: Path | None = None) -> None:
        self._api_key = api_key or os.getenv("FRED_API_KEY")
        self._cache_dir = cache_dir or Path("data/fred_cache")
        self._cache_dir.mkdir(parents=True, exist_ok=True)

    @property
    def enabled(self) -> bool:
        return bool(self._api_key)

    def get_series(
        self,
        series_id: str,
        *,
        frequency: Frequency = "daily",
        observation_start: str | None = None,
    ) -> FredSeriesResult:
        if not self.enabled:
            raise RuntimeError("FRED_API_KEY is required for regime series fetches.")

        cache_path = self._cache_dir / f"{series_id}.json"
        ttl_seconds = _ttl_seconds(frequency)
        if _cache_fresh(cache_path, ttl_seconds):
            cached = _load_json(cache_path)
            if cached is not None:
                s = _parse_observations_to_series(cached)
                return FredSeriesResult(series_id=series_id, frequency=frequency, series=s, source="cache")

        params: dict[str, Any] = {
            "series_id": series_id,
            "api_key": self._api_key,
            "file_type": "json",
        }
        if observation_start:
            params["observation_start"] = observation_start

        last_exc: Exception | None = None
        backoffs = [0.5, 1.0, 2.0]
        for attempt in range(len(backoffs) + 1):
            try:
                resp = requests.get(FRED_BASE_URL, params=params, timeout=(5, 20))
                resp.raise_for_status()
                payload = resp.json()
                _save_json(cache_path, payload)
                s = _parse_observations_to_series(payload)
                return FredSeriesResult(series_id=series_id, frequency=frequency, series=s, source="live")
            except Exception as exc:
                last_exc = exc
                if attempt < len(backoffs):
                    time.sleep(backoffs[attempt])
                    continue
                break
        raise RuntimeError(f"FRED fetch failed for {series_id}: {last_exc}")


def _ttl_seconds(frequency: Frequency) -> int:
    if frequency == "monthly":
        return 7 * 24 * 60 * 60
    return 24 * 60 * 60


def _cache_fresh(path: Path, ttl_seconds: int) -> bool:
    if not path.exists():
        return False
    age = time.time() - path.stat().st_mtime
    return age < ttl_seconds


def _load_json(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8") or "{}")
    except Exception:
        return None


def _save_json(path: Path, payload: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload), encoding="utf-8")
    except Exception:
        pass


def _parse_observations_to_series(payload: dict[str, Any]) -> pd.Series:
    dates: list[pd.Timestamp] = []
    values: list[float] = []
    for obs in payload.get("observations", []) or []:
        raw_date = str(obs.get("date", "")).strip()
        raw_value = str(obs.get("value", "")).strip()
        if not raw_date or not raw_value or raw_value == ".":
            continue
        try:
            dt = pd.to_datetime(raw_date, format="%Y-%m-%d", utc=False)
            value = float(raw_value)
        except Exception:
            continue
        dates.append(pd.Timestamp(dt))
        values.append(value)

    if not dates:
        return pd.Series(dtype="float64")

    s = pd.Series(values, index=pd.DatetimeIndex(dates, name="date")).sort_index()
    # Some FRED series can contain duplicate dates after revisions; keep the last.
    s = s[~s.index.duplicated(keep="last")]
    return s


def series_asof_date_iso(series: pd.Series) -> str | None:
    if series is None or series.empty:
        return None
    ts = series.index.max()
    if ts is None:
        return None
    if isinstance(ts, pd.Timestamp):
        return ts.date().isoformat()
    try:
        return pd.Timestamp(ts).date().isoformat()
    except Exception:
        return None


def align_series(series_by_id: dict[str, pd.Series]) -> pd.DataFrame:
    frames = []
    for series_id, s in series_by_id.items():
        if s is None:
            continue
        frames.append(s.rename(series_id))
    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames, axis=1).sort_index()
    return df

