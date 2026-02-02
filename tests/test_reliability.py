from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from usdcad_alerts import calendar_ff, oanda, scheduler


class DummyHealthNotifier:
    def __init__(self):
        self.calls = []

    def notify_once_per_cooldown(self, key: str, message: str, level: str = "ERROR"):
        self.calls.append((key, level, message))
        return True

    def recent_counts_by_key(self, hours: int = 24):
        return {}


class DummyScheduler:
    def __init__(self):
        self.jobs = []

    def add_job(self, func, id, trigger, args, replace_existing, **kwargs):
        self.jobs = [job for job in self.jobs if job["id"] != id]
        self.jobs.append({"id": id, "trigger": trigger, "args": args, "kwargs": kwargs})

    def get_jobs(self):
        return []


def test_no_events_next_24h_triggers_health_warn():
    health = DummyHealthNotifier()
    now = datetime(2026, 2, 2, 9, 0, tzinfo=ZoneInfo("America/New_York"))
    scheduler.check_no_events_next_24h(
        [],
        now=now,
        tz=ZoneInfo("America/New_York"),
        provider="forexfactory",
        stats={
            "fetched": 10,
            "relevant": 5,
            "after_importance": 4,
            "after_speeches": 4,
            "selected": 0,
        },
        health_notifier=health,
    )
    assert len(health.calls) == 1
    assert health.calls[0][0] == "no_events_next_24h"
    assert health.calls[0][1] == "WARN"


def test_calendar_parse_suspect_triggers_when_html_has_rows_but_no_usdcad(tmp_path, monkeypatch):
    html = """
    <table>
      <tr class='calendar__row'>
        <td class='calendar__date'>Mon Feb 03 2099</td>
        <td class='calendar__time'>8:30am</td>
        <td class='calendar__currency'>MXN</td>
        <td class='calendar__event'>Mexico CPI</td>
      </tr>
    </table>
    """
    health = DummyHealthNotifier()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        calendar_ff,
        "_fetch_calendar_html_with_meta",
        lambda: (html, {"calendar_source": "live", "calendar_source_age_minutes": 0}),
    )
    events, meta = calendar_ff.fetch_events_usdcad_ff_with_meta(health_notifier=health)
    assert events == []
    assert meta["raw_fetch_ok"] is True
    assert any(call[0] == "calendar_parse_suspect" for call in health.calls)
    assert (tmp_path / ".state" / "ff_last.html").exists()


def test_oanda_stale_triggers_warn(monkeypatch):
    stale_calls = []

    class FakeHealthNotifier:
        def __init__(self, *args, **kwargs):
            pass

        def notify_once_per_cooldown(self, key: str, message: str, level: str = "ERROR"):
            stale_calls.append((key, level))
            return True

    now = datetime.now(timezone.utc)
    stale_time = (now - timedelta(minutes=30)).isoformat().replace("+00:00", "Z")

    monkeypatch.setattr("usdcad_alerts.health.HealthNotifier", FakeHealthNotifier)
    monkeypatch.setattr("usdcad_alerts.notifiers.build_notifier_from_env", lambda: object())
    monkeypatch.setattr(oanda.config, "get_health_alerts_enabled", lambda: True)
    monkeypatch.setattr(oanda.config, "get_oanda_stale_minutes", lambda: 10)
    monkeypatch.setattr(oanda.config, "get_atr_timeframe", lambda: "M15")
    monkeypatch.setattr(oanda.config, "get_atr_periods", lambda: 14)
    monkeypatch.setattr(oanda.OandaClient, "enabled", property(lambda self: True))
    monkeypatch.setattr(
        oanda.OandaClient,
        "fetch_pricing",
        lambda self, instrument: {"bids": [{"price": "1.3500"}], "asks": [{"price": "1.3502"}]},
    )
    monkeypatch.setattr(
        oanda.OandaClient,
        "fetch_candles",
        lambda self, instrument, granularity, count: [
            {
                "time": stale_time,
                "complete": True,
                "mid": {"o": "1.3490", "h": "1.3510", "l": "1.3485", "c": "1.3500"},
            }
            for _ in range(20)
        ],
    )

    ctx = oanda.get_usdcad_context()
    assert ctx["available"] is True
    assert any(key == "oanda_stale" and level == "WARN" for key, level in stale_calls)


def test_daily_health_summary_job_scheduled_when_enabled(monkeypatch):
    sched = DummyScheduler()
    monkeypatch.setattr(scheduler.config, "get_daily_health_summary_enabled", lambda: True)
    monkeypatch.setattr(scheduler.config, "get_daily_health_summary_time_et", lambda: "18:30")
    job_id = scheduler.schedule_daily_health_summary(
        sched,
        provider="forexfactory",
        selected_events=5,
        calendar_source_line="Calendar source: live (forexfactory)",
    )
    assert job_id == "daily-health-summary"
    assert len(sched.jobs) == 1
    assert sched.jobs[0]["trigger"] == "cron"
