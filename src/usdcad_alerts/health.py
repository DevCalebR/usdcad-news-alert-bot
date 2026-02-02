from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ET_TZ = ZoneInfo("America/New_York")


@dataclass
class HealthEvent:
    key: str
    message: str
    level: str
    timestamp_et: datetime


class HealthNotifier:
    def __init__(self, notifier, state_path=".state/health.json", cooldown_minutes=60):
        self._notifier = notifier
        self._state_path = Path(state_path)
        self._cooldown_minutes = int(cooldown_minutes)
        self._state = self._load_state()

    def _load_state(self) -> dict:
        if not self._state_path.exists():
            return {"last_sent": {}, "history": []}
        try:
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return {"last_sent": {}, "history": []}
            last_sent = raw.get("last_sent", {})
            history = raw.get("history", [])
            if not isinstance(last_sent, dict):
                last_sent = {}
            if not isinstance(history, list):
                history = []
            safe_history = []
            for item in history:
                if not isinstance(item, dict):
                    continue
                safe_history.append(
                    {
                        "key": str(item.get("key", "")),
                        "level": str(item.get("level", "ERROR")),
                        "message": str(item.get("message", "")),
                        "timestamp": str(item.get("timestamp", "")),
                    }
                )
            return {
                "last_sent": {str(k): str(v) for k, v in last_sent.items()},
                "history": safe_history[-200:],
            }
        except Exception:
            return {"last_sent": {}, "history": []}

    def _save_state(self) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        self._state_path.write_text(json.dumps(self._state), encoding="utf-8")

    def _last_sent_time(self, key: str) -> datetime | None:
        value = self._state.get("last_sent", {}).get(key)
        if not value:
            return None
        try:
            dt = datetime.fromisoformat(value)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=ET_TZ)
            return dt.astimezone(ET_TZ)
        except Exception:
            return None

    def notify_once_per_cooldown(self, key: str, message: str, level="ERROR") -> bool:
        now = datetime.now(ET_TZ)
        last_sent = self._last_sent_time(key)
        if last_sent is not None:
            if now - last_sent < timedelta(minutes=self._cooldown_minutes):
                return False

        emoji = "🚨" if level == "ERROR" else "⚠️"
        formatted = (
            f"{emoji} USD/CAD Bot Health ({level})\n"
            f"Key: {key}\n"
            f"Time: {now.strftime('%Y-%m-%d %H:%M ET')}\n"
            f"Details: {message}"
        )
        try:
            self._notifier.send(formatted)
        except Exception as exc:
            print(f"⚠️ USD/CAD Bot Health delivery failed: {exc}")
            return False

        self._state.setdefault("last_sent", {})[key] = now.isoformat()
        history = self._state.setdefault("history", [])
        history.append(
            {
                "key": key,
                "level": level,
                "message": message,
                "timestamp": now.isoformat(),
            }
        )
        self._state["history"] = history[-200:]
        try:
            self._save_state()
        except Exception:
            pass
        return True

    def recent_counts_by_key(self, hours: int = 24) -> dict[str, int]:
        cutoff = datetime.now(ET_TZ) - timedelta(hours=hours)
        counts: dict[str, int] = {}
        for item in self._state.get("history", []):
            try:
                ts = datetime.fromisoformat(str(item.get("timestamp", "")))
            except Exception:
                continue
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=ET_TZ)
            if ts.astimezone(ET_TZ) < cutoff:
                continue
            key = str(item.get("key", "unknown"))
            counts[key] = counts.get(key, 0) + 1
        return counts
