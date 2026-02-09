from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

from . import config

LOGGER = logging.getLogger(__name__)
FF_CALENDAR_URL = "https://www.forexfactory.com/calendar"
ET_TZ = ZoneInfo("America/New_York")
CACHE_PATH = Path(".cache/forexfactory_calendar.html")
CACHE_TTL_SECONDS = 600
USD_CAD_COUNTRY_MAP = {"USD": "United States", "CAD": "Canada"}


def parse_number(value: str):
    text = str(value or "").strip()
    if not text or text in {"-", "—", "N/A", "n/a"}:
        return None

    text = text.replace(",", "").replace(" ", "")
    match = re.search(r"([-+]?\d*\.?\d+)([KMBkmb%]?)", text)
    if not match:
        return None

    number = float(match.group(1))
    suffix = match.group(2).upper()
    if suffix == "K":
        return number * 1_000
    if suffix == "M":
        return number * 1_000_000
    if suffix == "B":
        return number * 1_000_000_000
    return number


def _extract_page_text(html: str) -> str:
    if not html:
        return ""
    try:
        soup = BeautifulSoup(html, "lxml")
        return soup.get_text(" ", strip=True)
    except Exception:
        return str(html)


def _normalize_tz_token(token: str) -> str | None:
    if not token:
        return None
    cleaned = re.sub(r"\s+", "_", str(token).strip())
    return cleaned or None


def _validate_timezone(token: str | None) -> str | None:
    if not token:
        return None
    try:
        ZoneInfo(str(token))
    except Exception:
        return None
    return str(token)


def _parse_timezone_from_text(text: str) -> str | None:
    if not text:
        return None
    match = re.search(r"Calendar Time Zone:\s*([A-Za-z_]+/[A-Za-z_ ]+)", text, re.IGNORECASE)
    candidate = _normalize_tz_token(match.group(1)) if match else None
    valid = _validate_timezone(candidate)
    if valid:
        return valid
    match = re.search(r"\b([A-Za-z_]+/[A-Za-z_ ]+)\b", text)
    candidate = _normalize_tz_token(match.group(1)) if match else None
    return _validate_timezone(candidate)


def _parse_page_reported_timezone(html: str) -> str | None:
    if not html:
        return None
    try:
        soup = BeautifulSoup(html, "lxml")
        for node in soup.select("[class*='timezone'], [id*='timezone']"):
            text = node.get_text(" ", strip=True)
            tz = _parse_timezone_from_text(text)
            if tz:
                return tz
    except Exception:
        pass

    text = _extract_page_text(html)
    return _parse_timezone_from_text(text)


def _parse_printed_at_text(html: str) -> str | None:
    if not html:
        return None

    def extract_printed(text: str) -> str | None:
        if not text:
            return None
        clean = re.sub(r"\s+", " ", text).strip()
        match = re.search(
            r"(Printed\s+[A-Za-z]{3,9}\s+\d{1,2}(?:,\s*)?\s+\d{4}(?:\s+at)?\s+"
            r"\d{1,2}(?::\d{2})?\s*[AaPp][Mm])",
            clean,
        )
        if match:
            return match.group(1).strip()
        return None

    try:
        soup = BeautifulSoup(html, "lxml")
        for node in soup.select("[class*='printed'], [id*='printed']"):
            text = node.get_text(" ", strip=True)
            parsed = extract_printed(text)
            if parsed:
                return parsed
        node = soup.find(string=re.compile(r"\bPrinted\b", re.IGNORECASE))
        if node:
            parsed = extract_printed(str(node))
            if parsed:
                return parsed
    except Exception:
        pass

    return extract_printed(_extract_page_text(html))


def _calendar_html_hash(html: str) -> str | None:
    if not html:
        return None
    return hashlib.sha256(html.encode("utf-8")).hexdigest()


def _calendar_audit_meta(html: str) -> dict[str, Any]:
    return {
        "page_reported_timezone": _parse_page_reported_timezone(html),
        "printed_at_text": _parse_printed_at_text(html),
        "calendar_html_hash": _calendar_html_hash(html),
    }


def _cache_mtime_iso(path: Path) -> str | None:
    if not path.exists():
        return None
    try:
        dt = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
        return dt.isoformat()
    except Exception:
        return None


def _cache_is_fresh(path: Path, ttl_seconds: int) -> bool:
    if not path.exists():
        return False
    age = time.time() - path.stat().st_mtime
    return age < ttl_seconds


def _cache_age_minutes(path: Path) -> int | None:
    if not path.exists():
        return None
    age_seconds = max(0, int(time.time() - path.stat().st_mtime))
    return max(0, age_seconds // 60)


def _fetch_calendar_html_live(url: str | None = None) -> tuple[str, int | None, str | None]:
    target_url = url or FF_CALENDAR_URL
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/122.0.0.0 Safari/537.36"
        )
    }
    backoffs = [0.5, 1.0, 2.0]
    for attempt in range(len(backoffs) + 1):
        try:
            response = requests.get(target_url, headers=headers, timeout=15)
        except requests.RequestException as exc:
            if attempt < len(backoffs):
                time.sleep(backoffs[attempt])
                continue
            LOGGER.warning("ForexFactory request failed after retries: %s", exc)
            return "", None, None

        status = response.status_code
        if status == 429 or status >= 500:
            if attempt < len(backoffs):
                time.sleep(backoffs[attempt])
                continue
            LOGGER.warning("ForexFactory request failed after retries (HTTP %s).", status)
            return "", status, str(getattr(response, "url", "") or "")
        if status < 200 or status >= 300:
            LOGGER.warning("ForexFactory request failed with HTTP %s.", status)
            return "", status, str(getattr(response, "url", "") or "")

        return response.text, status, str(getattr(response, "url", "") or "")

    LOGGER.warning("ForexFactory request failed after retries.")
    return "", None, None


def _write_calendar_cache(html: str) -> None:
    _write_calendar_cache_to(CACHE_PATH, html)


def _write_calendar_cache_to(path: Path, html: str) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html, encoding="utf-8")
    except Exception as exc:
        LOGGER.warning("Failed writing ForexFactory cache: %s", exc)


def _validate_calendar_html(html: str, *, now_et: datetime | None = None) -> tuple[bool, dict]:
    meta: dict[str, Any] = {
        "parse_suspect": False,
        "parsed_event_count": 0,
        "upcoming_7d_count": 0,
        "calendar_marker_present": False,
        "min_event_time_iso": None,
        "max_event_time_iso": None,
        "time_parse_fail_count": None,
        "validation_errors": [],
    }
    if not html:
        meta["parse_suspect"] = True
        meta["validation_errors"].append("empty_html")
        return False, meta

    if "calendar__table" in html or "calendar__row" in html:
        meta["calendar_marker_present"] = True
    else:
        meta["parse_suspect"] = True
        meta["validation_errors"].append("missing_calendar_marker")
        return False, meta

    if now_et is None:
        now_et = datetime.now(ET_TZ)
    cutoff = now_et + timedelta(days=7)

    try:
        from fx_engine.data.forexfactory_client import parse_forexfactory_events
    except Exception as exc:
        meta["parse_suspect"] = True
        meta["validation_errors"].append(f"parser_import_failed:{exc}")
        return False, meta

    events, parse_meta = parse_forexfactory_events(
        html,
        now_et=now_et,
        days_ahead=7,
        include_all_day=True,
        filter_by_window=False,
    )
    meta["parsed_event_count"] = len(events)
    meta["time_parse_fail_count"] = parse_meta.get("time_parse_fail_count")

    parse_error = parse_meta.get("parse_error")
    if parse_error:
        meta["parse_suspect"] = True
        meta["validation_errors"].append(f"parse_error:{parse_error}")
        return False, meta

    if events:
        times = [e.datetime_et for e in events if e.datetime_et is not None]
        if times:
            meta["min_event_time_iso"] = min(times).isoformat()
            meta["max_event_time_iso"] = max(times).isoformat()

    cutoff = now_et + timedelta(days=7)

    upcoming_7d = 0
    for e in events:
        if e.datetime_et is None:
            continue
        if now_et <= e.datetime_et <= cutoff:
            upcoming_7d += 1
    meta["upcoming_7d_count"] = upcoming_7d

    if meta["parsed_event_count"] < 10:
        meta["parse_suspect"] = True
        meta["validation_errors"].append(f"low_event_count:{meta['parsed_event_count']}")
    if upcoming_7d == 0:
        meta["parse_suspect"] = True
        meta["validation_errors"].append("no_events_next_7d")

    return not meta["parse_suspect"], meta


def _fetch_calendar_html_with_meta(*, force_live: bool = False) -> tuple[str, dict]:
    cache_age = _cache_age_minutes(CACHE_PATH)
    cached_html = CACHE_PATH.read_text(encoding="utf-8") if CACHE_PATH.exists() else ""
    cache_fetched_at = _cache_mtime_iso(CACHE_PATH)

    def cache_meta(cache_stale: bool, live_fetch_ok: bool | None, extra: dict) -> dict:
        return {
            "calendar_source": "cache",
            "calendar_source_age_minutes": cache_age,
            "cache_stale": cache_stale,
            "live_fetch_ok": live_fetch_ok,
            "fetch_url": FF_CALENDAR_URL,
            "fetched_at_utc": cache_fetched_at,
            **(_calendar_audit_meta(cached_html) if cached_html else {}),
            **extra,
        }

    if not force_live and _cache_is_fresh(CACHE_PATH, CACHE_TTL_SECONDS) and cached_html:
        ok, validation = _validate_calendar_html(cached_html)
        if ok:
            return cached_html, cache_meta(False, None, validation)
        # Cache is fresh but suspect; try live to recover.

    live_html, live_status, live_url = _fetch_calendar_html_live()
    live_fetched_at = datetime.now(timezone.utc).isoformat()
    if live_html:
        ok, validation = _validate_calendar_html(live_html)
        if not ok and "no_events_next_7d" in set(validation.get("validation_errors") or []):
            next_url = f"{FF_CALENDAR_URL}?week=next"
            next_html, next_status, next_final_url = _fetch_calendar_html_live(next_url)
            next_fetched_at = datetime.now(timezone.utc).isoformat()
            if next_html:
                next_ok, next_validation = _validate_calendar_html(next_html)
                next_meta = {
                    "calendar_source": "live_next_week",
                    "calendar_source_age_minutes": 0,
                    "cache_stale": False,
                    "live_fetch_ok": True,
                    "live_http_status": next_status,
                    "live_final_url": next_final_url,
                    "fetch_url": next_final_url or next_url,
                    "fetched_at_utc": next_fetched_at,
                    **_calendar_audit_meta(next_html),
                    **next_validation,
                }
                if next_ok:
                    _write_calendar_cache(next_html)
                    return next_html, next_meta
        live_meta = {
            "calendar_source": "live",
            "calendar_source_age_minutes": 0,
            "cache_stale": False,
            "live_fetch_ok": True,
            "live_http_status": live_status,
            "live_final_url": live_url,
            "fetch_url": live_url or FF_CALENDAR_URL,
            "fetched_at_utc": live_fetched_at,
            **_calendar_audit_meta(live_html),
            **validation,
        }
        if ok:
            _write_calendar_cache(live_html)
            return live_html, live_meta
        # Validation failed: do not overwrite cache, return last-known-good cache content if present.
        if cached_html:
            validation["parse_suspect"] = True
            return cached_html, cache_meta(True, True, validation)
        return "", {
            "calendar_source": "unavailable",
            "calendar_source_age_minutes": None,
            "cache_stale": False,
            "live_fetch_ok": True,
            "live_http_status": live_status,
            "live_final_url": live_url,
            "fetch_url": live_url or FF_CALENDAR_URL,
            "fetched_at_utc": live_fetched_at,
            **validation,
        }

    if cached_html:
        ok, validation = _validate_calendar_html(cached_html)
        if not ok:
            validation["parse_suspect"] = True
        return cached_html, cache_meta(True, False, validation)

    return "", {
        "calendar_source": "unavailable",
        "calendar_source_age_minutes": None,
        "cache_stale": False,
        "live_fetch_ok": False,
        "live_http_status": live_status,
        "live_final_url": live_url,
        "fetch_url": live_url or FF_CALENDAR_URL,
        "fetched_at_utc": live_fetched_at,
        "parse_suspect": True,
        "validation_errors": ["live_fetch_failed"],
    }


def _week_cache_path(week: str) -> Path:
    safe = str(week or "this").replace("/", "_")
    return Path(f".cache/forexfactory_calendar_{safe}.html")


def _fetch_calendar_html_week_with_meta(*, week: str, force_live: bool = False) -> tuple[str, dict]:
    cache_path = _week_cache_path(week)
    cache_age = _cache_age_minutes(cache_path)
    cached_html = cache_path.read_text(encoding="utf-8") if cache_path.exists() else ""
    url = f"{FF_CALENDAR_URL}?week={week}"
    cache_fetched_at = _cache_mtime_iso(cache_path)

    def cache_meta(cache_stale: bool, live_fetch_ok: bool | None, extra: dict) -> dict:
        return {
            "calendar_week": week,
            "calendar_source": "cache",
            "calendar_source_age_minutes": cache_age,
            "cache_stale": cache_stale,
            "live_fetch_ok": live_fetch_ok,
            "fetch_url": url,
            "fetched_at_utc": cache_fetched_at,
            **(_calendar_audit_meta(cached_html) if cached_html else {}),
            **extra,
        }

    if not force_live and _cache_is_fresh(cache_path, CACHE_TTL_SECONDS) and cached_html:
        ok, validation = _validate_calendar_html(cached_html)
        if ok:
            return cached_html, cache_meta(False, None, validation)

    live_html, live_status, live_url = _fetch_calendar_html_live(url)
    live_fetched_at = datetime.now(timezone.utc).isoformat()
    if live_html:
        ok, validation = _validate_calendar_html(live_html)
        live_meta = {
            "calendar_week": week,
            "calendar_source": "live_week",
            "calendar_source_age_minutes": 0,
            "cache_stale": False,
            "live_fetch_ok": True,
            "live_http_status": live_status,
            "live_final_url": live_url,
            "fetch_url": live_url or url,
            "fetched_at_utc": live_fetched_at,
            **_calendar_audit_meta(live_html),
            **validation,
        }
        if ok:
            _write_calendar_cache_to(cache_path, live_html)
            return live_html, live_meta
        if cached_html:
            validation["parse_suspect"] = True
            return cached_html, cache_meta(True, True, validation)
        return "", {
            "calendar_week": week,
            "calendar_source": "unavailable",
            "calendar_source_age_minutes": None,
            "cache_stale": False,
            "live_fetch_ok": True,
            "live_http_status": live_status,
            "live_final_url": live_url,
            "fetch_url": live_url or url,
            "fetched_at_utc": live_fetched_at,
            **validation,
        }

    if cached_html:
        ok, validation = _validate_calendar_html(cached_html)
        if not ok:
            validation["parse_suspect"] = True
        return cached_html, cache_meta(True, False, validation)

    return "", {
        "calendar_week": week,
        "calendar_source": "unavailable",
        "calendar_source_age_minutes": None,
        "cache_stale": False,
        "live_fetch_ok": False,
        "live_http_status": live_status,
        "live_final_url": live_url,
        "fetch_url": live_url or url,
        "fetched_at_utc": live_fetched_at,
        "parse_suspect": True,
        "validation_errors": ["live_fetch_failed"],
    }


def _extract_cell_text(row, selector: str) -> str:
    cell = row.select_one(selector)
    if not cell:
        return ""
    return cell.get_text(" ", strip=True)


def _parse_importance(row) -> int:
    impact_cell = row.select_one(".calendar__impact, td[class*='impact']")
    if not impact_cell:
        return 1

    tokens: list[str] = []
    tokens.extend([str(c).lower() for c in impact_cell.get("class", [])])
    for attr in ("title", "data-impact", "aria-label"):
        value = impact_cell.get(attr)
        if value:
            tokens.append(str(value).lower())

    for node in impact_cell.select("*"):
        tokens.extend([str(c).lower() for c in node.get("class", [])])
        for attr in ("title", "data-impact", "aria-label"):
            value = node.get(attr)
            if value:
                tokens.append(str(value).lower())

    token_text = " ".join(tokens)
    if any(key in token_text for key in ("high", "red")) or " 3 " in f" {token_text} ":
        return 3
    if any(key in token_text for key in ("medium", "med", "orange")) or " 2 " in f" {token_text} ":
        return 2
    if any(key in token_text for key in ("low", "yellow")) or " 1 " in f" {token_text} ":
        return 1

    icons = impact_cell.select("[class*='impact'], .icon, i")
    if len(icons) >= 3:
        return 3
    if len(icons) == 2:
        return 2
    return 1


def _parse_date_text(date_text: str, now_et: datetime) -> datetime.date | None:
    text = (date_text or "").strip()
    if not text:
        return None
    text = re.sub(r"\s+", " ", text)
    text = text.replace(",", "")
    text = re.sub(r"^\w+\s+", "", text)

    candidates = [
        "%b %d %Y",
        "%B %d %Y",
        "%b %d",
        "%B %d",
        "%Y-%m-%d",
    ]
    for fmt in candidates:
        try:
            parsed = datetime.strptime(text, fmt)
            if "%Y" in fmt:
                return parsed.date()
            year = now_et.year
            candidate = parsed.replace(year=year).date()
            if candidate < (now_et.date() - timedelta(days=180)):
                return parsed.replace(year=year + 1).date()
            return candidate
        except ValueError:
            continue
    return None


def _parse_time_text(time_text: str):
    text = (time_text or "").strip()
    if not text or text.lower() == "all day":
        return None
    cleaned = text.replace(".", "").upper()
    for fmt in ("%I:%M%p", "%I%p", "%H:%M", "%H%M"):
        try:
            return datetime.strptime(cleaned, fmt).time()
        except ValueError:
            continue
    return None


def _iter_calendar_rows(soup: BeautifulSoup):
    rows = soup.select("tr.calendar__row")
    if rows:
        return rows
    return soup.select("tr[class*='calendar__row']")


def _notify_parse_suspect(health_notifier: Any, html: str) -> None:
    debug_path = Path(".state/ff_last.html")
    try:
        debug_path.parent.mkdir(parents=True, exist_ok=True)
        debug_path.write_text(html, encoding="utf-8")
    except Exception as exc:
        LOGGER.warning("Failed saving ForexFactory debug HTML: %s", exc)
    if health_notifier is not None and config.get_health_alerts_enabled():
        try:
            health_notifier.notify_once_per_cooldown(
                key="calendar_parse_suspect",
                message=(
                    "ForexFactory HTML fetched but USD/CAD parsing returned zero events; "
                    "markup may have changed. Debug saved to .state/ff_last.html."
                ),
                level="ERROR",
            )
        except Exception as exc:
            LOGGER.warning("Failed to send parse suspect health alert: %s", exc)


def fetch_events_usdcad_ff(days_ahead: int = 14, health_notifier: Any = None) -> list[dict]:
    events, _ = fetch_events_usdcad_ff_with_meta(days_ahead=days_ahead, health_notifier=health_notifier)
    return events


def _snapshot_path() -> Path:
    return Path(config.get_calendar_snapshot_path())


def _snapshot_max_age_minutes() -> int:
    return config.get_calendar_snapshot_max_age_minutes()


def _snapshot_age_minutes(generated_at: datetime) -> int:
    now = datetime.now(timezone.utc)
    return int((now - generated_at).total_seconds() / 60)


def _serialize_event(event: dict) -> dict:
    payload = dict(event)
    dt = payload.get("datetime_et")
    if isinstance(dt, datetime):
        payload["datetime_et"] = dt.isoformat()
    return payload


def _deserialize_event(event: dict) -> dict | None:
    if not isinstance(event, dict):
        return None
    payload = dict(event)
    raw_dt = payload.get("datetime_et")
    if raw_dt is None:
        return None
    try:
        parsed = datetime.fromisoformat(str(raw_dt))
    except Exception:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ET_TZ)
    payload["datetime_et"] = parsed
    return payload


def _write_snapshot(events: list[dict], source_label: str) -> None:
    if not events:
        return
    path = _snapshot_path()
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": source_label,
        "events": [_serialize_event(event) for event in events],
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload), encoding="utf-8")
    except Exception as exc:
        LOGGER.warning("Failed to write calendar snapshot: %s", exc)


def _load_snapshot() -> tuple[list[dict], int | None]:
    path = _snapshot_path()
    if not path.exists():
        return [], None
    try:
        payload = json.loads(path.read_text(encoding="utf-8") or "{}")
    except Exception:
        return [], None
    if not isinstance(payload, dict):
        return [], None
    raw_generated = payload.get("generated_at")
    if not raw_generated:
        return [], None
    try:
        generated_at = datetime.fromisoformat(str(raw_generated))
    except Exception:
        return [], None
    if generated_at.tzinfo is None:
        generated_at = generated_at.replace(tzinfo=timezone.utc)
    age_minutes = _snapshot_age_minutes(generated_at)
    if age_minutes > _snapshot_max_age_minutes():
        return [], age_minutes
    raw_events = payload.get("events", []) or []
    events: list[dict] = []
    for event in raw_events:
        parsed = _deserialize_event(event)
        if parsed is not None:
            events.append(parsed)
    return events, age_minutes


def _notify_snapshot_fallback(health_notifier: Any, reason: str, age_minutes: int | None) -> None:
    if health_notifier is None or not config.get_health_alerts_enabled():
        return
    age_text = "unknown" if age_minutes is None else f"{age_minutes}m"
    try:
        health_notifier.notify_once_per_cooldown(
            key="calendar_snapshot_fallback",
            message=f"Using calendar snapshot fallback ({reason}, age={age_text}).",
            level="WARN",
        )
    except Exception as exc:
        LOGGER.warning("Failed to send snapshot fallback health alert: %s", exc)


def fetch_events_usdcad_ff_with_meta(days_ahead: int = 14, health_notifier: Any = None) -> tuple[list[dict], dict]:
    html, source_meta = _fetch_calendar_html_with_meta(force_live=False)
    if not html:
        if source_meta.get("live_fetch_ok") is False:
            snapshot_events, snapshot_age = _load_snapshot()
            if snapshot_events:
                _notify_snapshot_fallback(health_notifier, "live fetch failed, cache missing", snapshot_age)
                return snapshot_events, {
                    "raw_fetch_ok": False,
                    "raw_row_count": 0,
                    "calendar_source": "snapshot",
                    "calendar_source_age_minutes": snapshot_age,
                }
        return [], {"raw_fetch_ok": False, "raw_row_count": 0, **source_meta}

    now_et = datetime.now(ET_TZ)
    end_et = now_et + timedelta(days=days_ahead)
    try:
        soup = BeautifulSoup(html, "lxml")
        rows = list(_iter_calendar_rows(soup))
    except Exception:
        rows = []
        soup = None

    events: list[dict] = []
    last_date = None
    last_time = None
    impact_counts = {1: 0, 2: 0, 3: 0}

    parse_failed = False
    try:
        for row in rows:
            date_text = _extract_cell_text(row, ".calendar__date")
            if date_text:
                parsed_date = _parse_date_text(date_text, now_et)
                if parsed_date is not None:
                    last_date = parsed_date
                else:
                    LOGGER.debug("Could not parse ForexFactory date: %s", date_text)

            time_text = _extract_cell_text(row, ".calendar__time")
            parsed_time = _parse_time_text(time_text) if time_text else None
            if time_text and parsed_time is None:
                LOGGER.debug("Skipping row with unsupported time text: %s", time_text)
                continue
            if parsed_time is not None:
                last_time = parsed_time

            if last_date is None or last_time is None:
                continue

            currency = _extract_cell_text(row, ".calendar__currency").upper()
            if currency not in USD_CAD_COUNTRY_MAP:
                continue

            event_name = _extract_cell_text(row, ".calendar__event")
            if not event_name:
                continue

            dt_et = datetime.combine(last_date, last_time, tzinfo=ET_TZ)
            if dt_et < now_et or dt_et > end_et:
                continue

            importance = _parse_importance(row)
            impact_counts[importance] += 1
            events.append(
                {
                    "country": USD_CAD_COUNTRY_MAP[currency],
                    "category": "",
                    "event": event_name,
                    "importance": importance,
                    "datetime_et": dt_et,
                    "forecast": parse_number(_extract_cell_text(row, ".calendar__forecast")),
                    "previous": parse_number(_extract_cell_text(row, ".calendar__previous")),
                    "actual": parse_number(_extract_cell_text(row, ".calendar__actual")),
                    "source": "forexfactory",
                }
            )
    except Exception:
        parse_failed = True

    LOGGER.debug(
        "ForexFactory parsed %d USD/CAD events (low=%d, med=%d, high=%d).",
        len(events),
        impact_counts[1],
        impact_counts[2],
        impact_counts[3],
    )

    if len(events) == 0 and len(rows) > 0:
        _notify_parse_suspect(health_notifier, html)

    if len(events) == 0 and source_meta.get("live_fetch_ok") is False:
        snapshot_events, snapshot_age = _load_snapshot()
        if snapshot_events:
            reason = "live fetch failed, cache parse empty"
            if parse_failed:
                reason = "live fetch failed, cache parse failed"
            _notify_snapshot_fallback(health_notifier, reason, snapshot_age)
            return snapshot_events, {
                "raw_fetch_ok": True,
                "raw_row_count": len(rows),
                "calendar_source": "snapshot",
                "calendar_source_age_minutes": snapshot_age,
            }

    sorted_events = sorted(events, key=lambda item: item["datetime_et"])
    if sorted_events:
        source_label = "forexfactory_cache"
        if source_meta.get("calendar_source") == "live":
            source_label = "forexfactory_live"
        _write_snapshot(sorted_events, source_label)

    return sorted_events, {
        "raw_fetch_ok": True,
        "raw_row_count": len(rows),
        "parsed_events_count": len(events),
        **source_meta,
    }
