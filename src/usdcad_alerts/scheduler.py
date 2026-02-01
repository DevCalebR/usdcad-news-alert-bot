import hashlib
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler

from . import bias as bias_module
from . import calendar_ff
from . import calendar_te
from . import config
from . import formatters
from . import oanda
from .notifiers import build_notifier_from_env

LOGGER = logging.getLogger(__name__)


def _event_id(event: dict, alert_time: datetime, alert_type: str) -> str:
    raw = f"{event.get('country')}|{event.get('event')}|{event.get('datetime_et')}|{alert_type}|{alert_time.isoformat()}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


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


def schedule_events() -> BackgroundScheduler:
    config.require_calendar_keys()
    tz = ZoneInfo(config.TIMEZONE)
    scheduler = BackgroundScheduler(timezone=tz)

    provider = config.get_calendar_provider()
    if provider == "tradingeconomics":
        events = calendar_te.fetch_events_us_ca(days_ahead=14)
    else:
        events = calendar_ff.fetch_events_usdcad_ff(days_ahead=14)
    relevant = [e for e in events if bias_module.is_usdcad_relevant(e)]
    _mark_conflicts(relevant)

    top_n = 20
    ranked = sorted(relevant, key=lambda e: bias_module.event_weight(e), reverse=True)[:top_n]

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

    total_jobs = len(scheduled_preview)
    LOGGER.info(
        "Scheduler startup: provider=%s fetched=%d relevant=%d selected=%d jobs=%d",
        provider,
        len(events),
        len(relevant),
        len(ranked),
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
