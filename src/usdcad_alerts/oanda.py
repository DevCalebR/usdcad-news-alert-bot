import logging
import time
from datetime import datetime, timedelta

import requests

from . import config

LOGGER = logging.getLogger(__name__)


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

    def fetch_candles(self, instrument: str, granularity: str, count: int) -> list[dict]:
        if not self.enabled:
            raise RuntimeError("OANDA credentials are not configured.")

        url = f"{self._base_url}/v3/instruments/{instrument}/candles"
        headers = {"Authorization": f"Bearer {self._token}"}
        params = {"granularity": granularity, "count": count, "price": "M"}
        backoffs = [0.5, 1.0, 2.0]

        for attempt in range(len(backoffs) + 1):
            try:
                response = requests.get(url, headers=headers, params=params, timeout=15)
            except requests.RequestException as exc:
                if attempt < len(backoffs):
                    time.sleep(backoffs[attempt])
                    continue
                raise RuntimeError(f"OANDA candle request failed after retries: {exc}") from exc

            status = response.status_code
            if status == 429 or status >= 500:
                if attempt < len(backoffs):
                    time.sleep(backoffs[attempt])
                    continue
                raise RuntimeError(f"OANDA candle request failed after retries: HTTP {status}")
            if status < 200 or status >= 300:
                raise RuntimeError(f"OANDA candle request failed with HTTP {status}")

            try:
                payload = response.json()
            except ValueError:
                raise RuntimeError("OANDA candle response was not valid JSON.")

            return payload.get("candles", [])

        raise RuntimeError("OANDA candle request failed after retries.")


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


def _atr(candles: list[dict], period: int = 14) -> float:
    if len(candles) <= period:
        return 0.0
    trs = []
    for idx in range(-period, 0):
        current = candles[idx]
        prev_close = candles[idx - 1]["close"]
        trs.append(_true_range(current, prev_close))
    return sum(trs) / len(trs)


def _prior_day_high_low(candles: list[dict]) -> tuple[float | None, float | None]:
    if len(candles) < 48:
        return None, None
    latest_time = candles[-1]["time"]
    cutoff = latest_time - timedelta(hours=24)
    prior = [c for c in candles if cutoff - timedelta(hours=24) <= c["time"] < cutoff]
    if not prior:
        return None, None
    highs = [c["high"] for c in prior]
    lows = [c["low"] for c in prior]
    return max(highs), min(lows)


def get_usdcad_context() -> dict:
    client = OandaClient()
    if not client.enabled:
        return {
            "enabled": False,
            "last_close": None,
            "prior_day_high": None,
            "prior_day_low": None,
            "atr_h1_14": None,
            "error": None,
        }

    try:
        candles_raw = client.fetch_candles("USD_CAD", "H1", 120)
    except Exception as exc:
        LOGGER.warning("OANDA context unavailable: %s", exc)
        return {
            "enabled": False,
            "last_close": None,
            "prior_day_high": None,
            "prior_day_low": None,
            "atr_h1_14": None,
            "error": str(exc),
        }
    candles = []
    for candle in candles_raw:
        parsed = _parse_candle(candle)
        if parsed:
            candles.append(parsed)

    if len(candles) < 2:
        LOGGER.warning("OANDA context unavailable (insufficient candles).")
        return {
            "enabled": False,
            "last_close": None,
            "prior_day_high": None,
            "prior_day_low": None,
            "atr_h1_14": None,
            "error": "insufficient candles",
        }

    last_close = candles[-1]["close"]
    prior_day_high, prior_day_low = _prior_day_high_low(candles)
    atr = _atr(candles, period=14)

    return {
        "enabled": True,
        "last_close": last_close,
        "prior_day_high": prior_day_high,
        "prior_day_low": prior_day_low,
        "atr_h1_14": atr,
        "error": None,
    }
