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
        next_alert=("2026-02-02 09:15", "CPI y/y", "pre"),
        heartbeat_time_label="14:00",
        now_et=datetime(2026, 2, 2, 14, 0, tzinfo=ZoneInfo("America/New_York")),
    )

    assert "USD/CAD News Bot Heartbeat" in message
    assert "Status: RUNNING" in message
    assert "Provider: forexfactory" in message
    assert "Events scheduled: 8" in message
    assert "Jobs active: 21" in message
    assert "Next alert: 2026-02-02 09:15 ET | CPI y/y | pre" in message
    assert "Heartbeat time: 14:00 ET" in message
    assert "Now: 2026-02-02 14:00:00 ET" in message
