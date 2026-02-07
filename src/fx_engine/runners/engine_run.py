from __future__ import annotations

import argparse
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from fx_engine.config import pairs as pairs_config
from fx_engine.config import thresholds
from fx_engine.core import catalyst as catalyst_core
from fx_engine.core import decision as decision_core
from fx_engine.core import regime as regime_core
from fx_engine.core import structure as structure_core
from fx_engine.core import volatility as vol_core
from fx_engine.data.fred_client import FredClient
from fx_engine.data.forexfactory_client import ForexFactoryClient
from fx_engine.data.oanda_client import OandaClient
from fx_engine.models.schemas import (
    CatalystState,
    DecisionState,
    EngineResult,
    EconomicEvent,
    RegimeState,
    StructureState,
    VolatilityState,
)

LOGGER = logging.getLogger(__name__)


def _parse_instrument(instrument: str) -> tuple[str, str]:
    parts = str(instrument or "").split("_")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise ValueError(f"Invalid OANDA instrument: {instrument!r}")
    return parts[0].upper(), parts[1].upper()


def _engine_log_path(now_local: datetime) -> Path:
    date_str = now_local.strftime("%Y-%m-%d")
    return Path("data/engine_logs") / f"{date_str}.jsonl"


def _append_jsonl(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    with path.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def _unavailable_structure(*, error: str) -> StructureState:
    return StructureState(available=False, error=error, weekly_bias="neutral", warnings=["structure_unavailable"])


def _unavailable_volatility(*, pip_multiplier: int, max_spread_pips: float, error: str) -> VolatilityState:
    return VolatilityState(
        available=False,
        error=error,
        pip_multiplier=pip_multiplier,
        max_spread_pips=max_spread_pips,
        extension_atr_max=thresholds.EXTENSION_ATR_MAX,
        filters=[],
        warnings=["volatility_unavailable"],
    )


def _unavailable_catalyst(*, relevance_threshold: float, error: str) -> CatalystState:
    return CatalystState(
        available=False,
        error=error,
        calendar_source="unavailable",
        calendar_source_age_minutes=None,
        lookahead_hours=thresholds.CATALYST_LOOKAHEAD_HOURS,
        relevance_threshold=relevance_threshold,
        next_event=None,
        relevance_score=0.0,
        within_blackout_window=False,
        warnings=["calendar_unavailable"],
    )


def _unavailable_regime(*, base: str, quote: str, error: str) -> RegimeState:
    return RegimeState(
        available=False,
        error=error,
        base_currency=base,
        quote_currency=quote,
        lookback_trend_observations=thresholds.LOOKBACK_TREND_OBSERVATIONS,
        flat_threshold=thresholds.REL_SLOPE_FLAT_THRESHOLD,
        score_threshold=thresholds.REGIME_SCORE_THRESHOLD,
        base_pressure=0.0,
        quote_pressure=0.0,
        regime="Neutral_transition",
        confidence=0.0,
        drivers=[],
        warnings=["regime_unavailable"],
    )


def run_engine_once(pairs: list[str] | None = None) -> list[EngineResult]:
    tz_name = os.getenv("TIMEZONE", "America/New_York")
    tz = ZoneInfo(tz_name)
    now_local = datetime.now(tz)
    now_utc = datetime.now(timezone.utc)

    instruments = pairs if pairs is not None else pairs_config.list_instruments()
    oanda = OandaClient()
    fred = FredClient()
    ff = ForexFactoryClient()

    results: list[EngineResult] = []

    for instrument in instruments:
        try:
            base, quote = _parse_instrument(instrument)
        except Exception as exc:
            LOGGER.warning("Skipping invalid instrument %s: %s", instrument, exc)
            continue

        pair_cfg = pairs_config.get_pair_config(instrument)
        max_spread = (
            float(pair_cfg.max_spread_pips)
            if pair_cfg.max_spread_pips is not None
            else float(thresholds.MAX_SPREAD_PIPS)
        )

        regime_state: RegimeState
        structure_state: StructureState
        catalyst_state: CatalystState
        volatility_state: VolatilityState
        decision_state: DecisionState

        # Regime
        try:
            regime_state = regime_core.compute_regime_state(
                pair=instrument,
                base_currency=base,
                quote_currency=quote,
                fred=fred,
            )
        except Exception as exc:
            regime_state = _unavailable_regime(base=base, quote=quote, error=str(exc))

        # Structure (weekly)
        try:
            weekly_raw = oanda.get_candles(instrument, "W", 400)
            weekly = [
                structure_core.Candle(
                    time=c.time,
                    open=c.open,
                    high=c.high,
                    low=c.low,
                    close=c.close,
                )
                for c in weekly_raw
            ]
            structure_state = structure_core.compute_structure_state(weekly)
        except Exception as exc:
            structure_state = _unavailable_structure(error=str(exc))

        # Pricing + daily volatility
        try:
            pricing_raw = oanda.get_pricing(instrument)
            pricing = vol_core.Pricing(
                bid=pricing_raw.bid,
                ask=pricing_raw.ask,
                mid=pricing_raw.mid,
            )
            daily_raw = oanda.get_candles(instrument, "D", 250)
            daily = [
                structure_core.Candle(
                    time=c.time,
                    open=c.open,
                    high=c.high,
                    low=c.low,
                    close=c.close,
                )
                for c in daily_raw
            ]
            volatility_state = vol_core.compute_volatility_state(
                pip_multiplier=int(pair_cfg.pip_multiplier),
                max_spread_pips=max_spread,
                extension_atr_max=thresholds.EXTENSION_ATR_MAX,
                pricing=pricing,
                daily_candles=daily,
                structure=structure_state,
                atr_periods=thresholds.ATR_PERIODS,
            )
        except Exception as exc:
            volatility_state = _unavailable_volatility(
                pip_multiplier=int(pair_cfg.pip_multiplier),
                max_spread_pips=max_spread,
                error=str(exc),
            )

        # Catalyst (FF calendar + relevance scoring)
        try:
            catalyst_state = catalyst_core.compute_catalyst_state(
                pair=instrument,
                base_currency=base,
                quote_currency=quote,
                regime=regime_state,
                ff=ff,
                pair_cfg=pair_cfg,
                relevance_threshold=thresholds.RELEVANCE_THRESHOLD,
                lookahead_hours=thresholds.CATALYST_LOOKAHEAD_HOURS,
            )
        except Exception as exc:
            catalyst_state = _unavailable_catalyst(relevance_threshold=thresholds.RELEVANCE_THRESHOLD, error=str(exc))

        # Decision
        decision_state = decision_core.should_alert(
            regime=regime_state,
            structure=structure_state,
            catalyst=catalyst_state,
            volatility=volatility_state,
        )

        result = EngineResult(
            timestamp=now_utc,
            pair=instrument,
            base_currency=base,
            quote_currency=quote,
            regime=regime_state,
            structure=structure_state,
            catalyst=catalyst_state,
            volatility=volatility_state,
            decision=decision_state,
        )
        results.append(result)

        try:
            _append_jsonl(_engine_log_path(now_local), result.model_dump(mode="json"))
        except Exception as exc:
            LOGGER.warning("Engine log write failed for %s: %s", instrument, exc)

    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="FX engine runner")
    parser.add_argument(
        "--simulate-post-event",
        action="store_true",
        help="Simulate post-event evaluation using the most recent past medium/high event per pair.",
    )
    parser.add_argument(
        "--from-logs",
        action="store_true",
        help="Replay post-event simulation from data/engine_logs/*.jsonl (newest first).",
    )
    parser.add_argument(
        "--simulate-days-back",
        type=int,
        default=30,
        help="How many days of engine logs to scan for post-event simulation (default: 30).",
    )
    parser.add_argument(
        "--simulate-reaction-only",
        action="store_true",
        help="Print reaction-only output when actual/forecast are unavailable.",
    )
    parser.add_argument(
        "--simulate-reaction-at",
        type=str,
        help="Replay reaction measurement at a specific ISO timestamp (no surprise data).",
    )
    parser.add_argument(
        "--find-largest-moves",
        action="store_true",
        help="Scan recent M5 candles and print largest 15m moves per pair.",
    )
    parser.add_argument(
        "--days-back",
        type=int,
        default=7,
        help="Days back for --find-largest-moves (default: 7).",
    )
    parser.add_argument(
        "--attribute-reaction-at",
        type=str,
        help="Attribute a reaction at a specific ISO timestamp to calendar events.",
    )
    parser.add_argument(
        "--pair",
        type=str,
        help="Pair to target for attribution (e.g., USD_CAD).",
    )
    parser.add_argument(
        "--attribute-top-moves",
        action="store_true",
        help="Attribute top moves per pair using recent M5 data.",
    )
    parser.add_argument(
        "--top-k",
        type=int,
        default=5,
        help="How many top moves per pair to attribute (default: 5).",
    )
    parser.add_argument(
        "--window-minutes",
        type=int,
        default=120,
        help="Attribution window in minutes (default: 120).",
    )
    parser.add_argument(
        "--mode",
        choices=["strict", "extended"],
        default="strict",
        help="Attribution mode: strict (base/quote only) or extended (include high-impact fallback).",
    )
    args = parser.parse_args()

    def _compute_top_moves(
        *,
        instrument: str,
        days_back: int,
        top_k: int,
        oanda: OandaClient,
    ) -> list[dict]:
        pair_cfg = pairs_config.get_pair_config(instrument)
        pip_multiplier = int(pair_cfg.pip_multiplier)
        now_utc = datetime.now(timezone.utc)
        since = now_utc - timedelta(days=days_back)
        candles = oanda.get_candles(
            instrument,
            "M5",
            count=min(5000, int(days_back * 24 * 12) + 12),
            since=since,
        )
        if len(candles) < 4:
            return []

        daily = oanda.get_candles(instrument, "D", count=int(thresholds.ATR_PERIODS) + 5)
        if not daily:
            return []
        daily_candles = [
            structure_core.Candle(
                time=c.time,
                open=c.open,
                high=c.high,
                low=c.low,
                close=c.close,
            )
            for c in daily
        ]
        atr_value = vol_core.atr(daily_candles, periods=int(thresholds.ATR_PERIODS))
        if atr_value is None:
            return []
        atr_pips = atr_value * pip_multiplier
        if atr_pips <= 0:
            return []

        candles_sorted = sorted(candles, key=lambda c: c.time)
        moves: list[dict] = []
        for idx in range(len(candles_sorted) - 3):
            c0 = candles_sorted[idx]
            c3 = candles_sorted[idx + 3]
            move_pips = (c3.close - c0.close) * pip_multiplier
            move_atr = abs(move_pips) / atr_pips
            moves.append(
                {
                    "time_utc": c0.time,
                    "move_pips": move_pips,
                    "move_atr": move_atr,
                    "direction": "up" if move_pips >= 0 else "down",
                }
            )
        moves_sorted = sorted(moves, key=lambda item: item["move_atr"], reverse=True)
        return moves_sorted[: max(1, top_k)]

    if args.find_largest_moves:
        oanda = OandaClient()
        days_back = max(1, int(args.days_back or 7))
        for instrument in pairs_config.list_instruments():
            try:
                moves = _compute_top_moves(
                    instrument=instrument,
                    days_back=days_back,
                    top_k=5,
                    oanda=oanda,
                )
            except Exception as exc:
                print(f"[{instrument}] OANDA fetch failed: {exc}")
                continue
            if not moves:
                print(f"[{instrument}] Not enough M5 candles to compute 15m moves.")
                continue
            print(f"[{instrument}] Top 5 |15m| moves (last {days_back}d):")
            for rank, item in enumerate(moves, start=1):
                ts = item["time_utc"]
                move_pips = item["move_pips"]
                abs_atr = item["move_atr"]
                direction = item["direction"]
                print(
                    f"  {rank}. {ts.isoformat()} | {move_pips:+.1f}p | {abs_atr:.2f} ATR | {direction}"
                )
        raise SystemExit(0)

    if args.simulate_reaction_at:
        from fx_engine.ops import post_event as post_event_ops

        try:
            event_time = datetime.fromisoformat(str(args.simulate_reaction_at))
        except Exception as exc:
            raise SystemExit(f"Invalid --simulate-reaction-at timestamp: {exc}")
        if event_time.tzinfo is None:
            event_time = event_time.replace(tzinfo=ZoneInfo("America/New_York"))

        oanda = OandaClient()
        fast_min = float(getattr(thresholds, "POST_EVENT_MOVE_ATR_FAST_MIN", 0.20))
        move_min = float(getattr(thresholds, "POST_EVENT_MOVE_ATR_MIN", 0.30))
        for instrument in pairs_config.list_instruments():
            pair_cfg = pairs_config.get_pair_config(instrument)
            reaction, reason = post_event_ops._measure_reaction(
                oanda=oanda,
                pair=instrument,
                event_time=event_time,
                pip_multiplier=int(pair_cfg.pip_multiplier),
            )
            move_5m = reaction.move_5m_in_atr if reaction else None
            move_15m = reaction.move_15m_in_atr if reaction else None
            if reason in {"too_early", "window_invalid", "reaction_unavailable"} or move_15m is None:
                print(f"[{instrument}] REACTION REPLAY suppressed: reason={reason}")
                continue
            if (move_5m is not None and move_5m >= fast_min) or (move_15m >= move_min):
                message = post_event_ops.format_reaction_replay_message(
                    pair=instrument,
                    event_time=event_time,
                    reaction=reaction,
                )
                print(message)
            else:
                print(
                    f"[{instrument}] REACTION REPLAY suppressed: move_5m_in_atr="
                    f"{move_5m if move_5m is not None else 'n/a'} move_15m_in_atr="
                    f"{move_15m if move_15m is not None else 'n/a'}"
                )
        raise SystemExit(0)

    if args.attribute_reaction_at:
        from fx_engine.ops import attribution as attribution_ops
        from fx_engine.ops import post_event as post_event_ops

        try:
            move_time = datetime.fromisoformat(str(args.attribute_reaction_at))
        except Exception as exc:
            raise SystemExit(f"Invalid --attribute-reaction-at timestamp: {exc}")
        if move_time.tzinfo is None:
            move_time = move_time.replace(tzinfo=timezone.utc)

        target_pairs = [args.pair] if args.pair else pairs_config.list_instruments()
        for instrument in target_pairs:
            pair_cfg = pairs_config.get_pair_config(instrument)
            reaction, reason = post_event_ops._measure_reaction(
                oanda=OandaClient(),
                pair=instrument,
                event_time=move_time,
                pip_multiplier=int(pair_cfg.pip_multiplier),
            )
            if reason in {"too_early", "window_invalid", "reaction_unavailable"} or reaction is None:
                print(f"[{instrument}] REACTION REPLAY suppressed: reason={reason}")
            else:
                print(
                    post_event_ops.format_reaction_replay_message(
                        pair=instrument,
                        event_time=move_time,
                        reaction=reaction,
                    )
                )

            candidates = attribution_ops.attribute_move_to_events(
                instrument,
                move_time,
                window_minutes=int(args.window_minutes or 120),
                max_candidates=5,
                mode=str(args.mode or "strict"),
            )
            diag = candidates.get("diagnostics") if isinstance(candidates, dict) else None
            if diag:
                sources = diag.get("calendar_sources") or []
                source_text = ", ".join(
                    f"{s.get('week')}:{s.get('calendar_source')}"
                    for s in sources
                    if isinstance(s, dict)
                )
                print(
                    f"[{instrument}] Attribution diagnostics: loaded_event_count={diag.get('loaded_event_count')} "
                    f"min_event_time_utc={diag.get('min_event_time_utc')} "
                    f"max_event_time_utc={diag.get('max_event_time_utc')} "
                    f"weeks={diag.get('calendar_weeks_loaded')} sources=[{source_text}]"
                )
            cand_list = candidates.get("candidates") if isinstance(candidates, dict) else []
            if not cand_list:
                print(f"[{instrument}] No candidate events within window.")
                continue
            print(f"[{instrument}] Top candidates:")
            for c in cand_list:
                surprise_text = "n/a"
                if c.get("surprise") is not None:
                    surprise_text = f"{c.get('surprise'):+.2f}"
                    if c.get("surprise_pct") is not None:
                        surprise_text += f" ({c.get('surprise_pct') * 100:.1f}%)"
                forecast = "n/a" if c.get("forecast") is None else f"{float(c.get('forecast')):.2f}"
                actual = "n/a" if c.get("actual") is None else f"{float(c.get('actual')):.2f}"
                print(
                    "  "
                    f"{c.get('name')} | {c.get('currency')} | {c.get('impact')} | "
                    f"{c.get('time_local_iso')} | Δ={c.get('delta_minutes'):.1f}m | "
                    f"score={c.get('score'):.2f} | forecast={forecast} actual={actual} surprise={surprise_text}"
                )
        raise SystemExit(0)

    if args.attribute_top_moves:
        from fx_engine.ops import attribution as attribution_ops

        days_back = max(1, int(args.days_back or 7))
        top_k = max(1, int(args.top_k or 5))
        oanda = OandaClient()
        for instrument in pairs_config.list_instruments():
            try:
                moves = _compute_top_moves(
                    instrument=instrument,
                    days_back=days_back,
                    top_k=top_k,
                    oanda=oanda,
                )
            except Exception as exc:
                print(f"[{instrument}] OANDA fetch failed: {exc}")
                continue
            if not moves:
                print(f"[{instrument}] No top moves available.")
                continue

            print(f"[{instrument}] Attribution for top moves (last {days_back}d):")
            for item in moves:
                move_time = item["time_utc"]
                candidates = attribution_ops.attribute_move_to_events(
                    instrument,
                    move_time,
                    window_minutes=int(args.window_minutes or 120),
                    max_candidates=1,
                    mode=str(args.mode or "strict"),
                )
                diag = candidates.get("diagnostics") if isinstance(candidates, dict) else None
                if diag:
                    sources = diag.get("calendar_sources") or []
                    source_text = ", ".join(
                        f"{s.get('week')}:{s.get('calendar_source')}"
                        for s in sources
                        if isinstance(s, dict)
                    )
                    print(
                        f"[{instrument}] Attribution diagnostics: loaded_event_count={diag.get('loaded_event_count')} "
                        f"min_event_time_utc={diag.get('min_event_time_utc')} "
                        f"max_event_time_utc={diag.get('max_event_time_utc')} "
                        f"weeks={diag.get('calendar_weeks_loaded')} sources=[{source_text}]"
                    )
                cand_list = candidates.get("candidates") if isinstance(candidates, dict) else []
                best = cand_list[0] if cand_list else None
                if best:
                    print(
                        f"  {move_time.isoformat()} | move={item['move_pips']:+.1f}p "
                        f"({item['move_atr']:.2f} ATR) -> {best.get('name')} "
                        f"({best.get('currency')}, {best.get('impact')}) Δ={best.get('delta_minutes'):.1f}m "
                        f"score={best.get('score'):.2f}"
                    )
                else:
                    print(
                        f"  {move_time.isoformat()} | move={item['move_pips']:+.1f}p "
                        f"({item['move_atr']:.2f} ATR) -> no candidate"
                    )
        raise SystemExit(0)

    if args.simulate_post_event:
        if args.from_logs:
            from fx_engine.ops import post_event as post_event_ops

            now_local = datetime.now(ZoneInfo("America/New_York"))
            now_utc = datetime.now(timezone.utc)
            days_back = max(1, int(args.simulate_days_back or 14))
            cutoff_date = now_local.date() - timedelta(days=days_back - 1)
            cutoff_utc = now_utc - timedelta(minutes=2)

            log_dir = Path("data/engine_logs")
            log_paths: list[Path] = []
            if log_dir.exists():
                for path in sorted(log_dir.glob("*.jsonl")):
                    try:
                        log_date = datetime.strptime(path.stem, "%Y-%m-%d").date()
                    except Exception:
                        continue
                    if log_date >= cutoff_date:
                        log_paths.append(path)
            log_paths = sorted(log_paths, key=lambda p: p.stem, reverse=True)

            if not log_paths:
                print(f"No engine logs found in last {days_back} days.")
            else:
                ff = ForexFactoryClient()
                oanda = OandaClient()
                preferred_by_pair: dict[str, dict] = {}
                fallback_by_pair: dict[str, dict] = {}
                latest_any_by_pair: dict[str, dict] = {}

                for path in log_paths:
                    try:
                        lines = path.read_text(encoding="utf-8").splitlines()
                    except Exception:
                        continue
                    for line in reversed(lines):
                        try:
                            record = json.loads(line)
                        except Exception:
                            continue
                        pair = record.get("pair")
                        if not pair:
                            continue
                        catalyst = record.get("catalyst") or {}
                        daily_event = catalyst.get("daily_outlook_event")
                        next_event = catalyst.get("next_event")

                        def is_medium_high(evt: dict | None) -> bool:
                            if not evt:
                                return False
                            return str(evt.get("impact")) in {"high", "medium"}

                        def is_past(evt: dict | None) -> bool:
                            if not evt or not evt.get("time_local_iso"):
                                return False
                            try:
                                dt = datetime.fromisoformat(str(evt.get("time_local_iso")))
                            except Exception:
                                return False
                            if dt.tzinfo is None:
                                dt = dt.replace(tzinfo=ZoneInfo("America/New_York"))
                            return dt.astimezone(timezone.utc) < cutoff_utc

                        if pair not in preferred_by_pair:
                            if is_medium_high(daily_event) and is_past(daily_event):
                                preferred_by_pair[pair] = daily_event
                            elif is_medium_high(next_event) and is_past(next_event):
                                preferred_by_pair[pair] = next_event

                        if pair not in fallback_by_pair and daily_event and is_past(daily_event):
                            fallback_by_pair[pair] = daily_event
                        if pair not in latest_any_by_pair and daily_event:
                            latest_any_by_pair[pair] = daily_event

                    if len(preferred_by_pair) == len(pairs_config.list_instruments()):
                        break

                missing_pairs = [
                    instrument
                    for instrument in pairs_config.list_instruments()
                    if instrument not in preferred_by_pair
                ]
                if missing_pairs:
                    events, _ = ff.fetch_events_with_meta(
                        days_ahead=int(args.simulate_days_back or 30),
                        force_live=True,
                        include_past=True,
                    )
                    for instrument in missing_pairs:
                        try:
                            base, quote = _parse_instrument(instrument)
                        except Exception:
                            continue
                        relevant = [
                            e
                            for e in events
                            if e.currency in {base, quote}
                            and e.datetime_et is not None
                            and e.datetime_et.astimezone(timezone.utc) < cutoff_utc
                            and int(e.importance or 0) >= 2
                        ]
                        if not relevant:
                            continue
                        recent = sorted(relevant, key=lambda e: e.datetime_et)[-1]
                        impact = "high" if int(recent.importance or 0) >= 3 else "medium"
                        preferred_by_pair[instrument] = {
                            "name": recent.name,
                            "currency": recent.currency,
                            "impact": impact,
                            "time_local_iso": recent.datetime_et.isoformat(),
                            "forecast": recent.forecast,
                            "previous": recent.previous,
                            "actual": recent.actual,
                        }

                for instrument in pairs_config.list_instruments():
                    payload = preferred_by_pair.get(instrument)
                    if payload is None:
                        fallback = fallback_by_pair.get(instrument)
                        if fallback:
                            print(
                                f"[{instrument}] No past medium/high events found. "
                                f"Latest daily_outlook_event: {fallback.get('name')} "
                                f"({fallback.get('currency')}, {fallback.get('impact')}, {fallback.get('time_local_iso')})"
                            )
                        else:
                            latest_any = latest_any_by_pair.get(instrument)
                            if latest_any:
                                print(
                                    f"[{instrument}] No past medium/high events found. "
                                    f"Latest daily_outlook_event (any impact): {latest_any.get('name')} "
                                    f"({latest_any.get('currency')}, {latest_any.get('impact')}, {latest_any.get('time_local_iso')})"
                                )
                            else:
                                print(f"[{instrument}] No usable past events found.")
                        continue

                    try:
                        event_model = EconomicEvent(**payload)
                    except Exception:
                        print(f"[{instrument}] Invalid event payload in logs.")
                        continue

                    evaluation = post_event_ops.evaluate_post_event(
                        pair=instrument,
                        event=event_model,
                        ff=ff,
                        oanda=oanda,
                        reaction_only=bool(args.simulate_reaction_only),
                    )
                    if evaluation.message:
                        print(evaluation.message)
                    elif evaluation.reaction_only_message:
                        print(evaluation.reaction_only_message)
                    else:
                        surprise = evaluation.surprise
                        reaction = evaluation.reaction
                        surprise_text = surprise.status if surprise and surprise.status else (
                            f"{surprise.surprise:+.2f}" if surprise and surprise.surprise is not None else "n/a"
                        )
                        move5_text = (
                            f"{reaction.move_5m_in_atr:.2f} ATR" if reaction and reaction.move_5m_in_atr is not None else "n/a"
                        )
                        move15_text = (
                            f"{reaction.move_15m_in_atr:.2f} ATR" if reaction and reaction.move_15m_in_atr is not None else "n/a"
                        )
                        ret5_text = (
                            f"{reaction.return_5m_pips:+.1f}p" if reaction and reaction.return_5m_pips is not None else "n/a"
                        )
                        ret15_text = (
                            f"{reaction.return_15m_pips:+.1f}p" if reaction and reaction.return_15m_pips is not None else "n/a"
                        )
                        print(
                            f"[{instrument}] POST-EVENT SIM suppressed: reason={evaluation.reason} "
                            f"surprise={surprise_text} move_5m_in_atr={move5_text} return_5m={ret5_text} "
                            f"move_15m_in_atr={move15_text} return_15m={ret15_text}"
                        )
            raise SystemExit(0)

        now_et = datetime.now(ZoneInfo("America/New_York"))
        cutoff = now_et - timedelta(days=int(thresholds.DAILY_OUTLOOK_LOOKAHEAD_DAYS))
        ff = ForexFactoryClient()
        oanda = OandaClient()
        events, _ = ff.fetch_events_with_meta(
            days_ahead=int(thresholds.DAILY_OUTLOOK_LOOKAHEAD_DAYS),
            force_live=True,
            include_past=True,
        )

        def impact_label(importance: int) -> str:
            if int(importance or 0) >= 3:
                return "high"
            if int(importance or 0) >= 2:
                return "medium"
            return "low"

        from fx_engine.ops import post_event as post_event_ops

        for instrument in pairs_config.list_instruments():
            try:
                base, quote = _parse_instrument(instrument)
            except Exception:
                continue

            relevant = [
                e
                for e in events
                if e.currency in {base, quote}
                and e.datetime_et is not None
                and cutoff <= e.datetime_et <= now_et
                and int(e.importance or 0) >= 2
            ]
            if not relevant:
                print(f"[{instrument}] No past medium/high events in last {thresholds.DAILY_OUTLOOK_LOOKAHEAD_DAYS} days.")
                continue

            recent = sorted(relevant, key=lambda e: e.datetime_et)[-1]
            event_model = EconomicEvent(
                name=recent.name,
                currency=recent.currency,
                impact=impact_label(recent.importance),
                time_local_iso=recent.datetime_et.isoformat(),
                forecast=recent.forecast,
                previous=recent.previous,
                actual=recent.actual,
            )
            evaluation = post_event_ops.evaluate_post_event(
                pair=instrument,
                event=event_model,
                ff=ff,
                oanda=oanda,
            )
            if evaluation.message:
                print(evaluation.message)
            else:
                surprise = evaluation.surprise
                reaction = evaluation.reaction
                surprise_text = surprise.status if surprise and surprise.status else (
                    f"{surprise.surprise:+.2f}" if surprise and surprise.surprise is not None else "n/a"
                )
                move5_text = (
                    f"{reaction.move_5m_in_atr:.2f} ATR" if reaction and reaction.move_5m_in_atr is not None else "n/a"
                )
                move15_text = (
                    f"{reaction.move_15m_in_atr:.2f} ATR" if reaction and reaction.move_15m_in_atr is not None else "n/a"
                )
                ret5_text = (
                    f"{reaction.return_5m_pips:+.1f}p" if reaction and reaction.return_5m_pips is not None else "n/a"
                )
                ret15_text = (
                    f"{reaction.return_15m_pips:+.1f}p" if reaction and reaction.return_15m_pips is not None else "n/a"
                )
                print(
                    f"[{instrument}] POST-EVENT SIM suppressed: reason={evaluation.reason} "
                    f"surprise={surprise_text} move_5m_in_atr={move5_text} return_5m={ret5_text} "
                    f"move_15m_in_atr={move15_text} return_15m={ret15_text}"
                )
    else:
        # Local debugging entrypoint (stdout prints only).
        for r in run_engine_once():
            print(r.model_dump_json(indent=2))
