from __future__ import annotations

import json
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any

import requests

from .. import config

FRED_BASE_URL = "https://api.stlouisfed.org/fred/series/observations"


def _cache_path(series_id: str) -> Path:
    cache_dir = Path(config.get_macro_cache_dir()) / "fred"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / f"{series_id}.json"


def _cache_fresh(path: Path, ttl_minutes: int) -> bool:
    if not path.exists():
        return False
    age_seconds = time.time() - path.stat().st_mtime
    return age_seconds < ttl_minutes * 60


def _load_json(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _save_json(path: Path, payload: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload), encoding="utf-8")
    except Exception:
        pass


def _parse_observations(payload: dict[str, Any]) -> list[tuple[date, float]]:
    series: list[tuple[date, float]] = []
    for item in payload.get("observations", []) or []:
        raw_date = str(item.get("date", ""))
        raw_value = str(item.get("value", "")).strip()
        if not raw_date or not raw_value or raw_value == ".":
            continue
        try:
            obs_date = datetime.strptime(raw_date, "%Y-%m-%d").date()
            value = float(raw_value)
        except Exception:
            continue
        series.append((obs_date, value))
    series.sort(key=lambda pair: pair[0])
    return series


def get_series(series_id: str, observation_start: str | None = None) -> list[tuple[date, float]]:
    api_key = config.get_fred_api_key()
    if not api_key:
        raise RuntimeError("FRED_API_KEY is required for FRED series fetches.")

    ttl_minutes = config.get_macro_refresh_minutes()
    cache_path = _cache_path(series_id)
    if _cache_fresh(cache_path, ttl_minutes):
        cached = _load_json(cache_path)
        if cached is not None:
            return _parse_observations(cached)

    params = {
        "series_id": series_id,
        "api_key": api_key,
        "file_type": "json",
    }
    if observation_start:
        params["observation_start"] = observation_start

    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            response = requests.get(FRED_BASE_URL, params=params, timeout=(5, 12))
            response.raise_for_status()
            payload = response.json()
            _save_json(cache_path, payload)
            return _parse_observations(payload)
        except Exception as exc:
            last_exc = exc
            if attempt < 2:
                time.sleep(2 ** attempt)
    raise RuntimeError(f"FRED fetch failed for {series_id}: {last_exc}")
