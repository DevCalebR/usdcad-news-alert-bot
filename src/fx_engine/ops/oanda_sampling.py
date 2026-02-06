from __future__ import annotations

import bisect
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fx_engine.data.oanda_client import OandaClient


@dataclass(frozen=True)
class OandaSamplingError(Exception):
    message: str

    def __str__(self) -> str:  # pragma: no cover
        return self.message


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def fetch_mid_at_times(
    pair: str,
    *,
    times_utc: list[datetime],
    granularity: str = "M1",
    oanda: OandaClient | None = None,
) -> dict[datetime, float]:
    """
    Fetch a single candle window and sample mid close prices at the requested times.

    Strategy:
    - Fetch candles from min(times)-2m to max(times)+2m.
    - For each requested time:
      - Prefer the latest candle time <= requested time (if within 2 minutes).
      - Otherwise pick the nearest candle within 2 minutes.
    """

    if not times_utc:
        return {}

    oanda = oanda or OandaClient()
    if not oanda.enabled:
        raise OandaSamplingError("oanda_credentials_missing")

    req_times = [_as_utc(t) for t in times_utc]
    start = min(req_times) - timedelta(minutes=2)
    end = max(req_times) + timedelta(minutes=2)
    minutes = int((end - start).total_seconds() / 60.0) + 1
    count = max(1, min(5000, minutes))

    try:
        candles = oanda.get_candles(pair, granularity, count, since=start, price="MBA")
    except Exception as exc:
        raise OandaSamplingError(f"oanda_candles_failed:{exc}") from exc

    if not candles:
        return {}

    times: list[datetime] = []
    prices: list[float] = []
    for c in sorted(candles, key=lambda x: x.time):
        times.append(_as_utc(c.time))
        prices.append(float(c.close))

    out: dict[datetime, float] = {}
    max_diff = timedelta(minutes=2)

    for req in req_times:
        # rightmost candle <= req
        idx = bisect.bisect_right(times, req) - 1
        chosen_idx: int | None = None

        if idx >= 0:
            diff = req - times[idx]
            if diff <= max_diff:
                chosen_idx = idx

        if chosen_idx is None:
            # nearest within 2 minutes (either side)
            candidates: list[int] = []
            if idx >= 0:
                candidates.append(idx)
            if idx + 1 < len(times):
                candidates.append(idx + 1)
            best: tuple[timedelta, datetime, int] | None = None
            for cand in candidates:
                diff = abs(times[cand] - req)
                if diff <= max_diff:
                    tup = (diff, times[cand], cand)
                    if best is None or tup < best:
                        best = tup
            if best is not None:
                chosen_idx = best[2]

        if chosen_idx is not None:
            # Preserve the original requested time as the key for deterministic downstream labeling.
            out[req] = prices[chosen_idx]

    return out

