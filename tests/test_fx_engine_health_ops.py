from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fx_engine.ops import health


def test_degraded_warning_rate_limited_and_resets_on_recovery():
    t0 = datetime(2026, 2, 5, 14, 0, tzinfo=timezone.utc)
    state = health.default_health_state(now_utc=t0)

    # Simulate consecutive failures reaching threshold.
    state["sources"]["oanda"]["consecutive_fail"] = 3
    decision1 = health.degraded_warning_due(
        state=state,
        source="oanda",
        now_utc=t0,
        fail_consecutive_threshold=3,
        cooldown_seconds=21600,
    )
    assert decision1.should_send is True
    assert decision1.message

    health.mark_warning_sent(state=state, source="oanda", now_utc=t0)

    # Within cooldown -> suppressed.
    decision2 = health.degraded_warning_due(
        state=state,
        source="oanda",
        now_utc=t0 + timedelta(hours=1),
        fail_consecutive_threshold=3,
        cooldown_seconds=21600,
    )
    assert decision2.should_send is False

    # After cooldown -> allowed again (still degraded).
    decision3 = health.degraded_warning_due(
        state=state,
        source="oanda",
        now_utc=t0 + timedelta(hours=7),
        fail_consecutive_threshold=3,
        cooldown_seconds=21600,
    )
    assert decision3.should_send is True

    # Recovery resets warning gate.
    state["sources"]["oanda"]["consecutive_fail"] = 0
    state["sources"]["oanda"]["last_warn_timestamp"] = None

    # New degraded episode -> can warn even within the old cooldown window.
    state["sources"]["oanda"]["consecutive_fail"] = 3
    decision4 = health.degraded_warning_due(
        state=state,
        source="oanda",
        now_utc=t0 + timedelta(hours=2),
        fail_consecutive_threshold=3,
        cooldown_seconds=21600,
    )
    assert decision4.should_send is True


def test_daily_summary_due_logic():
    tz = ZoneInfo("America/New_York")
    now_utc = datetime(2026, 2, 5, 14, 0, tzinfo=timezone.utc)
    state = health.default_health_state(now_utc=now_utc)

    before = datetime(2026, 2, 5, 8, 59, tzinfo=tz)
    assert (
        health.should_send_daily_summary(
            state=state,
            now_local=before,
            summary_hour=9,
            summary_minute=0,
        )
        is False
    )

    at_time = datetime(2026, 2, 5, 9, 0, tzinfo=tz)
    assert (
        health.should_send_daily_summary(
            state=state,
            now_local=at_time,
            summary_hour=9,
            summary_minute=0,
        )
        is True
    )

    # If we missed the exact minute, we still want to send (one per day) once we're past the scheduled time.
    late = datetime(2026, 2, 5, 10, 30, tzinfo=tz)
    assert (
        health.should_send_daily_summary(
            state=state,
            now_local=late,
            summary_hour=9,
            summary_minute=0,
        )
        is True
    )

    # Already sent today -> suppressed.
    state["daily_summary"]["last_sent_date_local"] = "2026-02-05"
    assert (
        health.should_send_daily_summary(
            state=state,
            now_local=late,
            summary_hour=9,
            summary_minute=0,
        )
        is False
    )

