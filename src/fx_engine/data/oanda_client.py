from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import requests


@dataclass(frozen=True)
class OandaCandle:
    time: datetime
    open: float
    high: float
    low: float
    close: float


@dataclass(frozen=True)
class OandaPricing:
    bid: float
    ask: float
    mid: float


class OandaClient:
    def __init__(
        self,
        *,
        token: str | None = None,
        account_id: str | None = None,
        env: str | None = None,
        timeout_sec: int = 15,
    ) -> None:
        self._token = token or os.getenv("OANDA_TOKEN")
        self._account_id = account_id or os.getenv("OANDA_ACCOUNT_ID")
        self._env = (env or os.getenv("OANDA_ENV", "practice")).strip().lower()
        self._timeout_sec = timeout_sec
        self._base_url = (
            "https://api-fxtrade.oanda.com"
            if self._env == "live"
            else "https://api-fxpractice.oanda.com"
        )

    @property
    def enabled(self) -> bool:
        return bool(self._token and self._account_id)

    def _request(self, path: str, *, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.enabled:
            raise RuntimeError("OANDA credentials are not configured (OANDA_TOKEN/OANDA_ACCOUNT_ID).")

        url = f"{self._base_url}{path}"
        headers = {"Authorization": f"Bearer {self._token}"}
        backoffs = [0.5, 1.0, 2.0]
        last_exc: Exception | None = None
        for attempt in range(len(backoffs) + 1):
            try:
                resp = requests.get(url, headers=headers, params=params, timeout=self._timeout_sec)
                status = resp.status_code
                if status == 429 or status >= 500:
                    raise RuntimeError(f"OANDA transient HTTP {status}")
                if status < 200 or status >= 300:
                    raise RuntimeError(f"OANDA request failed: HTTP {status}: {resp.text[:200]}")
                return resp.json()
            except Exception as exc:  # requests + json errors
                last_exc = exc
                if attempt < len(backoffs):
                    time.sleep(backoffs[attempt])
                    continue
                break
        raise RuntimeError(f"OANDA request failed after retries: {last_exc}")

    def get_candles(
        self,
        instrument: str,
        granularity: str,
        count: int,
        *,
        since: datetime | None = None,
        price: str = "M",
    ) -> list[OandaCandle]:
        params: dict[str, Any] = {"granularity": granularity, "count": count, "price": price}
        if since is not None:
            params["from"] = since.replace(microsecond=0).isoformat()
        payload = self._request(f"/v3/instruments/{instrument}/candles", params=params)
        candles_raw = payload.get("candles", []) or []
        out: list[OandaCandle] = []
        for candle in candles_raw:
            parsed = _parse_candle_mid(candle)
            if parsed is not None:
                out.append(parsed)
        return out

    def get_pricing(self, instrument: str) -> OandaPricing:
        payload = self._request(
            f"/v3/accounts/{self._account_id}/pricing",
            params={"instruments": instrument},
        )
        prices = payload.get("prices", []) or []
        if not prices:
            raise RuntimeError("OANDA pricing payload missing prices.")
        pricing = prices[0]
        bid = _mean_price(pricing.get("bids") or [], "price")
        ask = _mean_price(pricing.get("asks") or [], "price")
        if bid is None or ask is None:
            raise RuntimeError("OANDA pricing payload missing bid/ask.")
        return OandaPricing(bid=bid, ask=ask, mid=(bid + ask) / 2.0)


def _parse_candle_mid(candle: dict[str, Any]) -> OandaCandle | None:
    if not candle.get("complete", True):
        return None
    try:
        dt = _parse_oanda_time(str(candle["time"]))
        o = _avg_price_component(candle, "o")
        h = _avg_price_component(candle, "h")
        l = _avg_price_component(candle, "l")
        c = _avg_price_component(candle, "c")
        if o is None or h is None or l is None or c is None:
            return None
        return OandaCandle(
            time=dt,
            open=o,
            high=h,
            low=l,
            close=c,
        )
    except Exception:
        return None


def _mean_price(levels: list[dict[str, Any]], key: str) -> float | None:
    values: list[float] = []
    for item in levels:
        try:
            values.append(float(item[key]))
        except Exception:
            continue
    if not values:
        return None
    return sum(values) / len(values)


_TZ_RE = re.compile(r"^(?P<base>.+?)(?P<frac>\.\d+)?(?P<tz>Z|[+-]\d{2}:\d{2})$")


def _parse_oanda_time(value: str) -> datetime:
    """
    OANDA timestamps commonly use nanosecond precision (9 digits), e.g.:
    2026-02-05T13:30:00.000000000Z

    Python's datetime.fromisoformat supports up to 6 digits, so we trim.
    """

    s = str(value or "")
    m = _TZ_RE.match(s)
    if not m:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))

    base = m.group("base")
    frac = m.group("frac") or ""
    tz = m.group("tz")
    if tz == "Z":
        tz = "+00:00"

    if frac:
        digits = frac[1:]
        digits = (digits + "000000")[:6]
        frac = "." + digits

    return datetime.fromisoformat(base + frac + tz)


def _avg_price_component(candle: dict[str, Any], key: str) -> float | None:
    """
    Prefer bid/ask average if present; otherwise fall back to mid.
    """

    bid = (candle.get("bid") or {}).get(key)
    ask = (candle.get("ask") or {}).get(key)
    if bid is not None and ask is not None:
        try:
            return (float(bid) + float(ask)) / 2.0
        except Exception:
            return None

    mid = (candle.get("mid") or {}).get(key)
    if mid is not None:
        try:
            return float(mid)
        except Exception:
            return None
    return None
