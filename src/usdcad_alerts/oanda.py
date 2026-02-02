from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

import requests

from . import config

LOGGER = logging.getLogger(__name__)
PIP_SIZE = 0.0001
INSTRUMENT = "USD_CAD"


class OandaClient:
    def __init__(self) -> None:
        settings = config.get_settings()
        self._token = settings.oanda_token
        self._account_id = settings.oanda_account_id
        self._env = settings.oanda_env.lower()
        self._base_url = (
            "https://api-fxtrade.oanda.com"
            if self._env == "live"
            else "https://api-fxpractice.oanda.com"
        )

    @property
    def enabled(self) -> bool:
        return bool(self._token and self._account_id)

    def _request(self, path: str, *, params: dict | None = None) -> dict:
        if not self.enabled:
            raise RuntimeError("OANDA credentials are not configured.")

        url = f"{self._base_url}{path}"
        headers = {"Authorization": f"Bearer {self._token}"}
        backoffs = [0.5, 1.0, 2.0]
        for attempt in range(len(backoffs) + 1):
            try:
                response = requests.get(url, headers=headers, params=params, timeout=15)
            except requests.RequestException as exc:
                if attempt < len(backoffs):
                    time.sleep(backoffs[attempt])
                    continue
                raise RuntimeError(f"OANDA request failed after retries: {exc}") from exc

            status = response.status_code
            if status == 429 or status >= 500:
                if attempt < len(backoffs):
                    time.sleep(backoffs[attempt])
                    continue
                raise RuntimeError(f"OANDA request failed after retries: HTTP {status}")
            if status < 200 or status >= 300:
                raise RuntimeError(f"OANDA request failed with HTTP {status}")

            try:
                return response.json()
            except ValueError as exc:
                raise RuntimeError("OANDA response was not valid JSON.") from exc

        raise RuntimeError("OANDA request failed after retries.")

    def fetch_candles(self, instrument: str, granularity: str, count: int) -> list[dict]:
        payload = self._request(
            f"/v3/instruments/{instrument}/candles",
            params={"granularity": granularity, "count": count, "price": "MBA"},
        )
        return payload.get("candles", [])

    def fetch_pricing(self, instrument: str) -> dict:
        payload = self._request(
            f"/v3/accounts/{self._account_id}/pricing",
            params={"instruments": instrument},
        )
        prices = payload.get("prices", [])
        if not prices:
            raise RuntimeError("OANDA pricing payload missing prices.")
        return prices[0]


def _parse_candle(candle: dict) -> dict | None:
    if not candle.get("complete", True):
        return None
    mid = candle.get("mid") or {}
    try:
        return {
            "time": datetime.fromisoformat(candle["time"].replace("Z", "+00:00")),
            "open": float(mid["o"]),
            "high": float(mid["h"]),
            "low": float(mid["l"]),
            "close": float(mid["c"]),
        }
    except (KeyError, ValueError, TypeError):
        return None


def _true_range(current: dict, previous_close: float) -> float:
    high = current["high"]
    low = current["low"]
    return max(high - low, abs(high - previous_close), abs(low - previous_close))


def _atr_pips(candles: list[dict], periods: int) -> float:
    if len(candles) <= periods:
        return 0.0
    trs = []
    for idx in range(-periods, 0):
        current = candles[idx]
        prev_close = candles[idx - 1]["close"]
        trs.append(_true_range(current, prev_close))
    return (sum(trs) / len(trs)) / PIP_SIZE


def _mean_price(levels: list[dict], key: str) -> float:
    return sum(float(item[key]) for item in levels) / max(1, len(levels))


def _spread_pips(pricing: dict) -> float:
    bids = pricing.get("bids") or []
    asks = pricing.get("asks") or []
    if not bids or not asks:
        raise RuntimeError("OANDA pricing payload missing bid/ask.")
    bid = _mean_price(bids, "price")
    ask = _mean_price(asks, "price")
    return (ask - bid) / PIP_SIZE


def _mid_from_pricing(pricing: dict) -> float:
    bids = pricing.get("bids") or []
    asks = pricing.get("asks") or []
    if not bids or not asks:
        raise RuntimeError("OANDA pricing payload missing bid/ask.")
    bid = _mean_price(bids, "price")
    ask = _mean_price(asks, "price")
    return (bid + ask) / 2


def get_usdcad_context() -> dict:
    from .health import HealthNotifier
    from .notifiers import build_notifier_from_env

    health_notifier = None
    if config.get_health_alerts_enabled():
        health_notifier = HealthNotifier(
            build_notifier_from_env(),
            state_path=config.get_health_state_path(),
            cooldown_minutes=config.get_health_cooldown_minutes(),
        )

    def _notify(key: str, message: str, level: str = "ERROR") -> None:
        if health_notifier is None:
            return
        try:
            health_notifier.notify_once_per_cooldown(key=key, message=message, level=level)
        except Exception:
            pass

    client = OandaClient()
    if not client.enabled:
        return {
            "available": False,
            "enabled": False,
            "reason": "credentials not configured",
            "error": "credentials not configured",
        }

    granularity = config.get_atr_timeframe()
    periods = config.get_atr_periods()
    count = max(periods + 5, periods)

    try:
        pricing = client.fetch_pricing(INSTRUMENT)
        candles_raw = client.fetch_candles(INSTRUMENT, granularity, count)
    except Exception as exc:
        LOGGER.warning("OANDA context unavailable: %s", exc)
        _notify("oanda_fetch_failed", f"OANDA context fetch failed: {exc}")
        return {
            "available": False,
            "enabled": False,
            "reason": str(exc),
            "error": str(exc),
        }

    candles = []
    for candle in candles_raw:
        parsed = _parse_candle(candle)
        if parsed:
            candles.append(parsed)

    if len(candles) < periods + 1:
        _notify("oanda_fetch_failed", "OANDA context has insufficient candles.")
        return {
            "available": False,
            "enabled": False,
            "reason": "insufficient candles",
            "error": "insufficient candles",
        }

    try:
        current_price = _mid_from_pricing(pricing)
        spread_pips = _spread_pips(pricing)
    except Exception as exc:
        _notify("oanda_fetch_failed", f"OANDA pricing parse failed: {exc}")
        return {
            "available": False,
            "enabled": False,
            "reason": str(exc),
            "error": str(exc),
        }

    atr_pips = _atr_pips(candles, periods=periods)
    session_open = candles[0]["open"]
    last_close = candles[-1]["close"]
    session_range_pips = (max(c["high"] for c in candles) - min(c["low"] for c in candles)) / PIP_SIZE
    move_since_session_open_pips = (current_price - session_open) / PIP_SIZE
    move_since_last_close_pips = (current_price - last_close) / PIP_SIZE
    extension_ratio = abs(move_since_session_open_pips) / atr_pips if atr_pips > 0 else 0.0
    last_candle_time = candles[-1]["time"]
    age_min = (
        datetime.now(timezone.utc) - last_candle_time.astimezone(timezone.utc)
    ).total_seconds() / 60.0
    if age_min > config.get_oanda_stale_minutes():
        _notify(
            "oanda_stale",
            (
                f"OANDA last candle is stale ({age_min:.1f}m old > "
                f"{config.get_oanda_stale_minutes()}m)."
            ),
            level="WARN",
        )

    return {
        "available": True,
        "enabled": True,
        "reason": None,
        "error": None,
        "instrument": INSTRUMENT,
        "current_price": current_price,
        "last_close": last_close,
        "session_open": session_open,
        "session_range_pips": session_range_pips,
        "move_since_session_open_pips": move_since_session_open_pips,
        "move_since_last_close_pips": move_since_last_close_pips,
        "atr_pips": atr_pips,
        "extension_ratio": extension_ratio,
        "spread_pips": spread_pips,
        "granularity": granularity,
        "atr_periods": periods,
        "last_candle_time": last_candle_time,
        "last_candle_age_min": age_min,
    }
