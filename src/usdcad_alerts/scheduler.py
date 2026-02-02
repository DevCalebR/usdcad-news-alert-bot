import hashlib
import logging
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from . import bias as bias_module
from . import calendar_ff
from . import calendar_te
from . import config
from . import formatters
from . import oanda
from .notifiers import build_notifier_from_env

LOGGER = logging.getLogger(__name__)
_startup_heartbeat_sent = False


def _is_speech_event(event: dict) -> bool:
    name = str(event.get("event", "")).lower()
    category = str(event.get("category", "")).lower()
    return "speaks" in name or "speech" in category


def apply_event_filters(
    events: list[dict],
    *,
    min_importance: int,
    max_events: int,
    exclude_speeches: bool,
) -> tuple[list[dict], dict]:
    relevant = [e for e in events if bias_module.is_usdcad_relevant(e)]
    by_importance = [e for e in relevant if int(e.get("importance", 0) or 0) >= min_importance]
    if exclude_speeches:
        speech_filtered = [e for e in by_importance if not _is_speech_event(e)]
    else:
        speech_filtered = by_importance

    ranked = sorted(speech_filtered, key=lambda e: bias_module.event_weight(e), reverse=True)
    selected = ranked[:max_events]
    stats = {
        "fetched": len(events),
        "relevant": len(relevant),
        "after_importance": len(by_importance),
        "after_speeches": len(speech_filtered),
        "selected": len(selected),
    }
    return selected, stats


def _event_id(event: dict, alert_time: datetime, alert_type: str) -> str:
    raw = f"{event.get('country')}|{event.get('event')}|{event.get('datetime_et')}|{alert_type}|{alert_time.isoformat()}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _heartbeat_job_id(time_label: str) -> str:
    return f"heartbeat-{time_label.replace(':', '')}"


def parse_heartbeat_times_et(value: str) -> list[str]:
    parsed: list[str] = []
    seen: set[str] = set()
    for raw in str(value or "").split(","):
        token = raw.strip()
        if not token:
            continue
        try:
            hour_str, minute_str = token.split(":", 1)
            hour = int(hour_str)
            minute = int(minute_str)
        except (ValueError, TypeError):
            LOGGER.warning("Skipping invalid heartbeat time token: %s", token)
            continue
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            LOGGER.warning("Skipping out-of-range heartbeat time token: %s", token)
            continue
        normalized = f"{hour:02d}:{minute:02d}"
        if normalized in seen:
            continue
        seen.add(normalized)
        parsed.append(normalized)
    return parsed


def _next_alert_details(scheduler: Any, tz: ZoneInfo) -> tuple[str, str, str] | None:
    upcoming: list[tuple[datetime, str, str]] = []
    for job in scheduler.get_jobs():
        job_id = getattr(job, "id", "")
        if str(job_id).startswith("heartbeat-"):
            continue
        run_time = getattr(job, "next_run_time", None)
        if run_time is None:
            continue
        args = list(getattr(job, "args", []) or [])
        event_name = "Unknown event"
        alert_type = "unknown"
        if len(args) >= 2 and isinstance(args[0], dict):
            event_name = str(args[0].get("event", event_name))
            alert_type = str(args[1])
        upcoming.append((run_time.astimezone(tz), event_name, alert_type))
    if not upcoming:
        return None
    run_time, event_name, alert_type = sorted(upcoming, key=lambda item: item[0])[0]
    return run_time.strftime("%Y-%m-%d %H:%M"), event_name, alert_type


def format_heartbeat_message(
    *,
    provider: str,
    selected_events: int,
    job_count: int,
    next_alert: tuple[str, str, str] | None,
    heartbeat_time_label: str,
    now_et: datetime,
    trigger: str | None = None,
) -> str:
    lines = [
        "USD/CAD News Bot Heartbeat ✅",
        "Status: RUNNING",
        f"Provider: {provider}",
        f"Events scheduled: {selected_events}",
        f"Jobs active: {job_count}",
    ]
    if next_alert is None:
        lines.append("Next alert: none scheduled")
    else:
        when_text, event_name, alert_type = next_alert
        lines.append(f"Next alert: {when_text} ET | {event_name} | {alert_type}")
    lines.extend(
        [
            f"Heartbeat time: {heartbeat_time_label} ET",
            f"Now: {now_et.strftime('%Y-%m-%d %H:%M:%S ET')}",
        ]
    )
    if trigger:
        lines.append(f"Trigger: {trigger}")
    return "\n".join(lines)


def _send_heartbeat(
    scheduler: Any,
    provider: str,
    selected_events: int,
    heartbeat_time_label: str,
) -> None:
    tz = ZoneInfo(config.TIMEZONE)
    now_et = datetime.now(tz)
    job_count = len(scheduler.get_jobs())
    next_alert = _next_alert_details(scheduler, tz)
    message = format_heartbeat_message(
        provider=provider,
        selected_events=selected_events,
        job_count=job_count,
        next_alert=next_alert,
        heartbeat_time_label=heartbeat_time_label,
        now_et=now_et,
    )
    notifier = build_notifier_from_env()
    notifier.send(message)
    LOGGER.info(message)


def send_startup_heartbeat_if_enabled(scheduler: Any) -> bool:
    global _startup_heartbeat_sent
    if _startup_heartbeat_sent or not config.get_heartbeat_on_start():
        return False

    tz = ZoneInfo(config.TIMEZONE)
    now_et = datetime.now(tz)
    provider = str(getattr(scheduler, "_usdcad_provider", "unknown"))
    selected_events = int(getattr(scheduler, "_usdcad_selected_events", 0))
    job_count = len(scheduler.get_jobs())
    next_alert = _next_alert_details(scheduler, tz)
    message = format_heartbeat_message(
        provider=provider,
        selected_events=selected_events,
        job_count=job_count,
        next_alert=next_alert,
        heartbeat_time_label=now_et.strftime("%H:%M"),
        now_et=now_et,
        trigger="startup",
    )
    notifier = build_notifier_from_env()
    notifier.send(message)
    LOGGER.info(message)
    _startup_heartbeat_sent = True
    return True


def schedule_heartbeat_jobs(
    scheduler: Any,
    *,
    provider: str,
    selected_events: int,
    heartbeat_times_et: str,
) -> list[str]:
    job_ids: list[str] = []
    for time_label in parse_heartbeat_times_et(heartbeat_times_et):
        hour, minute = map(int, time_label.split(":"))
        job_id = _heartbeat_job_id(time_label)
        scheduler.add_job(
            _send_heartbeat,
            id=job_id,
            trigger="cron",
            hour=hour,
            minute=minute,
            args=[scheduler, provider, selected_events, time_label],
            replace_existing=True,
        )
        LOGGER.info("Scheduled heartbeat at %s ET", time_label)
        job_ids.append(job_id)
    return job_ids


def _mark_conflicts(events: list[dict]) -> None:
    by_time: dict[datetime, list[dict]] = {}
    for event in events:
        by_time.setdefault(event["datetime_et"], []).append(event)
    for same_time_events in by_time.values():
        if len(same_time_events) < 2:
            continue
        has_us = any("UNITED STATES" in e["country"].upper() for e in same_time_events)
        has_ca = any("CANADA" in e["country"].upper() for e in same_time_events)
        if has_us and has_ca:
            for event in same_time_events:
                event["conflict"] = True


def _send_alert(event: dict, alert_type: str, minutes: int | None = None) -> None:
    ctx = oanda.get_usdcad_context()
    bias = bias_module.compute_pre_event_bias(event, ctx)
    if alert_type == "pre":
        message = formatters.format_pre_event_alert(event, ctx, bias, minutes or 0)
    elif alert_type == "during":
        message = formatters.format_during_event_alert(event, ctx, bias)
    else:
        message = formatters.format_post_event_alert(event, ctx, bias)

    notifier = build_notifier_from_env()
    notifier.send(message)
    LOGGER.info(message)


def schedule_events() -> Any:
    from apscheduler.schedulers.background import BackgroundScheduler

    config.require_calendar_keys()
    tz = ZoneInfo(config.TIMEZONE)
    scheduler = BackgroundScheduler(timezone=tz)

    provider = config.get_calendar_provider()
    if provider == "tradingeconomics":
        events = calendar_te.fetch_events_us_ca(days_ahead=14)
    else:
        events = calendar_ff.fetch_events_usdcad_ff(days_ahead=14)
    min_importance = config.get_min_importance()
    max_events = config.get_max_events()
    exclude_speeches = config.get_exclude_speeches()
    ranked, stats = apply_event_filters(
        events,
        min_importance=min_importance,
        max_events=max_events,
        exclude_speeches=exclude_speeches,
    )
    _mark_conflicts(ranked)

    now = datetime.now(tz)
    scheduled_preview: list[tuple[datetime, str, str]] = []
    for event in ranked:
        event_time = event["datetime_et"].astimezone(tz)
        alert_specs = [
            ("pre", event_time - timedelta(minutes=60), 60),
            ("pre", event_time - timedelta(minutes=15), 15),
            ("during", event_time, None),
            ("post", event_time + timedelta(minutes=10), None),
        ]
        for alert_type, alert_time, minutes in alert_specs:
            if alert_time <= now:
                continue
            job_id = _event_id(event, alert_time, f"{alert_type}-{minutes}")
            scheduler.add_job(
                _send_alert,
                id=job_id,
                trigger="date",
                run_date=alert_time,
                args=[event, alert_type, minutes],
                replace_existing=True,
            )
            label = f"{alert_type} ({minutes}m)" if alert_type == "pre" else alert_type
            scheduled_preview.append((alert_time, event.get("event", "Unknown event"), label))

    if config.get_heartbeat_enabled():
        schedule_heartbeat_jobs(
            scheduler,
            provider=provider,
            selected_events=stats["selected"],
            heartbeat_times_et=config.get_heartbeat_times_et(),
        )

    scheduler._usdcad_provider = provider
    scheduler._usdcad_selected_events = stats["selected"]

    total_jobs = len(scheduler.get_jobs())
    LOGGER.info(
        (
            "Scheduler startup: provider=%s fetched=%d relevant=%d "
            "after_min_importance=%d after_speech_filter=%d selected=%d jobs=%d"
        ),
        provider,
        stats["fetched"],
        stats["relevant"],
        stats["after_importance"],
        stats["after_speeches"],
        stats["selected"],
        total_jobs,
    )
    for run_time, event_name, alert_type in sorted(scheduled_preview, key=lambda x: x[0])[:5]:
        LOGGER.info(
            "Next job: %s ET | %s | %s",
            run_time.strftime("%Y-%m-%d %H:%M"),
            event_name,
            alert_type,
        )

    return scheduler
