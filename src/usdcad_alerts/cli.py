import argparse
import time

from . import bias, calendar_ff, calendar_te, config, formatters, scheduler as scheduler_module
from .notifiers import build_notifier_from_env
from .logging_utils import setup_logging


def _setup_logging() -> None:
    setup_logging()


def list_events() -> None:
    config.require_calendar_keys()
    provider = config.get_calendar_provider()
    if provider == "tradingeconomics":
        events = calendar_te.fetch_events_us_ca(days_ahead=14)
        meta = {"calendar_source": "live", "calendar_source_age_minutes": 0}
    else:
        events, meta = calendar_ff.fetch_events_usdcad_ff_with_meta(days_ahead=14)
    print(formatters.format_calendar_source_line(provider, meta))
    selected, _ = scheduler_module.apply_event_filters(
        events,
        min_importance=config.get_min_importance(),
        max_events=config.get_max_events(),
        exclude_speeches=config.get_exclude_speeches(),
    )
    for event in selected:
        weight = bias.event_weight(event)
        print(formatters.format_event_line(event, weight))


def test_notify() -> None:
    notifier = build_notifier_from_env()
    notifier.send("USD/CAD alert bot test notification (plain text).")


def run() -> None:
    _setup_logging()
    config.require_calendar_keys()
    sched = scheduler_module.schedule_events()
    sched.start()
    scheduler_module.send_startup_heartbeat_if_enabled(sched)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        sched.shutdown(wait=False)


def main() -> None:
    parser = argparse.ArgumentParser(prog="usdcad_alerts")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("list-events", help="List upcoming USD/CAD-relevant events")
    subparsers.add_parser("test-notify", help="Send a test notification")
    subparsers.add_parser("heartbeat", help="Send an immediate heartbeat without waiting for schedule")
    subparsers.add_parser("run", help="Run the alert scheduler")

    args = parser.parse_args()
    if args.command == "list-events":
        list_events()
    elif args.command == "test-notify":
        test_notify()
    elif args.command == "heartbeat":
        _setup_logging()
        config.require_calendar_keys()
        sched = scheduler_module.schedule_events()
        scheduler_module.send_manual_heartbeat(sched)
    else:
        run()
