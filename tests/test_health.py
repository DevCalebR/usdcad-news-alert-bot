from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from usdcad_alerts.health import HealthNotifier
from usdcad_alerts import scheduler


class DummyNotifier:
    def __init__(self):
        self.messages = []

    def send(self, text: str) -> None:
        self.messages.append(text)


def test_notify_once_per_cooldown_sends_then_suppresses(tmp_path):
    notifier = DummyNotifier()
    state_path = tmp_path / "health.json"
    health = HealthNotifier(notifier, state_path=state_path, cooldown_minutes=60)

    first = health.notify_once_per_cooldown("calendar_fetch_failed", "HTTP 503", level="ERROR")
    second = health.notify_once_per_cooldown("calendar_fetch_failed", "HTTP 503", level="ERROR")

    assert first is True
    assert second is False
    assert len(notifier.messages) == 1


def test_state_persists_across_instances(tmp_path):
    notifier1 = DummyNotifier()
    state_path = tmp_path / "health.json"
    h1 = HealthNotifier(notifier1, state_path=state_path, cooldown_minutes=60)
    assert h1.notify_once_per_cooldown("scheduler_no_jobs", "No jobs", level="WARN") is True

    notifier2 = DummyNotifier()
    h2 = HealthNotifier(notifier2, state_path=state_path, cooldown_minutes=60)
    assert h2.notify_once_per_cooldown("scheduler_no_jobs", "No jobs", level="WARN") is False
    assert notifier2.messages == []


def test_corrupted_state_file_resets_safely(tmp_path):
    state_path = tmp_path / "health.json"
    state_path.write_text("{not-json", encoding="utf-8")
    notifier = DummyNotifier()
    health = HealthNotifier(notifier, state_path=state_path, cooldown_minutes=60)

    sent = health.notify_once_per_cooldown("oanda_fetch_failed", "timeout", level="ERROR")

    assert sent is True
    assert len(notifier.messages) == 1


def test_calendar_fetch_exception_triggers_one_health_alert_per_cooldown(tmp_path, monkeypatch):
    state_path = tmp_path / "health.json"
    notifier = DummyNotifier()
    health = HealthNotifier(notifier, state_path=state_path, cooldown_minutes=60)

    monkeypatch.setattr(
        scheduler.calendar_ff,
        "fetch_events_usdcad_ff_with_meta",
        lambda days_ahead=14: (_ for _ in ()).throw(RuntimeError("boom")),
    )

    events1, _ = scheduler.fetch_events_with_health("forexfactory", health)
    events2, _ = scheduler.fetch_events_with_health("forexfactory", health)

    assert events1 == []
    assert events2 == []
    assert len(notifier.messages) == 1
    assert "calendar_fetch_failed" in notifier.messages[0]


def test_daily_health_summary_includes_calendar_source_line(monkeypatch):
    messages = []

    class DummyNotifier:
        def send(self, text: str) -> None:
            messages.append(text)

    class DummyHealthNotifier:
        def recent_counts_by_key(self, hours: int = 24):
            return {}

    class DummyScheduler:
        def get_jobs(self):
            return []

    monkeypatch.setattr(scheduler, "_build_health_notifier", lambda: DummyHealthNotifier())
    monkeypatch.setattr(scheduler, "build_notifier_from_env", lambda: DummyNotifier())

    scheduler._send_daily_health_summary(
        DummyScheduler(),
        "forexfactory",
        3,
        "Calendar source: cache (stale) age=12m",
    )

    assert messages
    assert "Calendar source: cache (stale) age=12m" in messages[0]


def test_calendar_audit_normal_no_alert(monkeypatch, tmp_path):
    summary_messages = []
    health_messages = []

    class SummaryNotifier:
        def send(self, text: str) -> None:
            summary_messages.append(text)

    class HealthSink:
        def send(self, text: str) -> None:
            health_messages.append(text)

    health = HealthNotifier(HealthSink(), state_path=tmp_path / "health.json", cooldown_minutes=60)

    class DummyScheduler:
        def get_jobs(self):
            return []

    now = datetime.now(ZoneInfo("America/New_York"))
    events = [
        {
            "datetime_et": now + timedelta(days=1),
            "importance": 2,
            "country": "United States",
            "event": "CPI",
        }
    ]
    monkeypatch.setattr(scheduler, "_build_health_notifier", lambda: health)
    monkeypatch.setattr(scheduler, "build_notifier_from_env", lambda: SummaryNotifier())
    monkeypatch.setattr(
        scheduler,
        "fetch_events_with_health",
        lambda provider, health_notifier: (events, {"calendar_source": "cache"}),
    )
    monkeypatch.setattr(scheduler.config, "get_calendar_audit_enabled", lambda: True)
    monkeypatch.setattr(scheduler.config, "get_calendar_audit_lookahead_days", lambda: 7)
    monkeypatch.setattr(scheduler.config, "get_calendar_audit_importance_min", lambda: 2)
    monkeypatch.setattr(scheduler.config, "get_calendar_audit_min_events", lambda: 1)

    scheduler._send_daily_health_summary(
        DummyScheduler(),
        "forexfactory",
        1,
        "Calendar source: cache (forexfactory) age=1m",
    )

    assert summary_messages
    assert "Calendar audit: 1 events (>=imp2) in next 7d (source=cache)" in summary_messages[0]
    assert health_messages == []


def test_calendar_audit_low_count_triggers_throttled_alert(monkeypatch, tmp_path):
    summary_messages = []
    health_messages = []

    class SummaryNotifier:
        def send(self, text: str) -> None:
            summary_messages.append(text)

    class HealthSink:
        def send(self, text: str) -> None:
            health_messages.append(text)

    health = HealthNotifier(HealthSink(), state_path=tmp_path / "health.json", cooldown_minutes=60)

    class DummyScheduler:
        def get_jobs(self):
            return []

    now = datetime.now(ZoneInfo("America/New_York"))
    events = [
        {
            "datetime_et": now + timedelta(days=1),
            "importance": 2,
            "country": "Canada",
            "event": "CPI",
        }
    ]
    monkeypatch.setattr(scheduler, "_build_health_notifier", lambda: health)
    monkeypatch.setattr(scheduler, "build_notifier_from_env", lambda: SummaryNotifier())
    monkeypatch.setattr(
        scheduler,
        "fetch_events_with_health",
        lambda provider, health_notifier: (events, {"calendar_source": "snapshot"}),
    )
    monkeypatch.setattr(scheduler.config, "get_calendar_audit_enabled", lambda: True)
    monkeypatch.setattr(scheduler.config, "get_calendar_audit_lookahead_days", lambda: 7)
    monkeypatch.setattr(scheduler.config, "get_calendar_audit_importance_min", lambda: 2)
    monkeypatch.setattr(scheduler.config, "get_calendar_audit_min_events", lambda: 3)

    scheduler._send_daily_health_summary(
        DummyScheduler(),
        "forexfactory",
        1,
        "Calendar source: snapshot age=15m",
    )
    scheduler._send_daily_health_summary(
        DummyScheduler(),
        "forexfactory",
        1,
        "Calendar source: snapshot age=15m",
    )

    assert summary_messages
    assert "Calendar audit: 1 events (>=imp2) in next 7d (source=snapshot) LOW" in summary_messages[0]
    assert len(health_messages) == 1
    assert "Key: calendar_audit_low_events" in health_messages[0]


def test_calendar_audit_respects_thresholds(monkeypatch, tmp_path):
    summary_messages = []
    health_messages = []

    class SummaryNotifier:
        def send(self, text: str) -> None:
            summary_messages.append(text)

    class HealthSink:
        def send(self, text: str) -> None:
            health_messages.append(text)

    health = HealthNotifier(HealthSink(), state_path=tmp_path / "health.json", cooldown_minutes=60)

    class DummyScheduler:
        def get_jobs(self):
            return []

    now = datetime.now(ZoneInfo("America/New_York"))
    events = [
        {
            "datetime_et": now + timedelta(hours=12),
            "importance": 2,
            "country": "United States",
            "event": "Retail Sales",
        },
        {
            "datetime_et": now + timedelta(days=2),
            "importance": 3,
            "country": "Canada",
            "event": "CPI",
        },
    ]
    monkeypatch.setattr(scheduler, "_build_health_notifier", lambda: health)
    monkeypatch.setattr(scheduler, "build_notifier_from_env", lambda: SummaryNotifier())
    monkeypatch.setattr(
        scheduler,
        "fetch_events_with_health",
        lambda provider, health_notifier: (events, {"calendar_source": "live"}),
    )
    monkeypatch.setattr(scheduler.config, "get_calendar_audit_enabled", lambda: True)
    monkeypatch.setattr(scheduler.config, "get_calendar_audit_lookahead_days", lambda: 1)
    monkeypatch.setattr(scheduler.config, "get_calendar_audit_importance_min", lambda: 3)
    monkeypatch.setattr(scheduler.config, "get_calendar_audit_min_events", lambda: 0)

    scheduler._send_daily_health_summary(
        DummyScheduler(),
        "forexfactory",
        1,
        "Calendar source: live (forexfactory)",
    )

    assert summary_messages
    assert "Calendar audit: 0 events (>=imp3) in next 1d (source=live)" in summary_messages[0]
    assert health_messages == []
