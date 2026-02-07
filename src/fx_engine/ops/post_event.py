from __future__ import annotations

import json
import logging
import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from fx_engine.config import pairs as pairs_config
from fx_engine.config import thresholds
from fx_engine.core import volatility as vol_core
from fx_engine.core.structure import Candle
from fx_engine.data.forexfactory_client import ForexFactoryClient, ForexFactoryEvent
from fx_engine.data.oanda_client import OandaClient
from fx_engine.models.schemas import EconomicEvent

LOGGER = logging.getLogger(__name__)
ET_TZ = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class SurpriseMetrics:
    surprise: float | None
    surprise_pct: float | None
    meaningful: bool
    status: str | None


@dataclass(frozen=True)
class ReactionMetrics:
    return_5m_pips: float | None
    return_15m_pips: float | None
    move_5m_in_atr: float | None
    move_15m_in_atr: float | None
    direction: str | None


@dataclass(frozen=True)
class PostEventEvaluation:
    message: str | None
    reason: str | None
    surprise: SurpriseMetrics | None
    reaction: ReactionMetrics | None
    reaction_only_message: str | None = None


def evaluate_post_event(
    *,
    pair: str,
    event: EconomicEvent,
    ff: ForexFactoryClient,
    oanda: OandaClient,
    reaction_only: bool = False,
) -> PostEventEvaluation:
    event_time = _parse_event_time(event.time_local_iso)
    if event_time is None:
        return PostEventEvaluation(
            message=None,
            reason="event_time_missing",
            surprise=None,
            reaction=None,
        )

    snapshot = _load_event_snapshot(pair=pair, event=event)
    matched = _fetch_matching_event(ff, event)
    forecast = matched.forecast if matched is not None else event.forecast
    if forecast is None and snapshot:
        forecast = snapshot.get("forecast")
    actual = matched.actual if matched is not None else event.actual
    previous = matched.previous if matched is not None else event.previous
    if previous is None and snapshot:
        previous = snapshot.get("previous")

    surprise = _compute_surprise(actual=actual, forecast=forecast)

    pair_cfg = pairs_config.get_pair_config(pair)
    reaction, reaction_reason = _measure_reaction(
        oanda=oanda,
        pair=pair,
        event_time=event_time,
        pip_multiplier=int(pair_cfg.pip_multiplier),
    )

    if reaction_reason in {"too_early", "window_invalid"}:
        return PostEventEvaluation(
            message=None,
            reason=reaction_reason,
            surprise=surprise,
            reaction=reaction,
            reaction_only_message=None,
        )

    move_5m = reaction.move_5m_in_atr if reaction is not None else None
    move_15m = reaction.move_15m_in_atr if reaction is not None else None
    if move_15m is None:
        return PostEventEvaluation(
            message=None,
            reason="reaction_unavailable",
            surprise=surprise,
            reaction=reaction,
            reaction_only_message=None,
        )

    fast_min = float(getattr(thresholds, "POST_EVENT_MOVE_ATR_FAST_MIN", 0.20))
    move_min = float(thresholds.POST_EVENT_MOVE_ATR_MIN)
    fast_impulse = move_5m is not None and move_5m >= fast_min
    confirmed_impulse = move_15m >= move_min
    if not (fast_impulse or confirmed_impulse):
        return PostEventEvaluation(
            message=None,
            reason="move_below_threshold",
            surprise=surprise,
            reaction=reaction,
            reaction_only_message=None,
        )

    if actual is None or forecast is None:
        if reaction_only and move_15m >= float(getattr(thresholds, "POST_EVENT_REACTION_ONLY_ATR_MIN", 0.40)):
            return PostEventEvaluation(
                message=None,
                reason="reaction_only",
                surprise=surprise,
                reaction=reaction,
                reaction_only_message=_format_reaction_only_message(
                    pair=pair,
                    event=event,
                    reaction=reaction,
                ),
            )
        return PostEventEvaluation(
            message=None,
            reason="actual_not_available",
            surprise=surprise,
            reaction=reaction,
            reaction_only_message=None,
        )

    if surprise.meaningful:
        alert_label = "POST-EVENT CONFIRMATION"
    else:
        alert_label = "REACTION WITHOUT SURPRISE"

    message = _format_post_event_message(
        label=alert_label,
        pair=pair,
        event=event,
        forecast=forecast,
        actual=actual,
        surprise=surprise,
        reaction=reaction,
    )

    return PostEventEvaluation(
        message=message,
        reason=alert_label.lower().replace(" ", "_"),
        surprise=surprise,
        reaction=reaction,
        reaction_only_message=None,
    )


def _parse_event_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except Exception:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ET_TZ)
    return parsed


def _fetch_matching_event(
    ff: ForexFactoryClient,
    event: EconomicEvent,
) -> ForexFactoryEvent | None:
    try:
        events, _ = ff.fetch_events_with_meta(
            days_ahead=int(thresholds.DAILY_OUTLOOK_LOOKAHEAD_DAYS),
            force_live=True,
            include_past=True,
        )
    except Exception as exc:
        LOGGER.warning("Post-event calendar refresh failed: %s", exc)
        return None

    target_time = _parse_event_time(event.time_local_iso)
    candidates = [
        e
        for e in events
        if e.currency == event.currency and e.name == event.name
    ]
    if not candidates:
        return None
    if target_time is None:
        return candidates[0]

    def score(e: ForexFactoryEvent) -> float:
        return abs((e.datetime_et - target_time).total_seconds())

    best = sorted(candidates, key=score)[0]
    if score(best) > 6 * 3600:
        return None
    return best


def _compute_surprise(*, actual: float | None, forecast: float | None) -> SurpriseMetrics:
    if actual is None:
        return SurpriseMetrics(
            surprise=None,
            surprise_pct=None,
            meaningful=False,
            status="actual_not_available",
        )
    if forecast is None:
        return SurpriseMetrics(
            surprise=None,
            surprise_pct=None,
            meaningful=False,
            status="forecast_not_available",
        )

    diff = float(actual) - float(forecast)
    pct = None
    denom = abs(float(forecast))
    if denom > 0:
        pct = abs(diff) / denom

    abs_thresh = float(getattr(thresholds, "POST_EVENT_SURPRISE_ABS_MIN", 0.1))
    pct_thresh = float(getattr(thresholds, "POST_EVENT_SURPRISE_PCT_MIN", 0.25))
    meaningful = abs(diff) >= max(abs_thresh, (denom * pct_thresh))

    return SurpriseMetrics(
        surprise=diff,
        surprise_pct=pct,
        meaningful=meaningful,
        status=None,
    )


def _measure_reaction(
    *,
    oanda: OandaClient,
    pair: str,
    event_time: datetime,
    pip_multiplier: int,
) -> tuple[ReactionMetrics, str | None]:
    event_time_utc = event_time.astimezone(timezone.utc)
    now_utc = datetime.now(timezone.utc)

    offsets = list(getattr(thresholds, "POST_EVENT_RECHECK_MINUTES", [2]))
    min_offset = min((int(v) for v in offsets if v is not None), default=0)
    if now_utc < (event_time_utc + timedelta(minutes=min_offset)):
        LOGGER.info(
            "Post-event too early; skipping OANDA fetch: pair=%s event_time=%s now=%s",
            pair,
            event_time_utc.isoformat(),
            now_utc.isoformat(),
        )
        return ReactionMetrics(None, None, None, None, None), "too_early"

    from_utc = event_time_utc - timedelta(minutes=10)
    to_utc = event_time_utc + timedelta(minutes=20)
    from_utc = min(from_utc, now_utc - timedelta(minutes=1))
    to_utc = min(to_utc, now_utc)
    if from_utc >= to_utc:
        LOGGER.debug(
            "Post-event window invalid; skipping OANDA fetch: pair=%s from=%s to=%s",
            pair,
            from_utc.isoformat(),
            to_utc.isoformat(),
        )
        return ReactionMetrics(None, None, None, None, None), "window_invalid"

    since = from_utc
    try:
        candles = oanda.get_candles(pair, "M5", count=12, since=since)
    except Exception as exc:
        LOGGER.warning("Post-event OANDA M5 fetch failed: %s", exc)
        return ReactionMetrics(None, None, None, None, None), "reaction_unavailable"

    if not candles:
        return ReactionMetrics(None, None, None, None, None), "reaction_unavailable"

    candles_sorted = sorted(candles, key=lambda c: c.time)
    base_candidates = [c for c in candles_sorted if c.time <= event_time_utc]
    base = base_candidates[-1] if base_candidates else candles_sorted[0]

    def first_after(target: datetime) -> float | None:
        for c in candles_sorted:
            if c.time >= target:
                return c.close
        return None

    close_5m = first_after(event_time_utc + timedelta(minutes=5))
    close_15m = first_after(event_time_utc + timedelta(minutes=15))

    if close_5m is None or close_15m is None:
        return ReactionMetrics(None, None, None, None, None), "reaction_unavailable"

    ret_5m = (close_5m - base.close) * pip_multiplier
    ret_15m = (close_15m - base.close) * pip_multiplier
    direction = "up" if ret_15m >= 0 else "down"

    atr_pips = _fetch_atr_pips(oanda=oanda, pair=pair, pip_multiplier=pip_multiplier)
    move_15m_in_atr = None
    move_5m_in_atr = None
    if atr_pips is not None and atr_pips > 0:
        move_15m_in_atr = abs(ret_15m) / atr_pips
        move_5m_in_atr = abs(ret_5m) / atr_pips

    return ReactionMetrics(
        return_5m_pips=ret_5m,
        return_15m_pips=ret_15m,
        move_5m_in_atr=move_5m_in_atr,
        move_15m_in_atr=move_15m_in_atr,
        direction=direction,
    ), None


def sanity_check_post_event_guardrails() -> dict[str, object]:
    class _StubOanda:
        def __init__(self) -> None:
            self.calls: list[tuple] = []

        def get_candles(self, instrument, granularity, count, *, since=None, price="M"):
            self.calls.append((instrument, granularity, count, since, price))
            return []

    now_utc = datetime.now(timezone.utc)
    future_event = now_utc + timedelta(minutes=10)
    stub_future = _StubOanda()
    _, future_reason = _measure_reaction(
        oanda=stub_future,
        pair="USD_CAD",
        event_time=future_event,
        pip_multiplier=10000,
    )

    past_event = now_utc - timedelta(minutes=30)
    stub_past = _StubOanda()
    _, past_reason = _measure_reaction(
        oanda=stub_past,
        pair="USD_CAD",
        event_time=past_event,
        pip_multiplier=10000,
    )

    return {
        "future_reason": future_reason,
        "future_oanda_called": bool(stub_future.calls),
        "past_reason": past_reason,
        "past_oanda_called": bool(stub_past.calls),
    }


def _fetch_atr_pips(*, oanda: OandaClient, pair: str, pip_multiplier: int) -> float | None:
    try:
        daily = oanda.get_candles(pair, "D", count=int(thresholds.ATR_PERIODS) + 5)
    except Exception as exc:
        LOGGER.warning("Post-event OANDA daily fetch failed: %s", exc)
        return None
    if not daily:
        return None

    candles = [
        Candle(
            time=c.time,
            open=c.open,
            high=c.high,
            low=c.low,
            close=c.close,
        )
        for c in daily
    ]
    atr_value = vol_core.atr(candles, periods=int(thresholds.ATR_PERIODS))
    if atr_value is None:
        return None
    return atr_value * pip_multiplier


def _format_post_event_message(
    *,
    label: str,
    pair: str,
    event: EconomicEvent,
    forecast: float | None,
    actual: float | None,
    surprise: SurpriseMetrics,
    reaction: ReactionMetrics,
) -> str:
    pair_text = pair.replace("_", "/")
    forecast_text = "n/a" if forecast is None else f"{float(forecast):.2f}"
    if actual is None:
        actual_text = "actual_not_available"
    else:
        actual_text = f"{float(actual):.2f}"

    surprise_text = "n/a"
    if surprise.surprise is not None:
        surprise_text = f"{surprise.surprise:+.2f}"
        if surprise.surprise_pct is not None:
            surprise_text += f" ({surprise.surprise_pct * 100:.1f}%)"
    elif surprise.status:
        surprise_text = surprise.status

    ret5 = "n/a" if reaction.return_5m_pips is None else f"{reaction.return_5m_pips:+.1f}p"
    ret15 = "n/a" if reaction.return_15m_pips is None else f"{reaction.return_15m_pips:+.1f}p"
    move5_atr = "n/a" if reaction.move_5m_in_atr is None else f"{reaction.move_5m_in_atr:.2f} ATR"
    move15_atr = "n/a" if reaction.move_15m_in_atr is None else f"{reaction.move_15m_in_atr:.2f} ATR"
    direction = reaction.direction or "n/a"

    lines: list[str] = []
    lines.append(f"FX {label} (Post-Event, Not a Prediction)")
    lines.append(f"Pair: {pair_text} | Direction: {direction}")
    lines.append(
        "Event: "
        f"{event.currency} | {event.name} | {event.impact} | {event.time_local_iso}"
    )
    lines.append(f"Forecast: {forecast_text} | Actual: {actual_text} | Surprise: {surprise_text}")
    lines.append(f"Reaction: 5m={ret5} ({move5_atr}) | 15m={ret15} ({move15_atr})")
    return "\n".join(lines).strip()


def _format_reaction_only_message(
    *,
    pair: str,
    event: EconomicEvent,
    reaction: ReactionMetrics,
) -> str:
    pair_text = pair.replace("_", "/")
    ret5 = "n/a" if reaction.return_5m_pips is None else f"{reaction.return_5m_pips:+.1f}p"
    ret15 = "n/a" if reaction.return_15m_pips is None else f"{reaction.return_15m_pips:+.1f}p"
    move5_atr = "n/a" if reaction.move_5m_in_atr is None else f"{reaction.move_5m_in_atr:.2f} ATR"
    move15_atr = "n/a" if reaction.move_15m_in_atr is None else f"{reaction.move_15m_in_atr:.2f} ATR"
    direction = reaction.direction or "n/a"

    lines: list[str] = []
    lines.append("FX REACTION-ONLY (Post-Event, No Surprise Data)")
    lines.append(f"Pair: {pair_text} | Direction: {direction}")
    lines.append(
        "Event: "
        f"{event.currency} | {event.name} | {event.impact} | {event.time_local_iso}"
    )
    lines.append(f"Reaction: 5m={ret5} ({move5_atr}) | 15m={ret15} ({move15_atr})")
    return "\n".join(lines).strip()


def format_reaction_replay_message(
    *,
    pair: str,
    event_time: datetime,
    reaction: ReactionMetrics,
) -> str:
    pair_text = pair.replace("_", "/")
    ret5 = "n/a" if reaction.return_5m_pips is None else f"{reaction.return_5m_pips:+.1f}p"
    ret15 = "n/a" if reaction.return_15m_pips is None else f"{reaction.return_15m_pips:+.1f}p"
    move5_atr = "n/a" if reaction.move_5m_in_atr is None else f"{reaction.move_5m_in_atr:.2f} ATR"
    move15_atr = "n/a" if reaction.move_15m_in_atr is None else f"{reaction.move_15m_in_atr:.2f} ATR"
    direction = reaction.direction or "n/a"

    lines: list[str] = []
    lines.append("FX REACTION REPLAY (Post-Event, No Surprise Data)")
    lines.append(f"Pair: {pair_text} | Direction: {direction}")
    lines.append(f"Replay time: {event_time.isoformat()}")
    lines.append(f"Reaction: 5m={ret5} ({move5_atr}) | 15m={ret15} ({move15_atr})")
    return "\n".join(lines).strip()


def _snapshot_key(*, pair: str, event: EconomicEvent) -> str:
    raw = f"{pair}|{event.currency}|{event.name}|{event.time_local_iso}|{event.impact}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _snapshot_path(*, pair: str, event: EconomicEvent) -> Path:
    return Path("data/event_snapshots") / f"{_snapshot_key(pair=pair, event=event)}.json"


def write_event_snapshot(*, pair: str, event: EconomicEvent) -> Path | None:
    path = _snapshot_path(pair=pair, event=event)
    payload = {
        "pair": pair,
        "name": event.name,
        "currency": event.currency,
        "impact": event.impact,
        "time_local_iso": event.time_local_iso,
        "forecast": event.forecast,
        "previous": event.previous,
        "actual": event.actual,
        "saved_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path
    except Exception as exc:
        LOGGER.warning("Failed to write event snapshot: %s", exc)
        return None


def _load_event_snapshot(*, pair: str, event: EconomicEvent) -> dict | None:
    path = _snapshot_path(pair=pair, event=event)
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8") or "{}")
        return payload if isinstance(payload, dict) else None
    except Exception:
        return None
