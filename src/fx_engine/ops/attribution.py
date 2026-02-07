from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from fx_engine.config import pairs as pairs_config
from fx_engine.data.forexfactory_client import ForexFactoryClient

ET_TZ = ZoneInfo("America/New_York")

_IMPACT_WEIGHTS = {"high": 1.0, "medium": 0.6, "low": 0.2}


def attribute_move_to_events(
    pair: str,
    move_time_utc: datetime,
    *,
    window_minutes: int = 120,
    max_candidates: int = 5,
    include_low: bool = False,
    mode: str = "strict",
) -> dict:
    base, quote = _parse_pair(pair)
    if move_time_utc.tzinfo is None:
        move_time_utc = move_time_utc.replace(tzinfo=timezone.utc)

    window_delta = timedelta(minutes=window_minutes)
    window_start = move_time_utc - window_delta
    window_end = move_time_utc + window_delta

    snapshots = _load_snapshots(
        pair=None,
        currencies=None,
        window_start=window_start,
        window_end=window_end,
    )

    ff = ForexFactoryClient()
    events, meta = ff.fetch_events_multiweek_with_meta(
        weeks=("this", "next", "previous"),
        include_past=True,
        force_live=True,
    )

    merged: list[dict] = []
    used_snapshot_ids: set[int] = set()
    for event in events:
        impact = _impact_from_importance(event.importance)
        event_utc = event.datetime_et.astimezone(timezone.utc)
        if not (window_start <= event_utc <= window_end):
            continue

        payload = {
            "name": event.name,
            "currency": event.currency,
            "impact": impact,
            "time_local_iso": event.datetime_et.isoformat(),
            "event_time_utc": event_utc,
            "forecast": event.forecast,
            "previous": event.previous,
            "actual": event.actual,
        }

        snap_idx = _match_snapshot(payload, snapshots)
        if snap_idx is not None:
            used_snapshot_ids.add(snap_idx)
            snap = snapshots[snap_idx]
            payload["forecast"] = payload["forecast"] if payload["forecast"] is not None else snap.get("forecast")
            payload["previous"] = payload["previous"] if payload["previous"] is not None else snap.get("previous")
            payload["actual"] = payload["actual"] if payload["actual"] is not None else snap.get("actual")

        merged.append(payload)

    for idx, snap in enumerate(snapshots):
        if idx in used_snapshot_ids:
            continue
        impact = str(snap.get("impact") or "").lower()
        event_utc = snap.get("event_time_utc")
        if event_utc is None:
            continue
        merged.append(dict(snap))

    base_quote_events = [
        e
        for e in merged
        if e.get("currency") in {base, quote}
        and (_impact_allowed(e.get("impact"), include_low=include_low))
    ]

    if mode not in {"strict", "extended"}:
        mode = "strict"

    candidate_pool = list(base_quote_events)
    if mode == "extended":
        high_any = [e for e in merged if str(e.get("impact")).lower() == "high"]
        if high_any:
            candidate_pool.extend(_dedupe_events(high_any, candidate_pool))
        else:
            medium_any = [e for e in merged if str(e.get("impact")).lower() == "medium"]
            candidate_pool.extend(_dedupe_events(medium_any, candidate_pool))

    pair_cfg = pairs_config.get_pair_config(pair)
    candidates: list[dict] = []
    for event in candidate_pool:
        event_utc = event.get("event_time_utc")
        if event_utc is None:
            continue
        delta_minutes = abs((event_utc - move_time_utc).total_seconds()) / 60.0
        impact = str(event.get("impact") or "low").lower()
        weight = _IMPACT_WEIGHTS.get(impact, 0.0)
        bonus = _keyword_bonus(event.get("name"), event.get("currency"), pair_cfg)
        score = weight - (delta_minutes / float(window_minutes)) + bonus
        surprise, surprise_pct = _compute_surprise(event.get("actual"), event.get("forecast"))

        candidates.append(
            {
                "name": event.get("name"),
                "currency": event.get("currency"),
                "impact": impact,
                "time_local_iso": event.get("time_local_iso"),
                "delta_minutes": delta_minutes,
                "score": score,
                "forecast": event.get("forecast"),
                "previous": event.get("previous"),
                "actual": event.get("actual"),
                "surprise": surprise,
                "surprise_pct": surprise_pct,
            }
        )

    candidates.sort(key=lambda c: (c["score"], -c["delta_minutes"]), reverse=True)
    diagnostics = _build_diagnostics(merged=merged, meta=meta)
    return {
        "candidates": candidates[: max_candidates or 5],
        "diagnostics": diagnostics,
    }


def _parse_pair(pair: str) -> tuple[str, str]:
    parts = str(pair or "").split("_")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise ValueError(f"Invalid pair: {pair!r}")
    return parts[0].upper(), parts[1].upper()


def _impact_from_importance(importance: int) -> str:
    if int(importance or 0) >= 3:
        return "high"
    if int(importance or 0) >= 2:
        return "medium"
    return "low"


def _compute_surprise(actual: float | None, forecast: float | None) -> tuple[float | None, float | None]:
    if actual is None or forecast is None:
        return None, None
    diff = float(actual) - float(forecast)
    denom = abs(float(forecast))
    pct = None if denom == 0 else abs(diff) / denom
    return diff, pct


def _keyword_bonus(event_name: str | None, currency: str | None, pair_cfg: pairs_config.PairConfig) -> float:
    if not event_name or not currency:
        return 0.0
    extra = (pair_cfg.extra_event_keywords or {}).get(currency, [])
    if not extra:
        return 0.0
    hay = event_name.lower()
    for kw in extra:
        if kw and str(kw).lower() in hay:
            return 0.2
    return 0.0


def _impact_allowed(impact: str | None, *, include_low: bool) -> bool:
    label = str(impact or "").lower()
    if label in {"high", "medium"}:
        return True
    if include_low and label == "low":
        return True
    return False


def _dedupe_events(events: list[dict], existing: list[dict]) -> list[dict]:
    existing_keys = {
        (e.get("name"), e.get("currency"), e.get("time_local_iso"), e.get("impact"))
        for e in existing
    }
    out: list[dict] = []
    for e in events:
        key = (e.get("name"), e.get("currency"), e.get("time_local_iso"), e.get("impact"))
        if key in existing_keys:
            continue
        existing_keys.add(key)
        out.append(e)
    return out


def _build_diagnostics(*, merged: list[dict], meta: dict) -> dict:
    times = [e.get("event_time_utc") for e in merged if e.get("event_time_utc") is not None]
    min_time = min(times).isoformat() if times else None
    max_time = max(times).isoformat() if times else None
    return {
        "loaded_event_count": len(merged),
        "min_event_time_utc": min_time,
        "max_event_time_utc": max_time,
        "calendar_weeks_loaded": meta.get("calendar_weeks_loaded") if isinstance(meta, dict) else None,
        "calendar_sources": meta.get("calendar_sources") if isinstance(meta, dict) else None,
    }


def _load_snapshots(
    *,
    pair: str | None,
    currencies: set[str] | None,
    window_start: datetime,
    window_end: datetime,
) -> list[dict]:
    snapshots: list[dict] = []
    root = Path("data/event_snapshots")
    if not root.exists():
        return snapshots

    for path in root.glob("*.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8") or "{}")
        except Exception:
            continue
        if not isinstance(payload, dict):
            continue
        currency = payload.get("currency")
        if currencies is not None and currency not in currencies:
            continue
        if pair is not None and payload.get("pair") not in {pair, None}:
            continue
        event_time = _parse_event_time(payload.get("time_local_iso"))
        if event_time is None:
            continue
        event_utc = event_time.astimezone(timezone.utc)
        if not (window_start <= event_utc <= window_end):
            continue
        snapshots.append(
            {
                "name": payload.get("name"),
                "currency": currency,
                "impact": str(payload.get("impact") or "low").lower(),
                "time_local_iso": payload.get("time_local_iso"),
                "event_time_utc": event_utc,
                "forecast": payload.get("forecast"),
                "previous": payload.get("previous"),
                "actual": payload.get("actual"),
            }
        )
    return snapshots


def _parse_event_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except Exception:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ET_TZ)
    return parsed


def _match_snapshot(event: dict, snapshots: list[dict]) -> int | None:
    event_name = event.get("name")
    event_currency = event.get("currency")
    event_time = event.get("event_time_utc")
    if event_name is None or event_currency is None or event_time is None:
        return None

    best_idx: int | None = None
    best_delta: float | None = None
    for idx, snap in enumerate(snapshots):
        if snap.get("name") != event_name or snap.get("currency") != event_currency:
            continue
        snap_time = snap.get("event_time_utc")
        if snap_time is None:
            continue
        delta = abs((snap_time - event_time).total_seconds()) / 60.0
        if delta > 60:
            continue
        if best_delta is None or delta < best_delta:
            best_delta = delta
            best_idx = idx
    return best_idx
