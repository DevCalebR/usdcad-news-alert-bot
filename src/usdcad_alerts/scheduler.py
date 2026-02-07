import hashlib
import os
import logging
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from . import bias as bias_module
from . import calendar_ff
from . import calendar_te
from . import config
from . import formatters
from .context import macro as macro_context
from .signals import macro_bias
from .health import HealthNotifier
from . import oanda
from . import rules
from .notifiers import build_notifier_from_env

LOGGER = logging.getLogger(__name__)
_startup_heartbeat_sent = False
_reaction_anchor: dict[str, float] = {}


def _build_health_notifier() -> HealthNotifier:
    return HealthNotifier(
        build_notifier_from_env(),
        state_path=config.get_health_state_path(),
        cooldown_minutes=config.get_health_cooldown_minutes(),
    )


def _health_notify(health_notifier: HealthNotifier, key: str, message: str, level: str = "ERROR") -> None:
    if not config.get_health_alerts_enabled():
        return
    try:
        health_notifier.notify_once_per_cooldown(key=key, message=message, level=level)
    except Exception as exc:
        LOGGER.warning("Health notification failed: %s", exc)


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


def _post_event_job_id(pair: str, event: dict, minutes: int) -> str:
    raw = f"{pair}|{event.get('currency')}|{event.get('name')}|{event.get('time_local_iso')}|{minutes}"
    return "fx-post-event-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _send_post_event_alert(pair: str, event_payload: dict) -> None:
    from datetime import datetime, timezone

    from fx_engine.config import thresholds as fx_thresholds
    from fx_engine.data.forexfactory_client import ForexFactoryClient
    from fx_engine.data.oanda_client import OandaClient
    from fx_engine.models.schemas import EconomicEvent
    from fx_engine.ops import dedupe as dedupe_ops
    from fx_engine.ops import post_event as post_event_ops

    notifier = build_notifier_from_env()
    now_utc = datetime.now(timezone.utc)

    try:
        event = EconomicEvent(**event_payload)
    except Exception as exc:
        LOGGER.warning("Post-event payload invalid: pair=%s err=%s", pair, exc)
        return

    dedupe_key = dedupe_ops.build_post_event_key(pair=pair, event=event)
    decision = dedupe_ops.check_dedupe(
        dedupe_key=dedupe_key,
        now_utc=now_utc,
        window_seconds=int(getattr(fx_thresholds, "POST_EVENT_DEDUPE_WINDOW_SECONDS", 604800)),
    )
    if not decision.should_send:
        return

    evaluation = post_event_ops.evaluate_post_event(
        pair=pair,
        event=event,
        ff=ForexFactoryClient(),
        oanda=OandaClient(),
    )

    if not evaluation.message:
        LOGGER.debug(
            "Post-event suppressed: pair=%s reason=%s",
            pair,
            evaluation.reason,
        )
        return

    try:
        notifier.send(evaluation.message)
        LOGGER.info("Post-event alert sent: pair=%s", pair)
        dedupe_ops.mark_sent(dedupe_key=dedupe_key, sent_at_utc=now_utc)
    except Exception as exc:
        LOGGER.warning("Post-event alert delivery failed: pair=%s err=%s", pair, exc)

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
            base_type = str(args[1])
            minutes = args[2] if len(args) >= 3 else None
            if base_type == "pre" and minutes is not None:
                alert_type = f"pre ({minutes}m)"
            else:
                alert_type = base_type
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
    heartbeat_schedule_et: str | None = None,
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
    if trigger == "startup":
        schedule_text = heartbeat_schedule_et or config.get_heartbeat_times_et()
        normalized = ", ".join(part.strip() for part in schedule_text.split(",") if part.strip())
        lines.append(f"Heartbeat schedule: {normalized} ET")
    else:
        lines.append(f"Heartbeat time: {heartbeat_time_label} ET")
    lines.append(f"Now: {now_et.strftime('%Y-%m-%d %H:%M:%S ET')}")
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
        heartbeat_schedule_et=config.get_heartbeat_times_et(),
        trigger="startup",
    )
    notifier = build_notifier_from_env()
    notifier.send(message)
    LOGGER.info(message)
    _startup_heartbeat_sent = True
    return True


def send_manual_heartbeat(scheduler: Any, trigger: str = "manual") -> None:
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
        trigger=trigger,
    )
    notifier = build_notifier_from_env()
    notifier.send(message)
    LOGGER.info(message)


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


def _reaction_key(event: dict) -> str:
    return f"{event.get('event','')}|{event.get('country','')}|{event.get('datetime_et')}"


def _send_alert(
    event: dict,
    alert_type: str,
    minutes: int | None = None,
    neighbor_events: list[dict] | None = None,
) -> None:
    health_notifier = _build_health_notifier()
    try:
        ctx = oanda.get_usdcad_context()
    except Exception as exc:
        ctx = {
            "enabled": False,
            "last_close": None,
            "prior_day_high": None,
            "prior_day_low": None,
            "atr_h1_14": None,
            "error": str(exc),
        }
        _health_notify(health_notifier, "oanda_fetch_failed", f"Exception while fetching OANDA context: {exc}")

    if ctx.get("error"):
        _health_notify(
            health_notifier,
            "oanda_fetch_failed",
            f"OANDA context unavailable: {ctx.get('error')}",
            level="WARN",
        )

    bias = bias_module.compute_pre_event_bias(event, ctx)
    tradeability = rules.evaluate_tradeability(event, ctx, neighbor_events or [])
    if not tradeability.get("tradeable"):
        bias["bias"] = "NO-TRADE"

    macro_payload = None
    if config.get_macro_context_enabled():
        try:
            macro_ctx = macro_context.compute_macro_context(health_notifier)
            if macro_ctx.get("enabled") and macro_ctx.get("drivers"):
                macro_score = macro_bias.score_macro(
                    macro_ctx.get("drivers", {}),
                    macro_ctx.get("warnings", []),
                )
                macro_payload = {
                    "enabled": True,
                    "drivers": macro_ctx.get("drivers", {}),
                    "action": macro_score.get("action"),
                    "confidence": macro_score.get("confidence", 0.0),
                    "top_drivers": macro_score.get("top_drivers", []),
                    "warnings": macro_score.get("warnings", []),
                }
        except Exception as exc:
            _health_notify(
                health_notifier,
                "macro_fetch_failed",
                f"Macro context failed: {exc}",
                level="WARN",
            )
    if alert_type == "pre":
        message = formatters.format_pre_event_alert(
            event, ctx, bias, minutes or 0, tradeability, macro=macro_payload
        )
    elif alert_type == "during":
        message = formatters.format_during_event_alert(
            event, ctx, bias, tradeability, macro=macro_payload
        )
        if ctx.get("available"):
            _reaction_anchor[_reaction_key(event)] = float(ctx.get("current_price", 0.0))
    else:
        reaction_pips = None
        if ctx.get("available"):
            anchor = _reaction_anchor.get(_reaction_key(event))
            if anchor is not None:
                reaction_pips = (float(ctx.get("current_price", 0.0)) - anchor) / 0.0001
        message = formatters.format_post_event_alert(
            event,
            ctx,
            bias,
            tradeability,
            reaction_pips=reaction_pips,
            macro=macro_payload,
        )

    notifier = build_notifier_from_env()
    try:
        notifier.send(message)
    except Exception as exc:
        _health_notify(
            health_notifier,
            "alert_delivery_failed",
            f"Notifier failed to send alert: {exc}",
            level="WARN",
        )
        LOGGER.warning("Alert delivery failed: %s", exc)
    LOGGER.info(message)


def _fetch_events(provider: str, health_notifier: HealthNotifier) -> tuple[list[dict], dict]:
    if provider == "tradingeconomics":
        events = calendar_te.fetch_events_us_ca(days_ahead=14)
        return events, {
            "raw_fetch_ok": True,
            "raw_row_count": len(events),
            "calendar_source": "live",
            "calendar_source_age_minutes": 0,
        }

    events, meta = calendar_ff.fetch_events_usdcad_ff_with_meta(
        days_ahead=14,
        health_notifier=health_notifier,
    )
    return events, meta


def fetch_events_with_health(provider: str, health_notifier: HealthNotifier) -> tuple[list[dict], dict]:
    try:
        return _fetch_events(provider, health_notifier)
    except Exception as exc:
        _health_notify(health_notifier, "calendar_fetch_failed", f"Calendar fetch failed: {exc}")
        return [], {
            "raw_fetch_ok": False,
            "raw_row_count": 0,
            "calendar_source": "unavailable",
            "calendar_source_age_minutes": None,
        }


def _daily_summary_job_id() -> str:
    return "daily-health-summary"


def _parse_daily_summary_time(value: str) -> tuple[int, int]:
    token = str(value or "").strip()
    try:
        hour_str, minute_str = token.split(":", 1)
        hour = int(hour_str)
        minute = int(minute_str)
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour, minute
    except Exception:
        pass
    return 18, 30


def _calendar_audit(
    provider: str, health_notifier: HealthNotifier
) -> dict[str, int | str]:
    lookahead_days = config.get_calendar_audit_lookahead_days()
    importance_min = config.get_calendar_audit_importance_min()
    min_events = config.get_calendar_audit_min_events()
    events, meta = fetch_events_with_health(provider, health_notifier)
    tz = ZoneInfo(config.TIMEZONE)
    now = datetime.now(tz)
    cutoff = now + timedelta(days=lookahead_days)
    count = 0
    for event in events:
        dt = event.get("datetime_et")
        if not isinstance(dt, datetime):
            continue
        dt_local = dt.astimezone(tz)
        if dt_local < now or dt_local > cutoff:
            continue
        if int(event.get("importance", 0) or 0) >= importance_min:
            count += 1
    source = str((meta or {}).get("calendar_source") or "unavailable")
    return {
        "count": count,
        "source": source,
        "lookahead_days": lookahead_days,
        "importance_min": importance_min,
        "min_events": min_events,
    }


def _send_daily_health_summary(
    scheduler: Any, provider: str, selected_events: int, calendar_source_line: str
) -> None:
    tz = ZoneInfo(config.TIMEZONE)
    health_notifier = _build_health_notifier()
    counts = health_notifier.recent_counts_by_key(hours=24)
    counts_text = (
        ", ".join(f"{k}:{v}" for k, v in sorted(counts.items()))
        if counts
        else "none"
    )
    next_alert = _next_alert_details(scheduler, tz)
    if next_alert is None:
        next_alert_text = "none scheduled"
    else:
        when_text, event_name, alert_type = next_alert
        next_alert_text = f"{when_text} ET | {event_name} | {alert_type}"
    audit = _calendar_audit(provider, health_notifier)
    audit_count = int(audit["count"])
    audit_importance = int(audit["importance_min"])
    audit_days = int(audit["lookahead_days"])
    audit_source = str(audit["source"])
    audit_min_events = int(audit["min_events"])
    audit_line = (
        "Calendar audit: "
        f"{audit_count} events (>=imp{audit_importance}) "
        f"in next {audit_days}d (source={audit_source})"
    )
    if audit_count < audit_min_events:
        audit_line = f"{audit_line} LOW"
        if config.get_calendar_audit_enabled():
            _health_notify(
                health_notifier,
                "calendar_audit_low_events",
                (
                    "Calendar audit low events: "
                    f"source={audit_source}, count={audit_count}, "
                    f"lookahead_days={audit_days}, importance_min={audit_importance}."
                ),
                level="WARN",
            )
    msg = (
        "⚠️ USD/CAD Bot Health Daily Summary\n"
        f"Provider: {provider}\n"
        f"{calendar_source_line}\n"
        f"{audit_line}\n"
        f"Events scheduled: {selected_events}\n"
        f"Jobs active: {len(scheduler.get_jobs())}\n"
        f"Last 24h health alerts: {counts_text}\n"
        f"Next alert: {next_alert_text}"
    )
    try:
        build_notifier_from_env().send(msg)
    except Exception as exc:
        LOGGER.warning("Daily health summary delivery failed: %s", exc)
    LOGGER.info(msg)


def schedule_daily_health_summary(
    scheduler: Any, *, provider: str, selected_events: int, calendar_source_line: str
) -> str | None:
    if not config.get_daily_health_summary_enabled():
        return None
    hour, minute = _parse_daily_summary_time(config.get_daily_health_summary_time_et())
    job_id = _daily_summary_job_id()
    scheduler.add_job(
        _send_daily_health_summary,
        id=job_id,
        trigger="cron",
        hour=hour,
        minute=minute,
        args=[scheduler, provider, selected_events, calendar_source_line],
        replace_existing=True,
    )
    LOGGER.info("Scheduled daily health summary at %02d:%02d ET", hour, minute)
    return job_id


def check_no_events_next_24h(
    ranked_events: list[dict],
    *,
    now: datetime,
    tz: ZoneInfo,
    provider: str,
    stats: dict,
    health_notifier: HealthNotifier,
) -> None:
    next_24h_cutoff = now + timedelta(hours=24)
    next_24h_count = sum(
        1 for event in ranked_events if now <= event["datetime_et"].astimezone(tz) <= next_24h_cutoff
    )
    if next_24h_count == 0:
        _health_notify(
            health_notifier,
            "no_events_next_24h",
            (
                "No events in next 24h after filters: "
                f"provider={provider}, fetched={stats['fetched']}, relevant={stats['relevant']}, "
                f"after_importance={stats['after_importance']}, after_speech={stats['after_speeches']}, "
                f"selected={stats['selected']}."
            ),
            level="WARN",
        )


def schedule_events() -> Any:
    from apscheduler.schedulers.background import BackgroundScheduler

    config.require_calendar_keys()
    tz = ZoneInfo(config.TIMEZONE)
    scheduler = BackgroundScheduler(timezone=tz)
    health_notifier = _build_health_notifier()

    provider = config.get_calendar_provider()
    events, meta = fetch_events_with_health(provider, health_notifier)

    min_importance = config.get_min_importance()
    max_events = config.get_max_events()
    exclude_speeches = config.get_exclude_speeches()
    ranked, stats = apply_event_filters(
        events,
        min_importance=min_importance,
        max_events=max_events,
        exclude_speeches=exclude_speeches,
    )
    calendar_source_line = formatters.format_calendar_source_line(provider, meta)
    for event in ranked:
        event["calendar_source_line"] = calendar_source_line
    if stats["relevant"] == 0:
        _health_notify(
            health_notifier,
            "calendar_no_events",
            f"No relevant US/CAD events found from provider {provider}.",
            level="WARN",
        )
    now = datetime.now(tz)
    check_no_events_next_24h(
        ranked,
        now=now,
        tz=tz,
        provider=provider,
        stats=stats,
        health_notifier=health_notifier,
    )
    _mark_conflicts(ranked)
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
                args=[event, alert_type, minutes, ranked],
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
    schedule_daily_health_summary(
        scheduler,
        provider=provider,
        selected_events=stats["selected"],
        calendar_source_line=calendar_source_line,
    )

    scheduler._usdcad_provider = provider
    scheduler._usdcad_selected_events = stats["selected"]

    total_jobs = len(scheduler.get_jobs())
    if stats["selected"] == 0 or total_jobs == 0:
        _health_notify(
            health_notifier,
            "scheduler_no_jobs",
            f"Scheduler has no actionable jobs (selected={stats['selected']}, jobs={total_jobs}).",
        )
    elif total_jobs < 4:
        _health_notify(
            health_notifier,
            "scheduler_low_jobs",
            f"Scheduler active jobs unexpectedly low: {total_jobs}.",
            level="WARN",
        )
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

    _schedule_fx_engine(scheduler)

    return scheduler


def _schedule_fx_engine(scheduler: Any) -> None:
    # Runs the deterministic, explainable multi-pair FX engine on an interval.
    try:
        from fx_engine.config import thresholds as fx_thresholds
    except Exception as exc:
        LOGGER.warning("FX engine thresholds unavailable; skipping engine schedule: %s", exc)
        return

    def _job() -> None:
        from datetime import datetime, timezone

        from fx_engine.runners.engine_run import run_engine_once
        from fx_engine.ops import dedupe as dedupe_ops
        from fx_engine.ops import health as health_ops

        results = run_engine_once()
        notifier = build_notifier_from_env()
        now_utc = datetime.now(timezone.utc)
        tz_name = os.getenv("TIMEZONE", "America/New_York")
        now_local = now_utc.astimezone(ZoneInfo(tz_name))
        date_label = now_local.strftime("%Y-%m-%d")
        dedupe_suppressed_pairs: set[str] = set()

        for result in results:
            if result.decision.should_alert and result.decision.telegram_message:
                dedupe_key = dedupe_ops.dedupe_key_from_result(result)
                if dedupe_key is not None:
                    window_seconds = dedupe_ops.window_seconds_for_pair(result.pair)
                    decision = dedupe_ops.check_dedupe(
                        dedupe_key=dedupe_key,
                        now_utc=now_utc,
                        window_seconds=window_seconds,
                    )
                    if not decision.should_send:
                        age_min = (decision.age_seconds or 0) / 60.0
                        LOGGER.debug(
                            "FX engine suppressed: pair=%s reason=dedupe_already_sent age_min=%.1f window_min=%.1f",
                            result.pair,
                            age_min,
                            float(window_seconds) / 60.0,
                        )
                        dedupe_suppressed_pairs.add(result.pair)
                        continue

                try:
                    notifier.send(result.decision.telegram_message)
                    LOGGER.info("FX engine alert sent: pair=%s", result.pair)
                    if dedupe_key is not None:
                        dedupe_ops.mark_sent(dedupe_key=dedupe_key, sent_at_utc=now_utc)
                except Exception as exc:
                    LOGGER.warning("FX engine alert delivery failed: pair=%s err=%s", result.pair, exc)
            else:
                LOGGER.debug(
                    "FX engine suppressed: pair=%s reasons=%s",
                    result.pair,
                    ",".join(result.decision.reasons or []),
                )

        for result in results:
            if result.decision.should_daily_outlook and result.decision.daily_outlook_message:
                dedupe_key = dedupe_ops.build_daily_outlook_key(pair=result.pair, date_label=date_label)
                window_seconds = int(getattr(fx_thresholds, "DAILY_OUTLOOK_DEDUPE_WINDOW_SECONDS", 86400))
                decision = dedupe_ops.check_dedupe(
                    dedupe_key=dedupe_key,
                    now_utc=now_utc,
                    window_seconds=window_seconds,
                )
                if not decision.should_send:
                    continue
                try:
                    notifier.send(result.decision.daily_outlook_message)
                    LOGGER.info("FX daily outlook sent: pair=%s", result.pair)
                    dedupe_ops.mark_sent(dedupe_key=dedupe_key, sent_at_utc=now_utc)
                except Exception as exc:
                    LOGGER.warning("FX daily outlook delivery failed: pair=%s err=%s", result.pair, exc)

        if bool(getattr(fx_thresholds, "POST_EVENT_ENABLED", True)):
            offsets = list(getattr(fx_thresholds, "POST_EVENT_RECHECK_MINUTES", [2, 20]))
            for result in results:
                event = result.catalyst.daily_outlook_event
                if event is None or event.impact not in {"high", "medium"}:
                    continue
                try:
                    from fx_engine.ops import post_event as post_event_ops
                    post_event_ops.write_event_snapshot(pair=result.pair, event=event)
                except Exception as exc:
                    LOGGER.debug("Post-event snapshot write failed: pair=%s err=%s", result.pair, exc)
                try:
                    event_time = datetime.fromisoformat(event.time_local_iso)
                except Exception:
                    continue
                if event_time.tzinfo is None:
                    event_time = event_time.replace(tzinfo=ZoneInfo("America/New_York"))
                event_time_utc = event_time.astimezone(timezone.utc)
                minutes_list = list(offsets)
                if event.impact == "high":
                    extra = getattr(fx_thresholds, "POST_EVENT_HIGH_RECHECK_MINUTES", None)
                    if extra is not None:
                        minutes_list.append(int(extra))
                for minutes in sorted(set(int(m) for m in minutes_list if m is not None)):
                    run_time = event_time_utc + timedelta(minutes=int(minutes))
                    if run_time <= now_utc:
                        continue
                    job_id = _post_event_job_id(result.pair, event.model_dump(), int(minutes))
                    scheduler.add_job(
                        _send_post_event_alert,
                        id=job_id,
                        trigger="date",
                        run_date=run_time,
                        args=[result.pair, event.model_dump()],
                        replace_existing=True,
                    )

        # Update engine operational health.
        try:
            state = health_ops.load_health_state(now_utc=now_utc)
            state = health_ops.update_health_for_run(
                state=state,
                results=results,
                now_utc=now_utc,
                dedupe_suppressed_pairs=dedupe_suppressed_pairs,
                suppression_window_runs=fx_thresholds.HEALTH_SUPPRESSION_WINDOW_RUNS,
            )

            # Degraded source warnings (rate-limited).
            for src in ("oanda", "forexfactory", "fred"):
                warn_decision = health_ops.degraded_warning_due(
                    state=state,
                    source=src,
                    now_utc=now_utc,
                    fail_consecutive_threshold=fx_thresholds.HEALTH_FAIL_CONSECUTIVE_THRESHOLD,
                    cooldown_seconds=fx_thresholds.HEALTH_WARN_COOLDOWN_SECONDS,
                )
                if warn_decision.should_send and warn_decision.message:
                    try:
                        notifier.send(warn_decision.message)
                        health_ops.mark_warning_sent(state=state, source=src, now_utc=now_utc)
                        LOGGER.info("FX engine health warning sent: source=%s", src)
                    except Exception as exc:
                        LOGGER.warning("FX engine health warning delivery failed: source=%s err=%s", src, exc)

            health_ops.save_health_state(state)
        except Exception as exc:
            LOGGER.warning("FX engine health update failed: %s", exc)

    scheduler.add_job(
        _job,
        id="fx-engine-interval",
        trigger="interval",
        minutes=int(getattr(fx_thresholds, "ENGINE_INTERVAL_MINUTES", 5)),
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    LOGGER.info("Scheduled FX engine interval job (every %sm).", fx_thresholds.ENGINE_INTERVAL_MINUTES)

    def _daily_summary_job() -> None:
        from datetime import datetime, timezone
        from zoneinfo import ZoneInfo

        from fx_engine.ops import health as health_ops

        notifier = build_notifier_from_env()
        now_local = datetime.now(ZoneInfo(config.TIMEZONE))
        now_utc = datetime.now(timezone.utc)
        try:
            state = health_ops.load_health_state(now_utc=now_utc)
            if not health_ops.should_send_daily_summary(
                state=state,
                now_local=now_local,
                summary_hour=fx_thresholds.HEALTH_SUMMARY_HOUR_LOCAL,
                summary_minute=fx_thresholds.HEALTH_SUMMARY_MINUTE_LOCAL,
            ):
                return
            msg = health_ops.build_daily_summary_message(state=state, now_local=now_local)
            notifier.send(msg)
            health_ops.mark_daily_summary_sent(state=state, now_local=now_local, now_utc=now_utc)
            health_ops.save_health_state(state)
            LOGGER.info("FX engine daily health summary sent.")
        except Exception as exc:
            LOGGER.warning("FX engine daily health summary failed: %s", exc)

    scheduler.add_job(
        _daily_summary_job,
        id="fx-engine-health-summary",
        trigger="cron",
        hour=int(fx_thresholds.HEALTH_SUMMARY_HOUR_LOCAL),
        minute=int(fx_thresholds.HEALTH_SUMMARY_MINUTE_LOCAL),
        replace_existing=True,
    )
    LOGGER.info(
        "Scheduled FX engine daily health summary at %02d:%02d local.",
        int(fx_thresholds.HEALTH_SUMMARY_HOUR_LOCAL),
        int(fx_thresholds.HEALTH_SUMMARY_MINUTE_LOCAL),
    )
