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
