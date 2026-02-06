from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from fx_engine.config import thresholds
from fx_engine.models.schemas import EngineResult
from fx_engine.ops.state import atomic_write_json, ensure_engine_state_dir, read_json

LOGGER = logging.getLogger(__name__)

DEFAULT_HEALTH_PATH = Path("data/engine_state/health.json")


def _iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def default_health_state(*, now_utc: datetime, window_runs: int | None = None) -> dict[str, Any]:
    window = thresholds.HEALTH_SUPPRESSION_WINDOW_RUNS if window_runs is None else int(window_runs)
    return {
        "schema_version": "1.0",
        "updated_at": _iso_z(now_utc),
        "last_engine_run_timestamp": None,
        "run_timestamps_utc": [],
        "engine_run_count_24h": 0,
        "sources": {
            "oanda": _default_source_state(),
            "forexfactory": _default_source_state(),
            "fred": _default_source_state(),
        },
        "pairs": {},
        "suppression": {
            "window_runs": window,
            "run_entries": [],
            "top_reasons": [],
            "top_pairs": [],
            "dedupe_suppressed_count": 0,
        },
        "daily_summary": {
            "last_sent_date_local": None,
            "last_sent_timestamp": None,
        },
    }


def _default_source_state() -> dict[str, Any]:
    return {
        "ok": None,
        "ok_count": 0,
        "fail_count": 0,
        "consecutive_fail": 0,
        "last_ok_timestamp": None,
        "last_fail_timestamp": None,
        "last_warn_timestamp": None,
    }


def load_health_state(
    *,
    path: Path = DEFAULT_HEALTH_PATH,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    payload = read_json(path)
    if not isinstance(payload, dict):
        payload = None
    if payload is None:
        if now_utc is None:
            now_utc = datetime.now(timezone.utc)
        return default_health_state(now_utc=now_utc)

    # Backfill required keys without changing existing structure.
    if now_utc is None:
        now_utc = datetime.now(timezone.utc)
    baseline = default_health_state(now_utc=now_utc)
    for key, value in baseline.items():
        payload.setdefault(key, value)
    payload.setdefault("sources", baseline["sources"])
    for src in ("oanda", "forexfactory", "fred"):
        payload["sources"].setdefault(src, _default_source_state())
    payload.setdefault("pairs", {})
    payload.setdefault("suppression", baseline["suppression"])
    payload["suppression"].setdefault("window_runs", baseline["suppression"]["window_runs"])
    payload["suppression"].setdefault("run_entries", [])
    payload["suppression"].setdefault("top_reasons", [])
    payload["suppression"].setdefault("top_pairs", [])
    payload["suppression"].setdefault("dedupe_suppressed_count", 0)
    payload.setdefault("daily_summary", baseline["daily_summary"])
    payload["daily_summary"].setdefault("last_sent_date_local", None)
    payload["daily_summary"].setdefault("last_sent_timestamp", None)
    return payload


def save_health_state(state: dict[str, Any], *, path: Path = DEFAULT_HEALTH_PATH) -> None:
    ensure_engine_state_dir()
    atomic_write_json(path, state)


def _has_fred_failure(result: EngineResult) -> bool:
    if not result.regime.available:
        return True
    if result.regime.error:
        return True
    for w in result.regime.warnings or []:
        if str(w).startswith("fred_fetch_failed"):
            return True
        if str(w) == "fred_api_key_missing":
            return True
    return False


def _has_forexfactory_failure(result: EngineResult) -> bool:
    if not result.catalyst.available:
        return True
    if result.catalyst.error == "calendar_unavailable":
        return True
    for w in result.catalyst.warnings or []:
        if str(w) == "calendar_unavailable":
            return True
    return False


def _has_oanda_failure(result: EngineResult) -> bool:
    if not result.volatility.available:
        return True
    if result.volatility.error and "OANDA" in str(result.volatility.error):
        return True
    if not result.structure.available and result.structure.error and "OANDA" in str(result.structure.error):
        return True
    return False


def infer_source_ok(results: list[EngineResult]) -> dict[str, bool]:
    # Source-level status for a run. We treat a source as failed if any pair indicates that source failed.
    status = {"oanda": True, "forexfactory": True, "fred": True}
    for r in results:
        if _has_oanda_failure(r):
            status["oanda"] = False
        if _has_forexfactory_failure(r):
            status["forexfactory"] = False
        if _has_fred_failure(r):
            status["fred"] = False
    return status


def update_health_for_run(
    *,
    state: dict[str, Any],
    results: list[EngineResult],
    now_utc: datetime,
    dedupe_suppressed_pairs: set[str] | None = None,
    suppression_window_runs: int | None = None,
) -> dict[str, Any]:
    deduped = set(dedupe_suppressed_pairs or set())
    state["updated_at"] = _iso_z(now_utc)
    state["last_engine_run_timestamp"] = _iso_z(now_utc)

    # Rolling run timestamps (24h).
    run_ts = list(state.get("run_timestamps_utc") or [])
    run_ts.append(_iso_z(now_utc))
    cutoff = now_utc - timedelta(hours=24)
    kept: list[str] = []
    for raw in run_ts:
        dt = _parse_iso(raw)
        if dt is None:
            continue
        if dt >= cutoff:
            kept.append(_iso_z(dt))
    state["run_timestamps_utc"] = kept[-10000:]  # sanity cap
    state["engine_run_count_24h"] = len(state["run_timestamps_utc"])

    # Per-source counts.
    src_ok = infer_source_ok(results)
    for src, ok in src_ok.items():
        src_state = (state.get("sources") or {}).get(src) or _default_source_state()
        src_state["ok"] = bool(ok)
        if ok:
            src_state["ok_count"] = int(src_state.get("ok_count") or 0) + 1
            src_state["consecutive_fail"] = 0
            src_state["last_ok_timestamp"] = _iso_z(now_utc)
            # Recovery resets warning gate for a fresh degraded episode.
            src_state["last_warn_timestamp"] = None
        else:
            src_state["fail_count"] = int(src_state.get("fail_count") or 0) + 1
            src_state["consecutive_fail"] = int(src_state.get("consecutive_fail") or 0) + 1
            src_state["last_fail_timestamp"] = _iso_z(now_utc)
        state["sources"][src] = src_state

    # Per-pair success timestamps.
    pairs = dict(state.get("pairs") or {})
    for r in results:
        entry = dict(pairs.get(r.pair) or {})
        ok = bool(r.regime.available and r.structure.available and r.catalyst.available and r.volatility.available)
        if ok:
            entry["last_success_timestamp"] = _iso_z(now_utc)
        pairs[r.pair] = entry
    state["pairs"] = pairs

    # Suppression history (last N runs).
    window = (
        int(suppression_window_runs)
        if suppression_window_runs is not None
        else int(state.get("suppression", {}).get("window_runs") or thresholds.HEALTH_SUPPRESSION_WINDOW_RUNS)
    )
    suppression = dict(state.get("suppression") or {})
    run_entries = list(suppression.get("run_entries") or [])
    suppressed_by_pair: dict[str, list[str]] = {}
    for r in results:
        if r.decision.should_alert:
            continue
        suppressed_by_pair[r.pair] = list(r.decision.reasons or [])
    run_entries.append(
        {
            "timestamp": _iso_z(now_utc),
            "suppressed": suppressed_by_pair,
            "dedupe_suppressed": sorted(deduped),
        }
    )
    run_entries = run_entries[-window:]
    suppression["window_runs"] = window
    suppression["run_entries"] = run_entries

    # Aggregations over run_entries.
    reason_counts: dict[str, int] = {}
    pair_counts: dict[str, int] = {}
    dedupe_count = 0
    for entry in run_entries:
        suppressed = entry.get("suppressed") or {}
        if isinstance(suppressed, dict):
            for pair, reasons in suppressed.items():
                pair_counts[str(pair)] = pair_counts.get(str(pair), 0) + 1
                if isinstance(reasons, list):
                    for reason in reasons:
                        reason_counts[str(reason)] = reason_counts.get(str(reason), 0) + 1
        ds = entry.get("dedupe_suppressed") or []
        if isinstance(ds, list):
            dedupe_count += len(ds)

    suppression["dedupe_suppressed_count"] = dedupe_count
    suppression["top_reasons"] = [
        {"reason": k, "count": v}
        for k, v in sorted(reason_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
    ]
    suppression["top_pairs"] = [
        {"pair": k, "count": v}
        for k, v in sorted(pair_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
    ]
    state["suppression"] = suppression

    return state


def _parse_iso(value: str) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


@dataclass(frozen=True)
class WarningDecision:
    should_send: bool
    message: str | None = None


def degraded_warning_due(
    *,
    state: dict[str, Any],
    source: str,
    now_utc: datetime,
    fail_consecutive_threshold: int,
    cooldown_seconds: int,
) -> WarningDecision:
    src_state = (state.get("sources") or {}).get(source) or {}
    consecutive = int(src_state.get("consecutive_fail") or 0)
    if consecutive < fail_consecutive_threshold:
        return WarningDecision(should_send=False)

    last_warn = _parse_iso(src_state.get("last_warn_timestamp"))
    if last_warn is not None:
        age = (now_utc - last_warn).total_seconds()
        if age < cooldown_seconds:
            return WarningDecision(should_send=False)

    last_ok = src_state.get("last_ok_timestamp")
    msg = (
        "FX Engine Health Warning\n"
        f"Source degraded: {source}\n"
        f"Consecutive failures: {consecutive}\n"
        f"Last success: {last_ok or 'unknown'}\n"
        f"Now: {_iso_z(now_utc)}"
    )
    return WarningDecision(should_send=True, message=msg)


def mark_warning_sent(
    *,
    state: dict[str, Any],
    source: str,
    now_utc: datetime,
) -> None:
    src_state = (state.get("sources") or {}).get(source) or _default_source_state()
    src_state["last_warn_timestamp"] = _iso_z(now_utc)
    state["sources"][source] = src_state


def should_send_daily_summary(
    *,
    state: dict[str, Any],
    now_local: datetime,
    summary_hour: int,
    summary_minute: int,
) -> bool:
    last_date = (state.get("daily_summary") or {}).get("last_sent_date_local")
    today = now_local.date().isoformat()
    if last_date == today:
        return False

    scheduled_minutes = int(summary_hour) * 60 + int(summary_minute)
    now_minutes = int(now_local.hour) * 60 + int(now_local.minute)
    return now_minutes >= scheduled_minutes


def build_daily_summary_message(*, state: dict[str, Any], now_local: datetime) -> str:
    last_run = state.get("last_engine_run_timestamp") or "unknown"
    runs_24h = int(state.get("engine_run_count_24h") or 0)

    lines: list[str] = []
    lines.append("FX Engine Daily Health Summary")
    lines.append(f"Now (local): {now_local.strftime('%Y-%m-%d %H:%M %Z')}")
    lines.append(f"Last engine run (UTC): {last_run}")
    lines.append(f"Runs last 24h: {runs_24h}")
    lines.append("")

    sources = state.get("sources") or {}
    for src in ("oanda", "forexfactory", "fred"):
        s = sources.get(src) or {}
        cons = int(s.get("consecutive_fail") or 0)
        fail = int(s.get("fail_count") or 0)
        ok = int(s.get("ok_count") or 0)
        status = "OK" if cons == 0 else "DEGRADED"
        lines.append(f"Source {src}: {status} | ok={ok} fail={fail} consecutive_fail={cons}")
    lines.append("")

    suppression = state.get("suppression") or {}
    top_pairs = suppression.get("top_pairs") or []
    top_reasons = suppression.get("top_reasons") or []
    lines.append("Most suppressed pairs (last window):")
    if not top_pairs:
        lines.append("- none")
    else:
        for item in top_pairs[:5]:
            lines.append(f"- {item.get('pair')}: {item.get('count')}")
    lines.append("")
    lines.append("Top suppression reasons (last window):")
    if not top_reasons:
        lines.append("- none")
    else:
        for item in top_reasons[:8]:
            lines.append(f"- {item.get('reason')}: {item.get('count')}")

    deduped = int(suppression.get("dedupe_suppressed_count") or 0)
    lines.append("")
    lines.append(f"Dedupe suppressions (last window): {deduped}")

    return "\n".join(lines).strip()


def mark_daily_summary_sent(*, state: dict[str, Any], now_local: datetime, now_utc: datetime) -> None:
    state.setdefault("daily_summary", {})
    state["daily_summary"]["last_sent_date_local"] = now_local.date().isoformat()
    state["daily_summary"]["last_sent_timestamp"] = _iso_z(now_utc)
