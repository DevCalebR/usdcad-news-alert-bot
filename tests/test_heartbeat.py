from datetime import datetime
from zoneinfo import ZoneInfo

from usdcad_alerts import scheduler


class FakeJob:
    def __init__(self, job_id: str, args=None, next_run_time=None):
        self.id = job_id
        self.args = args or []
        self.next_run_time = next_run_time


class FakeScheduler:
    def __init__(self):
        self.jobs = []

    def add_job(self, func, id, trigger, replace_existing, args, **kwargs):
        self.jobs = [job for job in self.jobs if job.id != id]
        self.jobs.append(FakeJob(id, args=args, next_run_time=None))

    def get_jobs(self):
        return list(self.jobs)


class FakeNotifier:
    def __init__(self):
        self.messages = []

    def send(self, text: str) -> None:
        self.messages.append(text)


def test_schedule_heartbeat_jobs_creates_three_unique_deterministic_ids():
    sched = FakeScheduler()
    ids = scheduler.schedule_heartbeat_jobs(
        sched,
        provider="forexfactory",
        selected_events=7,
        heartbeat_times_et="09:00,14:00,18:00",
    )

    assert ids == ["heartbeat-0900", "heartbeat-1400", "heartbeat-1800"]
    assert len(set(ids)) == 3
    assert {job.id for job in sched.get_jobs()} == set(ids)

    ids_again = scheduler.schedule_heartbeat_jobs(
        sched,
        provider="forexfactory",
        selected_events=7,
        heartbeat_times_et="09:00,14:00,18:00",
    )
    assert ids_again == ids
    assert len(sched.get_jobs()) == 3


def test_heartbeat_message_includes_required_fields():
    message = scheduler.format_heartbeat_message(
        provider="forexfactory",
        selected_events=8,
        job_count=21,
        next_alert=("2026-02-02 09:15", "CPI y/y", "pre (60m)"),
        heartbeat_time_label="14:00",
        now_et=datetime(2026, 2, 2, 14, 0, tzinfo=ZoneInfo("America/New_York")),
    )

    assert "USD/CAD News Bot Heartbeat" in message
    assert "Status: RUNNING" in message
    assert "Provider: forexfactory" in message
    assert "Events scheduled: 8" in message
    assert "Jobs active: 21" in message
    assert "Next alert: 2026-02-02 09:15 ET | CPI y/y | pre (60m)" in message
    assert "Heartbeat time: 14:00 ET" in message
    assert "Now: 2026-02-02 14:00:00 ET" in message


def test_startup_heartbeat_uses_schedule_text_not_time():
    message = scheduler.format_heartbeat_message(
        provider="forexfactory",
        selected_events=3,
        job_count=9,
        next_alert=("2026-02-02 09:15", "CPI y/y", "pre (60m)"),
        heartbeat_time_label="14:01",
        heartbeat_schedule_et="09:00,14:00,18:00",
        now_et=datetime(2026, 2, 2, 14, 1, tzinfo=ZoneInfo("America/New_York")),
        trigger="startup",
    )
    assert "Heartbeat schedule: 09:00, 14:00, 18:00 ET" in message
    assert "Heartbeat time:" not in message


def test_scheduled_heartbeat_uses_time_label():
    message = scheduler.format_heartbeat_message(
        provider="forexfactory",
        selected_events=3,
        job_count=9,
        next_alert=None,
        heartbeat_time_label="14:00",
        now_et=datetime(2026, 2, 2, 14, 0, tzinfo=ZoneInfo("America/New_York")),
    )
    assert "Heartbeat time: 14:00 ET" in message
    assert "Heartbeat schedule:" not in message


def test_next_alert_details_includes_pre_offset():
    tz = ZoneInfo("America/New_York")
    sched = FakeScheduler()
    sched.jobs = [
        FakeJob(
            "alert-1",
            args=[{"event": "CPI y/y"}, "pre", 15],
            next_run_time=datetime(2026, 2, 2, 9, 15, tzinfo=tz),
        ),
    ]
    details = scheduler._next_alert_details(sched, tz)
    assert details == ("2026-02-02 09:15", "CPI y/y", "pre (15m)")


def test_startup_heartbeat_enabled_sends_once(monkeypatch):
    notifier = FakeNotifier()
    sched = FakeScheduler()
    sched._usdcad_provider = "forexfactory"
    sched._usdcad_selected_events = 4
    scheduler._startup_heartbeat_sent = False

    monkeypatch.setattr(scheduler.config, "get_heartbeat_on_start", lambda: True)
    monkeypatch.setattr(scheduler.config, "get_heartbeat_times_et", lambda: "09:00,14:00,18:00")
    monkeypatch.setattr(scheduler, "build_notifier_from_env", lambda: notifier)

    first = scheduler.send_startup_heartbeat_if_enabled(sched)
    second = scheduler.send_startup_heartbeat_if_enabled(sched)

    assert first is True
    assert second is False
    assert len(notifier.messages) == 1
    assert "Trigger: startup" in notifier.messages[0]
    assert "Heartbeat schedule: 09:00, 14:00, 18:00 ET" in notifier.messages[0]


def test_startup_heartbeat_disabled_sends_none(monkeypatch):
    notifier = FakeNotifier()
    sched = FakeScheduler()
    sched._usdcad_provider = "forexfactory"
    sched._usdcad_selected_events = 4
    scheduler._startup_heartbeat_sent = False

    monkeypatch.setattr(scheduler.config, "get_heartbeat_on_start", lambda: False)
    monkeypatch.setattr(scheduler, "build_notifier_from_env", lambda: notifier)

    sent = scheduler.send_startup_heartbeat_if_enabled(sched)

    assert sent is False
    assert notifier.messages == []
