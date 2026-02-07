from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from usdcad_alerts import calendar_ff

LOGGER = logging.getLogger(__name__)
ET_TZ = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class ForexFactoryEvent:
    name: str
    currency: str
    importance: int  # 1..3
    datetime_et: datetime
    forecast: float | None
    previous: float | None
    actual: float | None


def parse_forexfactory_events(
    html: str,
    *,
    now_et: datetime | None = None,
    days_ahead: int = 7,
    include_all_day: bool = False,
    filter_by_window: bool = True,
) -> tuple[list[ForexFactoryEvent], dict[str, Any]]:
    if not html:
        return [], {
            "raw_row_count": 0,
            "parsed_events_count": 0,
            "time_parse_fail_count": 0,
            "parse_error": "empty_html",
        }

    if now_et is None:
        now_et = datetime.now(ET_TZ)
    end_et = now_et + timedelta(days=days_ahead)

    try:
        soup = BeautifulSoup(html, "lxml")
        rows = list(calendar_ff._iter_calendar_rows(soup))
    except Exception as exc:
        return [], {
            "raw_row_count": 0,
            "parsed_events_count": 0,
            "time_parse_fail_count": 0,
            "parse_error": str(exc),
        }

    events: list[ForexFactoryEvent] = []
    last_date = None
    last_time = None
    time_parse_fail_count = 0

    for row in rows:
        date_text = calendar_ff._extract_cell_text(row, ".calendar__date")
        if date_text:
            parsed_date = calendar_ff._parse_date_text(date_text, now_et)
            if parsed_date is not None:
                last_date = parsed_date

        time_text = calendar_ff._extract_cell_text(row, ".calendar__time")
        parsed_time = calendar_ff._parse_time_text(time_text) if time_text else None
        placeholder_time = False
        if time_text and parsed_time is None:
            time_parse_fail_count += 1
            if include_all_day and last_date is not None:
                parsed_time = time(12, 0)
                placeholder_time = True
            else:
                continue
        if parsed_time is not None and not placeholder_time:
            last_time = parsed_time

        current_time = parsed_time if parsed_time is not None else last_time
        if last_date is None or current_time is None:
            continue

        currency = calendar_ff._extract_cell_text(row, ".calendar__currency").upper()
        if not currency or len(currency) != 3:
            continue

        event_name = calendar_ff._extract_cell_text(row, ".calendar__event")
        if not event_name:
            continue

        dt_et = datetime.combine(last_date, current_time, tzinfo=ET_TZ)
        if filter_by_window and (dt_et < now_et or dt_et > end_et):
            continue

        importance = calendar_ff._parse_importance(row)
        events.append(
            ForexFactoryEvent(
                name=event_name,
                currency=currency,
                importance=int(importance),
                datetime_et=dt_et,
                forecast=calendar_ff.parse_number(calendar_ff._extract_cell_text(row, ".calendar__forecast")),
                previous=calendar_ff.parse_number(calendar_ff._extract_cell_text(row, ".calendar__previous")),
                actual=calendar_ff.parse_number(calendar_ff._extract_cell_text(row, ".calendar__actual")),
            )
        )

    events_sorted = sorted(events, key=lambda e: e.datetime_et)
    return events_sorted, {
        "raw_row_count": len(rows),
        "parsed_events_count": len(events_sorted),
        "time_parse_fail_count": time_parse_fail_count,
    }


class ForexFactoryClient:
    def fetch_events_with_meta(
        self,
        *,
        days_ahead: int = 7,
        force_live: bool = False,
        include_past: bool = False,
    ) -> tuple[list[ForexFactoryEvent], dict[str, Any]]:
        # Reuse the existing ForexFactory fetch+cache logic from the repo.
        html, source_meta = calendar_ff._fetch_calendar_html_with_meta(force_live=force_live)
        if not html:
            return [], {
                "raw_fetch_ok": False,
                "raw_row_count": 0,
                "calendar_source": "unavailable",
                "calendar_source_age_minutes": None,
                **(source_meta or {}),
            }

        now_et = datetime.now(ET_TZ)
        events_sorted, parse_meta = parse_forexfactory_events(
            html,
            now_et=now_et,
            days_ahead=days_ahead,
            include_all_day=False,
            filter_by_window=not include_past,
        )
        if parse_meta.get("parse_error"):
            LOGGER.warning("ForexFactory parse failed: %s", parse_meta.get("parse_error"))
            return [], {"raw_fetch_ok": True, "raw_row_count": 0, **parse_meta, **(source_meta or {})}

        return events_sorted, {
            "raw_fetch_ok": True,
            **parse_meta,
            **(source_meta or {}),
        }

    def fetch_events_multiweek_with_meta(
        self,
        *,
        weeks: tuple[str, ...] | list[str] | None = None,
        include_past: bool = True,
        force_live: bool = False,
    ) -> tuple[list[ForexFactoryEvent], dict[str, Any]]:
        weeks = tuple(weeks or ("this", "next", "previous"))
        all_events: list[ForexFactoryEvent] = []
        sources: list[dict[str, Any]] = []

        for week in weeks:
            html, source_meta = calendar_ff._fetch_calendar_html_week_with_meta(
                week=week,
                force_live=force_live,
            )
            sources.append(
                {
                    "week": week,
                    "calendar_source": source_meta.get("calendar_source"),
                    "calendar_source_age_minutes": source_meta.get("calendar_source_age_minutes"),
                    "live_http_status": source_meta.get("live_http_status"),
                    "live_final_url": source_meta.get("live_final_url"),
                }
            )
            if not html:
                continue
            now_et = datetime.now(ET_TZ)
            events_sorted, parse_meta = parse_forexfactory_events(
                html,
                now_et=now_et,
                days_ahead=7,
                include_all_day=True,
                filter_by_window=not include_past,
            )
            if parse_meta.get("parse_error"):
                LOGGER.warning("ForexFactory parse failed (week=%s): %s", week, parse_meta.get("parse_error"))
                continue
            all_events.extend(events_sorted)

        unique: dict[tuple, ForexFactoryEvent] = {}
        for event in all_events:
            key = (
                event.name,
                event.currency,
                event.datetime_et,
                int(event.importance or 0),
            )
            if key not in unique:
                unique[key] = event
        merged = sorted(unique.values(), key=lambda e: e.datetime_et)

        return merged, {
            "calendar_weeks_loaded": list(weeks),
            "calendar_sources": sources,
            "raw_fetch_ok": True,
            "raw_row_count": None,
            "parsed_events_count": len(merged),
        }
