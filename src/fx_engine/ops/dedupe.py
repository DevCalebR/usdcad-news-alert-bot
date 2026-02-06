from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fx_engine.config import pairs as pairs_config
from fx_engine.config import thresholds
from fx_engine.models.schemas import EconomicEvent, EngineResult
from fx_engine.ops.state import atomic_write_json, ensure_engine_state_dir, read_json


DEFAULT_LAST_ALERTS_PATH = Path("data/engine_state/last_alerts.json")


def build_dedupe_key(*, pair: str, event: EconomicEvent, mode: str = "trend") -> str:
    # Must be stable and derived only from EngineResult fields.
    return f"{pair}|{event.currency}|{event.name}|{event.time_local_iso}|{event.impact}|mode={mode}"


def build_daily_outlook_key(*, pair: str, date_label: str) -> str:
    return f"daily_outlook|{pair}|{date_label}"


def build_post_event_key(*, pair: str, event: EconomicEvent) -> str:
    return f"post_event|{pair}|{event.currency}|{event.name}|{event.time_local_iso}|{event.impact}"


def infer_alert_mode(result: EngineResult) -> str:
    # Must be deterministic and derived only from EngineResult fields.
    if result.decision.should_alert and result.structure.weekly_bias == "neutral":
        return "range"
    return "trend"


def dedupe_key_from_result(result: EngineResult) -> str | None:
    if result.catalyst.next_event is None:
        return None
    return build_dedupe_key(pair=result.pair, event=result.catalyst.next_event, mode=infer_alert_mode(result))


def window_seconds_for_pair(pair: str) -> int:
    cfg = pairs_config.get_pair_config(pair)
    if cfg.alert_dedupe_window_seconds is not None:
        return int(cfg.alert_dedupe_window_seconds)
    return int(thresholds.ALERT_DEDUPE_WINDOW_SECONDS)


@dataclass(frozen=True)
class DedupeDecision:
    should_send: bool
    dedupe_key: str | None
    last_sent_timestamp: str | None
    age_seconds: int | None
    window_seconds: int | None


def load_last_alerts(path: Path = DEFAULT_LAST_ALERTS_PATH) -> dict[str, Any]:
    payload = read_json(path)
    if not isinstance(payload, dict):
        return {"alerts": {}}
    alerts = payload.get("alerts")
    if not isinstance(alerts, dict):
        payload["alerts"] = {}
    return payload


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def check_dedupe(
    *,
    dedupe_key: str | None,
    now_utc: datetime,
    window_seconds: int,
    state_path: Path = DEFAULT_LAST_ALERTS_PATH,
) -> DedupeDecision:
    if dedupe_key is None:
        return DedupeDecision(
            should_send=True,
            dedupe_key=None,
            last_sent_timestamp=None,
            age_seconds=None,
            window_seconds=None,
        )

    payload = load_last_alerts(state_path)
    alerts: dict[str, Any] = payload.get("alerts") or {}
    raw_last = alerts.get(dedupe_key)
    last_ts = _parse_ts(raw_last.get("last_sent_timestamp") if isinstance(raw_last, dict) else None)
    if last_ts is None:
        return DedupeDecision(
            should_send=True,
            dedupe_key=dedupe_key,
            last_sent_timestamp=None,
            age_seconds=None,
            window_seconds=window_seconds,
        )

    age = int((now_utc - last_ts).total_seconds())
    if age < window_seconds:
        return DedupeDecision(
            should_send=False,
            dedupe_key=dedupe_key,
            last_sent_timestamp=last_ts.isoformat(),
            age_seconds=age,
            window_seconds=window_seconds,
        )

    return DedupeDecision(
        should_send=True,
        dedupe_key=dedupe_key,
        last_sent_timestamp=last_ts.isoformat(),
        age_seconds=age,
        window_seconds=window_seconds,
    )


def mark_sent(
    *,
    dedupe_key: str,
    sent_at_utc: datetime,
    state_path: Path = DEFAULT_LAST_ALERTS_PATH,
) -> None:
    ensure_engine_state_dir()
    payload = load_last_alerts(state_path)
    alerts: dict[str, Any] = payload.get("alerts") or {}
    alerts[dedupe_key] = {"last_sent_timestamp": sent_at_utc.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")}
    payload["alerts"] = alerts
    payload["updated_at"] = sent_at_utc.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    payload.setdefault("schema_version", "1.0")
    atomic_write_json(state_path, payload)
