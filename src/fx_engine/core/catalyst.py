from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re
from zoneinfo import ZoneInfo

from fx_engine.config import pairs as pairs_config
from fx_engine.config import thresholds
from fx_engine.data.forexfactory_client import ForexFactoryClient, ForexFactoryEvent
from fx_engine.models.schemas import (
    CalendarFetchEventPreview,
    CalendarFetchMeta,
    CatalystState,
    EconomicEvent,
    EventImpact,
    RegimeState,
)

LOGGER = logging.getLogger(__name__)
ET_TZ = ZoneInfo("America/New_York")


_IMPORTANCE_TO_IMPACT: dict[int, EventImpact] = {3: "high", 2: "medium", 1: "low"}


@dataclass(frozen=True)
class SelectedEvent:
    event: ForexFactoryEvent
    impact: EventImpact


def _impact_from_importance(importance: int) -> EventImpact:
    return _IMPORTANCE_TO_IMPACT.get(int(importance or 0), "low")


def _merge_warnings(base: list[str], extra: list[str]) -> list[str]:
    if not extra:
        return base
    seen = set(base)
    for item in extra:
        if item not in seen:
            base.append(item)
            seen.add(item)
    return base


def _validate_timezone(value: str | None) -> str | None:
    if not value:
        return None
    try:
        ZoneInfo(str(value))
    except Exception:
        return None
    return str(value)


def _build_calendar_fetch(
    *,
    meta: dict,
    events: list[ForexFactoryEvent],
    now_et: datetime,
    lookahead_hours: int,
) -> tuple[CalendarFetchMeta | None, list[str]]:
    if not isinstance(meta, dict):
        return None, []
    source = str(meta.get("calendar_source") or "").strip().lower()
    if not source or source == "unavailable":
        return None, []

    raw_url = meta.get("fetch_url") or meta.get("live_final_url")
    fetch_url = str(raw_url) if raw_url else None
    fetched_at_utc = str(meta.get("fetched_at_utc") or "") or None
    raw_timezone = meta.get("page_reported_timezone") if "page_reported_timezone" in meta else None
    page_reported_timezone = _validate_timezone(raw_timezone)
    printed_at_text = meta.get("printed_at_text") if "printed_at_text" in meta else None
    calendar_html_hash = meta.get("calendar_html_hash") if "calendar_html_hash" in meta else None
    printed_at_utc: str | None = None
    warnings: list[str] = []

    cutoff = now_et + timedelta(hours=lookahead_hours)
    window_events: list[ForexFactoryEvent] = []
    for event in events:
        if event.datetime_et is None:
            continue
        if now_et <= event.datetime_et <= cutoff:
            window_events.append(event)
    window_events.sort(key=lambda e: e.datetime_et)

    preview: list[CalendarFetchEventPreview] = []
    for event in window_events[:5]:
        preview.append(
            CalendarFetchEventPreview(
                name=event.name,
                currency=event.currency,
                impact=_impact_from_importance(event.importance),
                time_local_iso=event.datetime_et.isoformat(),
            )
        )

    tz_for_printed = page_reported_timezone
    if not tz_for_printed:
        tz_for_printed = _validate_timezone(os.getenv("TIMEZONE", "America/New_York"))
        if tz_for_printed:
            warnings.append("calendar_timezone_fallback_to_env")

    if printed_at_text and tz_for_printed:
        printed_at_utc = _parse_printed_at_utc(
            printed_at_text=printed_at_text,
            page_reported_timezone=str(tz_for_printed),
        )

    calendar_fetch = CalendarFetchMeta(
        fetch_url=fetch_url,
        fetched_at_utc=fetched_at_utc,
        page_reported_timezone=page_reported_timezone,
        printed_at_text=printed_at_text,
        printed_at_utc=printed_at_utc,
        raw_event_count_in_window=len(window_events),
        top_events_preview=preview,
        calendar_html_hash=str(calendar_html_hash) if calendar_html_hash else None,
    )

    if "page_reported_timezone" in meta and not page_reported_timezone:
        warnings.append("calendar_timezone_unparsed")
    if printed_at_text and (printed_at_utc is None):
        warnings.append("printed_time_unparsed_or_ambiguous")
    if printed_at_utc and fetched_at_utc:
        try:
            def _normalize_iso(value: str) -> str:
                text = str(value).strip()
                if text.endswith("Z"):
                    return text[:-1] + "+00:00"
                return text

            printed_dt = datetime.fromisoformat(_normalize_iso(str(printed_at_utc)))
            fetched_dt = datetime.fromisoformat(_normalize_iso(str(fetched_at_utc)))
            if printed_dt.tzinfo is None:
                printed_dt = printed_dt.replace(tzinfo=timezone.utc)
            if fetched_dt.tzinfo is None:
                fetched_dt = fetched_dt.replace(tzinfo=timezone.utc)
            delta_min = abs((fetched_dt - printed_dt).total_seconds()) / 60.0
            if delta_min > 30:
                warnings.append("calendar_printed_time_mismatch")
        except Exception:
            warnings.append("calendar_time_delta_unparseable")
            LOGGER.debug("Calendar printed/fetched delta parse failed.", exc_info=True)

    return calendar_fetch, warnings


def _parse_printed_at_utc(*, printed_at_text: str, page_reported_timezone: str) -> str | None:
    if not printed_at_text or not page_reported_timezone:
        return None
    try:
        tz = ZoneInfo(page_reported_timezone)
    except Exception:
        return None

    text = str(printed_at_text).strip()
    if not text:
        return None
    if text.lower().startswith("printed"):
        text = text[len("printed") :].strip()
    text = text.replace(",", " ")
    text = re.sub(r"\s+", " ", text)

    match = re.search(
        r"(?P<month>[A-Za-z]{3,9})\s+(?P<day>\d{1,2})(?:,\s*)?\s+(?P<year>\d{4})"
        r"(?:\s+at)?\s+(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*(?P<ampm>[AaPp][Mm])",
        text,
    )
    if not match:
        return None

    month_text = match.group("month")
    month_num = None
    for fmt in ("%b", "%B"):
        try:
            month_num = datetime.strptime(month_text, fmt).month
            break
        except ValueError:
            continue
    if month_num is None:
        return None

    try:
        day = int(match.group("day"))
        year = int(match.group("year"))
        hour = int(match.group("hour"))
        minute = int(match.group("minute") or 0)
    except Exception:
        return None

    ampm = match.group("ampm").lower()
    if hour < 1 or hour > 12:
        return None
    if ampm == "pm" and hour != 12:
        hour += 12
    if ampm == "am" and hour == 12:
        hour = 0

    try:
        dt_local = datetime(year, month_num, day, hour, minute, tzinfo=tz)
    except Exception:
        return None

    return dt_local.astimezone(timezone.utc).isoformat()


def _select_next_relevant_event(
    events: list[ForexFactoryEvent],
    *,
    base_currency: str,
    quote_currency: str,
    lookahead_hours: int,
    now_et: datetime,
) -> SelectedEvent | None:
    cutoff = now_et + timedelta(hours=lookahead_hours)
    relevant = [
        e
        for e in events
        if e.currency in {base_currency, quote_currency}
        and now_et <= e.datetime_et <= cutoff
    ]
    if not relevant:
        return None

    def sort_key(e: ForexFactoryEvent) -> tuple[int, datetime]:
        # Prefer highest impact, then soonest.
        return (-int(e.importance or 0), e.datetime_et)

    best = sorted(relevant, key=sort_key)[0]
    return SelectedEvent(event=best, impact=_impact_from_importance(best.importance))


def _select_next_preferred_impact_event(
    events: list[ForexFactoryEvent],
    *,
    base_currency: str,
    quote_currency: str,
    lookahead_hours: int,
    now_et: datetime,
) -> SelectedEvent | None:
    cutoff = now_et + timedelta(hours=lookahead_hours)
    relevant = [
        e
        for e in events
        if e.currency in {base_currency, quote_currency}
        and now_et <= e.datetime_et <= cutoff
    ]
    if not relevant:
        return None

    preferred_impacts = {"high", "medium"}
    preferred = [e for e in relevant if _impact_from_importance(e.importance) in preferred_impacts]
    pool = preferred if preferred else relevant
    best = sorted(pool, key=lambda e: e.datetime_et)[0]
    return SelectedEvent(event=best, impact=_impact_from_importance(best.importance))


def _select_best_relevance_event(
    events: list[ForexFactoryEvent],
    *,
    base_currency: str,
    quote_currency: str,
    lookahead_hours: int,
    now_et: datetime,
    regime: RegimeState,
    pair_cfg: pairs_config.PairConfig,
) -> tuple[SelectedEvent, float] | None:
    cutoff = now_et + timedelta(hours=lookahead_hours)
    best: SelectedEvent | None = None
    best_score: float | None = None
    best_rank: int | None = None
    impact_rank = {"high": 3, "medium": 2, "low": 1}

    for event in events:
        if event.currency not in {base_currency, quote_currency}:
            continue
        if event.datetime_et is None:
            continue
        if not (now_et <= event.datetime_et <= cutoff):
            continue

        impact = _impact_from_importance(event.importance)
        rank = impact_rank.get(impact, 0)
        score = score_relevance(
            event=event,
            impact=impact,
            regime=regime,
            base_currency=base_currency,
            quote_currency=quote_currency,
            pair_cfg=pair_cfg,
        )

        if best is None:
            best = SelectedEvent(event=event, impact=impact)
            best_score = float(score)
            best_rank = rank
            continue

        if rank > (best_rank or 0):
            best = SelectedEvent(event=event, impact=impact)
            best_score = float(score)
            best_rank = rank
            continue

        if rank == best_rank:
            if score > (best_score or 0.0):
                best = SelectedEvent(event=event, impact=impact)
                best_score = float(score)
                best_rank = rank
                continue
            if score == best_score and event.datetime_et < best.event.datetime_et:
                best = SelectedEvent(event=event, impact=impact)
                best_score = float(score)
                best_rank = rank

    if best is None or best_score is None:
        return None

    return best, float(best_score)


def _select_next_medium_high_event(
    events: list[ForexFactoryEvent],
    *,
    base_currency: str,
    quote_currency: str,
    lookahead_days: int,
    now_et: datetime,
) -> SelectedEvent | None:
    cutoff = now_et + timedelta(days=lookahead_days)
    relevant = [
        e
        for e in events
        if e.currency in {base_currency, quote_currency}
        and now_et <= e.datetime_et <= cutoff
        and _impact_from_importance(e.importance) in {"high", "medium"}
    ]
    if not relevant:
        return None
    best = sorted(relevant, key=lambda e: e.datetime_et)[0]
    return SelectedEvent(event=best, impact=_impact_from_importance(best.importance))


def _keyword_match_boost(
    *,
    event_name: str,
    currency: str,
    pair_cfg: pairs_config.PairConfig,
) -> float:
    keywords = list(pairs_config.CURRENCY_EVENT_KEYWORDS.get(currency, []))
    extra = (pair_cfg.extra_event_keywords or {}).get(currency, [])
    keywords.extend(list(extra or []))
    hay = (event_name or "").lower()
    boost = 0.0
    for kw in keywords:
        if kw and str(kw).lower() in hay:
            boost += thresholds.KEYWORD_BOOST
    return min(boost, 0.30)


def score_relevance(
    *,
    event: ForexFactoryEvent,
    impact: EventImpact,
    regime: RegimeState,
    base_currency: str,
    quote_currency: str,
    pair_cfg: pairs_config.PairConfig,
) -> float:
    base = float(thresholds.IMPACT_BASE_SCORES.get(impact, 0.0))
    base += _keyword_match_boost(event_name=event.name, currency=event.currency, pair_cfg=pair_cfg)

    if regime.regime == "base_dominant" and event.currency == base_currency:
        base += thresholds.REGIME_ALIGNMENT_BOOST
    elif regime.regime == "quote_dominant" and event.currency == quote_currency:
        base += thresholds.REGIME_ALIGNMENT_BOOST

    if regime.regime == "Neutral_transition":
        base = min(base, thresholds.NEUTRAL_REGIME_RELEVANCE_CAP)

    return max(0.0, min(1.0, base))


def blackout_window_minutes(impact: EventImpact) -> tuple[int, int]:
    pre, post = thresholds.BLACKOUT_WINDOWS_MINUTES.get(impact, (0, 0))
    return int(pre), int(post)


def within_blackout_window(
    *,
    now_et: datetime,
    event_time_et: datetime,
    pre_minutes: int,
    post_minutes: int,
) -> bool:
    start = event_time_et - timedelta(minutes=pre_minutes)
    end = event_time_et + timedelta(minutes=post_minutes)
    return start <= now_et <= end


def compute_catalyst_state(
    *,
    pair: str,
    base_currency: str,
    quote_currency: str,
    regime: RegimeState,
    ff: ForexFactoryClient,
    pair_cfg: pairs_config.PairConfig,
    relevance_threshold: float | None = None,
    lookahead_hours: int | None = None,
) -> CatalystState:
    thresh = thresholds.RELEVANCE_THRESHOLD if relevance_threshold is None else float(relevance_threshold)
    lookahead = thresholds.CATALYST_LOOKAHEAD_HOURS if lookahead_hours is None else int(lookahead_hours)
    now_et = datetime.now(ET_TZ)

    try:
        days_ahead = max(
            int(thresholds.DAILY_OUTLOOK_LOOKAHEAD_DAYS),
            int(lookahead / 24) + 1,
            3,
        )
        events, meta = ff.fetch_events_with_meta(days_ahead=days_ahead)
    except Exception as exc:
        LOGGER.warning("Calendar unavailable for %s: %s", pair, exc)
        return CatalystState(
            available=False,
            error="calendar_unavailable",
            calendar_source="unavailable",
            calendar_source_age_minutes=None,
            lookahead_hours=lookahead,
            relevance_threshold=thresh,
            next_event=None,
            relevance_score=0.0,
            within_blackout_window=False,
            warnings=["calendar_unavailable"],
        )

    raw_ok = bool(meta.get("raw_fetch_ok", True))
    parse_suspect = bool(meta.get("parse_suspect", False))
    source = str(meta.get("calendar_source") or meta.get("calendar_source", "unknown"))
    age = meta.get("calendar_source_age_minutes")
    if age is not None:
        try:
            age = int(age)
        except Exception:
            age = None

    calendar_fetch, calendar_warnings = _build_calendar_fetch(
        meta=meta,
        events=events,
        now_et=now_et,
        lookahead_hours=lookahead,
    )
    if calendar_fetch is not None:
        LOGGER.debug("Calendar audit (%s): %s", pair, calendar_fetch.model_dump(mode="json"))

    if parse_suspect or not events:
        warnings = _merge_warnings(["calendar_parse_suspect"], calendar_warnings)
        return CatalystState(
            available=False,
            error="calendar_parse_suspect",
            calendar_source=source,
            calendar_source_age_minutes=age,
            calendar_fetch=calendar_fetch,
            lookahead_hours=lookahead,
            relevance_threshold=thresh,
            next_event=None,
            relevance_score=0.0,
            within_blackout_window=False,
            warnings=warnings,
        )

    if not raw_ok or source == "unavailable":
        warnings = _merge_warnings(["calendar_unavailable"], calendar_warnings)
        return CatalystState(
            available=False,
            error="calendar_unavailable",
            calendar_source=source,
            calendar_source_age_minutes=age,
            calendar_fetch=calendar_fetch,
            lookahead_hours=lookahead,
            relevance_threshold=thresh,
            next_event=None,
            relevance_score=0.0,
            within_blackout_window=False,
            warnings=warnings,
        )

    selected = _select_next_preferred_impact_event(
        events,
        base_currency=base_currency,
        quote_currency=quote_currency,
        lookahead_hours=lookahead,
        now_et=now_et,
    )

    info_event_model: EconomicEvent | None = None
    info_score: float | None = None
    info_tte: int | None = None
    info_pick = _select_best_relevance_event(
        events,
        base_currency=base_currency,
        quote_currency=quote_currency,
        lookahead_hours=lookahead,
        now_et=now_et,
        regime=regime,
        pair_cfg=pair_cfg,
    )
    if info_pick is not None:
        info_selected, info_score = info_pick
        info_tte = int((info_selected.event.datetime_et - now_et).total_seconds() / 60.0)
        info_event_model = EconomicEvent(
            name=info_selected.event.name,
            currency=info_selected.event.currency,
            impact=info_selected.impact,
            time_local_iso=info_selected.event.datetime_et.isoformat(),
            forecast=info_selected.event.forecast,
            previous=info_selected.event.previous,
            actual=info_selected.event.actual,
        )

    daily_event_model: EconomicEvent | None = None
    daily_selected = _select_next_medium_high_event(
        events,
        base_currency=base_currency,
        quote_currency=quote_currency,
        lookahead_days=int(thresholds.DAILY_OUTLOOK_LOOKAHEAD_DAYS),
        now_et=now_et,
    )
    if daily_selected is not None:
        daily_event_model = EconomicEvent(
            name=daily_selected.event.name,
            currency=daily_selected.event.currency,
            impact=daily_selected.impact,
            time_local_iso=daily_selected.event.datetime_et.isoformat(),
            forecast=daily_selected.event.forecast,
            previous=daily_selected.event.previous,
            actual=daily_selected.event.actual,
        )

    if selected is None:
        warnings: list[str] = []
        try:
            raw_rows = int(meta.get("raw_row_count") or 0)
            parsed = int(meta.get("parsed_events_count") or 0)
            if raw_rows > 0 and parsed == 0:
                warnings.append("calendar_parse_suspect")
        except Exception:
            pass
        warnings = _merge_warnings(warnings, calendar_warnings)
        return CatalystState(
            available=True,
            calendar_source=source,
            calendar_source_age_minutes=age,
            calendar_fetch=calendar_fetch,
            lookahead_hours=lookahead,
            relevance_threshold=thresh,
            next_event=None,
            relevance_score=0.0,
            time_to_event_minutes=None,
            info_event=info_event_model,
            info_relevance_score=info_score,
            info_time_to_event_minutes=info_tte,
            daily_outlook_event=daily_event_model,
            blackout_pre_minutes=0,
            blackout_post_minutes=0,
            within_blackout_window=False,
            warnings=warnings,
        )

    score = score_relevance(
        event=selected.event,
        impact=selected.impact,
        regime=regime,
        base_currency=base_currency,
        quote_currency=quote_currency,
        pair_cfg=pair_cfg,
    )
    pre, post = blackout_window_minutes(selected.impact)
    within = within_blackout_window(
        now_et=now_et,
        event_time_et=selected.event.datetime_et,
        pre_minutes=pre,
        post_minutes=post,
    )
    tte = int((selected.event.datetime_et - now_et).total_seconds() / 60.0)

    event_model = EconomicEvent(
        name=selected.event.name,
        currency=selected.event.currency,
        impact=selected.impact,
        time_local_iso=selected.event.datetime_et.isoformat(),
        forecast=selected.event.forecast,
        previous=selected.event.previous,
        actual=selected.event.actual,
    )

    warnings = _merge_warnings([], calendar_warnings)
    return CatalystState(
        available=True,
        calendar_source=source,
        calendar_source_age_minutes=age,
        calendar_fetch=calendar_fetch,
        lookahead_hours=lookahead,
        relevance_threshold=thresh,
        next_event=event_model,
        relevance_score=score,
        time_to_event_minutes=tte,
        info_event=info_event_model,
        info_relevance_score=info_score,
        info_time_to_event_minutes=info_tte,
        daily_outlook_event=daily_event_model,
        blackout_pre_minutes=pre,
        blackout_post_minutes=post,
        within_blackout_window=within,
        warnings=warnings,
    )
