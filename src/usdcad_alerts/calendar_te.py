import logging
import os
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests

LOGGER = logging.getLogger(__name__)
TE_CALENDAR_URL = "https://api.tradingeconomics.com/calendar"
TE_COUNTRIES_PATH = "united states,canada"
ET_TZ = ZoneInfo("America/New_York")
ALLOWED_COUNTRIES = {
    "united states",
    "united states of america",
    "usa",
    "canada",
}


def _get_te_api_key() -> str:
    key = None
    try:
        from . import config as config_module  # type: ignore
    except Exception:
        config_module = None

    if config_module is not None:
        key = getattr(config_module, "TE_API_KEY", None)
        if key is None:
            getter = getattr(config_module, "get", None)
            if callable(getter):
                key = getter("TE_API_KEY")

    if not key:
        key = os.getenv("TE_API_KEY")

    if not key:
        raise RuntimeError("TE_API_KEY is required to fetch TradingEconomics calendar events.")

    return key


def _parse_datetime_to_et(value: str) -> datetime:
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(ET_TZ)


def _to_float(value):
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def normalize_country(value: str) -> str:
    return str(value or "").strip().lower()


def fetch_events_us_ca(days_ahead: int = 14) -> list[dict]:
    api_key = _get_te_api_key()
    today_utc = datetime.now(timezone.utc).date()
    end_date = today_utc + timedelta(days=days_ahead)
    d1 = today_utc.isoformat()
    d2 = end_date.isoformat()
    countries = quote(TE_COUNTRIES_PATH, safe=",")
    url = f"{TE_CALENDAR_URL}/country/{countries}/{d1}/{d2}"
    params = {"c": api_key, "f": "json"}

    backoffs = [0.5, 1.0, 2.0]
    for attempt in range(len(backoffs) + 1):
        try:
            response = requests.get(url, params=params, timeout=15)
        except requests.RequestException:
            if attempt < len(backoffs):
                time.sleep(backoffs[attempt])
                continue
            LOGGER.warning("TradingEconomics calendar request failed after retries.")
            return []

        status = response.status_code
        if status == 429 or status >= 500:
            if attempt < len(backoffs):
                time.sleep(backoffs[attempt])
                continue
            LOGGER.warning("TradingEconomics calendar request failed after retries.")
            return []
        if status < 200 or status >= 300:
            LOGGER.warning("TradingEconomics calendar request failed with HTTP %s.", status)
            return []

        try:
            data = response.json()
        except ValueError:
            LOGGER.warning("TradingEconomics calendar response was not valid JSON.")
            return []

        if not isinstance(data, list):
            LOGGER.warning("TradingEconomics calendar response was not a list.")
            return []

        events: list[dict] = []
        seen_countries: set[str] = set()
        for item in data:
            if not isinstance(item, dict):
                continue
            country = str(item.get("Country") or "")
            seen_countries.add(country)
            if normalize_country(country) not in ALLOWED_COUNTRIES:
                continue
            date_value = item.get("Date") or item.get("date")
            if not date_value:
                continue
            try:
                dt_et = _parse_datetime_to_et(str(date_value))
            except ValueError:
                continue

            importance_value = item.get("Importance")
            try:
                importance = int(importance_value)
            except (TypeError, ValueError):
                importance = 0

            events.append(
                {
                    "country": country,
                    "category": str(item.get("Category") or ""),
                    "event": str(item.get("Event") or ""),
                    "importance": importance,
                    "datetime_et": dt_et,
                    "forecast": _to_float(item.get("Forecast")),
                    "previous": _to_float(item.get("Previous")),
                    "actual": _to_float(item.get("Actual")),
                    "source": "tradingeconomics",
                }
            )

        if len(data) >= 10 and not events:
            top_countries = sorted({c.strip() for c in seen_countries if c.strip()})[:10]
            LOGGER.debug(
                "TradingEconomics returned %s rows but 0 US/Canada rows after client filter; countries=%s",
                len(data),
                ",".join(top_countries),
            )

        return events

    LOGGER.warning("TradingEconomics calendar request failed after retries.")
    return []
