from __future__ import annotations

import argparse
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from fx_engine.models.schemas import EngineResult
from fx_engine.ops import dedupe
from fx_engine.ops import eval_math
from fx_engine.ops.eval_models import AlertEvalRecord
from fx_engine.ops.oanda_sampling import OandaSamplingError, fetch_mid_at_times
from fx_engine.ops.state import atomic_write_json, read_json

LOGGER = logging.getLogger(__name__)

EVAL_DIR = Path("data/eval")
INDEX_PATH = EVAL_DIR / "index.json"


def _iso_z(dt: datetime) -> str:
    dtu = dt.astimezone(timezone.utc)
    return dtu.isoformat().replace("+00:00", "Z")


def _parse_local_iso_to_utc(value: str, *, tz_name: str) -> datetime:
    dt = datetime.fromisoformat(str(value))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo(tz_name))
    return dt.astimezone(timezone.utc)


def _engine_log_paths(*, since_days: int, date_str: str | None, tz_name: str) -> list[Path]:
    logs_dir = Path("data/engine_logs")
    if date_str is not None:
        return [logs_dir / f"{date_str}.jsonl"]

    tz = ZoneInfo(tz_name)
    today = datetime.now(tz).date()
    out: list[Path] = []
    for i in range(max(1, int(since_days))):
        d = today - timedelta(days=i)
        out.append(logs_dir / f"{d.isoformat()}.jsonl")
    return out


def _iter_engine_results(paths: list[Path]) -> list[EngineResult]:
    results: list[EngineResult] = []
    for path in paths:
        if not path.exists():
            continue
        try:
            with path.open("r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        payload = json.loads(line)
                    except Exception:
                        continue
                    try:
                        results.append(EngineResult.model_validate(payload))
                    except Exception:
                        continue
        except Exception:
            continue
    # Newest-first is fine; index prevents duplicates.
    results.sort(key=lambda r: r.timestamp, reverse=True)
    return results


def _load_eval_index(path: Path = INDEX_PATH) -> dict[str, dict]:
    payload = read_json(path)
    if not isinstance(payload, dict):
        return {}
    keys = payload.get("keys")
    if not isinstance(keys, dict):
        return {}
    return keys  # key -> metadata


def _write_eval_index(keys: dict[str, dict], *, updated_at_utc: datetime, path: Path = INDEX_PATH) -> None:
    payload = {"schema_version": "1.0", "updated_at_utc": _iso_z(updated_at_utc), "keys": keys}
    atomic_write_json(path, payload)


def _append_jsonl(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    with path.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def _eval_out_path(now_local: datetime) -> Path:
    return EVAL_DIR / f"alerts_eval_{now_local.strftime('%Y-%m-%d')}.jsonl"


def evaluate_alert(
    result: EngineResult,
    *,
    tz_name: str,
) -> AlertEvalRecord | None:
    if not result.decision.should_alert:
        return None
    if result.catalyst.next_event is None:
        return None

    mode = "range" if (result.decision.should_alert and result.structure.weekly_bias == "neutral") else "trend"
    event = result.catalyst.next_event

    event_time_utc = _parse_local_iso_to_utc(event.time_local_iso, tz_name=tz_name)

    pre = [60, 15, 1]
    post = [5, 15, 60, 240]

    points: list[tuple[str, datetime]] = []
    for m in pre:
        points.append((f"T-{m}m", event_time_utc - timedelta(minutes=m)))
    points.append(("T0", event_time_utc))
    for m in post:
        points.append((f"T+{m}m", event_time_utc + timedelta(minutes=m)))

    sampled: dict[datetime, float] = {}
    sampling_error: str | None = None
    try:
        sampled = fetch_mid_at_times(result.pair, times_utc=[t for _, t in points])
    except OandaSamplingError as exc:
        sampling_error = str(exc)
    except Exception as exc:
        sampling_error = f"oanda_sampling_failed:{exc}"

    price_points: dict[str, float] = {}
    for label, t in points:
        if t in sampled:
            price_points[label] = float(sampled[t])

    pip_mult = int(result.volatility.pip_multiplier)
    atr_pips = result.volatility.atr_pips
    spread_pips = result.volatility.spread_pips
    extension_atr = result.volatility.extension_atr

    p0 = price_points.get("T0")
    p60 = price_points.get("T+60m")

    move_pips_60m: float | None = None
    abs_move_pips_60m: float | None = None
    abs_move_atr_60m: float | None = None
    mfe_pips_60m: float | None = None
    mae_pips_60m: float | None = None
    mfe_atr_60m: float | None = None
    mae_atr_60m: float | None = None

    availability = False
    availability_reason: str | None = None

    if sampling_error is not None:
        availability_reason = sampling_error
    elif p0 is None:
        availability_reason = "missing_T0_price"
    elif p60 is None:
        availability_reason = "missing_T+60m_price"
    else:
        move_pips_60m = (float(p60) - float(p0)) * pip_mult
        abs_move_pips_60m = abs(move_pips_60m)

        prices_60m: list[float] = []
        for key in ["T0", "T+5m", "T+15m", "T+60m"]:
            v = price_points.get(key)
            if v is not None:
                prices_60m.append(float(v))
        mfe_pips_60m, mae_pips_60m, _, _ = eval_math.compute_mfe_mae(
            prices_60m,
            ref=float(p0),
            pip_multiplier=pip_mult,
        )
        if atr_pips is None or float(atr_pips) <= 0.0:
            availability_reason = "missing_atr_pips_at_signal"
        else:
            abs_move_atr_60m = abs_move_pips_60m / float(atr_pips)
            mfe_atr_60m = mfe_pips_60m / float(atr_pips)
            mae_atr_60m = mae_pips_60m / float(atr_pips)
            availability = True
            availability_reason = None

    hit_thresholds = {
        "move_ge_0.8atr_60m": bool(abs_move_atr_60m is not None and abs_move_atr_60m >= 0.8),
        "move_ge_0.4atr_60m": bool(abs_move_atr_60m is not None and abs_move_atr_60m >= 0.4),
    }

    label = eval_math.classify_outcome(abs_move_atr_60m)

    now_utc = datetime.now(timezone.utc)

    return AlertEvalRecord(
        eval_timestamp_utc=_iso_z(now_utc),
        engine_timestamp_utc=_iso_z(result.timestamp),
        pair=result.pair,
        mode=mode,
        event_name=event.name,
        event_currency=event.currency,
        event_impact=event.impact,
        event_time_local_iso=event.time_local_iso,
        tte_minutes_at_signal=result.catalyst.time_to_event_minutes,
        pre_windows_minutes=pre,
        post_windows_minutes=post,
        price_points=price_points,
        atr_pips_at_signal=atr_pips,
        spread_pips_at_signal=spread_pips,
        extension_atr_at_signal=extension_atr,
        mfe_pips_60m=mfe_pips_60m,
        mae_pips_60m=mae_pips_60m,
        move_pips_60m=move_pips_60m,
        abs_move_pips_60m=abs_move_pips_60m,
        mfe_atr_60m=mfe_atr_60m,
        mae_atr_60m=mae_atr_60m,
        abs_move_atr_60m=abs_move_atr_60m,
        hit_thresholds=hit_thresholds,
        outcome_label_60m=label,
        availability=availability,
        availability_reason=availability_reason,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate FX engine alerts post-event (no schema changes).")
    parser.add_argument("--pair", default=None, help="Filter to a single OANDA instrument (e.g. EUR_USD).")
    parser.add_argument("--date", default=None, help="Evaluate a specific engine log date YYYY-MM-DD.")
    parser.add_argument("--since-days", type=int, default=7, help="How many days of engine logs to scan (default 7).")
    parser.add_argument("--max", type=int, default=200, help="Max number of alerts to evaluate (default 200).")
    args = parser.parse_args(argv)

    tz_name = os.getenv("TIMEZONE", "America/New_York")
    tz = ZoneInfo(tz_name)
    now_local = datetime.now(tz)
    paths = _engine_log_paths(since_days=int(args.since_days), date_str=args.date, tz_name=tz_name)

    results = _iter_engine_results(paths)
    if args.pair:
        results = [r for r in results if r.pair == args.pair]

    # Candidate alerts only.
    candidates = [r for r in results if r.decision.should_alert and r.catalyst.next_event is not None]
    candidates = candidates[: int(args.max)]

    index_keys = _load_eval_index()
    wrote = 0
    skipped = 0

    out_path = _eval_out_path(now_local)

    for r in candidates:
        mode = dedupe.infer_alert_mode(r)
        event = r.catalyst.next_event
        if event is None:
            continue
        eval_key = f"{r.pair}|{event.time_local_iso}|{_iso_z(r.timestamp)}|mode={mode}"
        if eval_key in index_keys:
            skipped += 1
            continue

        rec = evaluate_alert(r, tz_name=tz_name)
        if rec is None:
            continue

        _append_jsonl(out_path, rec.model_dump(mode="json"))
        index_keys[eval_key] = {"evaluated_at_utc": rec.eval_timestamp_utc, "availability": bool(rec.availability)}
        wrote += 1

    _write_eval_index(index_keys, updated_at_utc=datetime.now(timezone.utc))

    print(f"evaluate_alerts: scanned={len(results)} candidates={len(candidates)} wrote={wrote} skipped={skipped}")
    print(f"output: {out_path}")
    print(f"index: {INDEX_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
