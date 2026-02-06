from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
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


class ForexFactoryClient:
    def fetch_events_with_meta(self, *, days_ahead: int = 7) -> tuple[list[ForexFactoryEvent], dict[str, Any]]:
        # Reuse the existing ForexFactory fetch+cache logic from the repo.
        html, source_meta = calendar_ff._fetch_calendar_html_with_meta()
        if not html:
            return [], {
                "raw_fetch_ok": False,
                "raw_row_count": 0,
                "calendar_source": "unavailable",
                "calendar_source_age_minutes": None,
                **(source_meta or {}),
            }

        now_et = datetime.now(ET_TZ)
        end_et = now_et + timedelta(days=days_ahead)

        try:
            soup = BeautifulSoup(html, "lxml")
            rows = list(calendar_ff._iter_calendar_rows(soup))
        except Exception as exc:
            LOGGER.warning("ForexFactory parse failed: %s", exc)
            return [], {"raw_fetch_ok": True, "raw_row_count": 0, **(source_meta or {})}

        events: list[ForexFactoryEvent] = []
        last_date = None
        last_time = None
        for row in rows:
            date_text = calendar_ff._extract_cell_text(row, ".calendar__date")
            if date_text:
                parsed_date = calendar_ff._parse_date_text(date_text, now_et)
                if parsed_date is not None:
                    last_date = parsed_date

            time_text = calendar_ff._extract_cell_text(row, ".calendar__time")
            parsed_time = calendar_ff._parse_time_text(time_text) if time_text else None
            if time_text and parsed_time is None:
                continue
            if parsed_time is not None:
                last_time = parsed_time

            if last_date is None or last_time is None:
                continue

            currency = calendar_ff._extract_cell_text(row, ".calendar__currency").upper()
            if not currency or len(currency) != 3:
                continue

            event_name = calendar_ff._extract_cell_text(row, ".calendar__event")
            if not event_name:
                continue

            dt_et = datetime.combine(last_date, last_time, tzinfo=ET_TZ)
            if dt_et < now_et or dt_et > end_et:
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
            "raw_fetch_ok": True,
            "raw_row_count": len(rows),
            "parsed_events_count": len(events_sorted),
            **(source_meta or {}),
        }

