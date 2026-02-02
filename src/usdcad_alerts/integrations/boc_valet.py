from __future__ import annotations

import json
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any

import requests

from .. import config

BASE_URL = "https://www.bankofcanada.ca/valet/"


def _cache_path(series_id: str) -> Path:
    cache_dir = Path(config.get_macro_cache_dir()) / "boc"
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
    observations = payload.get("observations", []) or []
    for item in observations:
        raw_date = str(item.get("d", ""))
        raw_value = str(item.get("v", "")).strip()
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


def get_series(series_id: str) -> list[tuple[date, float]]:
    ttl_minutes = config.get_macro_refresh_minutes()
    cache_path = _cache_path(series_id)
    if _cache_fresh(cache_path, ttl_minutes):
        cached = _load_json(cache_path)
        if cached is not None:
            return _parse_observations(cached)

    url = f"{BASE_URL}observations/{series_id}/json"
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            response = requests.get(url, timeout=(5, 12))
            response.raise_for_status()
            payload = response.json()
            _save_json(cache_path, payload)
            return _parse_observations(payload)
        except Exception as exc:
            last_exc = exc
            if attempt < 2:
                time.sleep(2 ** attempt)
    raise RuntimeError(f"BOC Valet fetch failed for {series_id}: {last_exc}")
