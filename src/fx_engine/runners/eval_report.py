from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

from fx_engine.ops.eval_models import AlertEvalRecord

EVAL_DIR = Path("data/eval")


def _iter_eval_records() -> list[AlertEvalRecord]:
    if not EVAL_DIR.exists():
        return []

    paths = sorted(EVAL_DIR.glob("alerts_eval_*.jsonl"))
    records: list[AlertEvalRecord] = []
    for path in paths:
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
                        records.append(AlertEvalRecord.model_validate(payload))
                    except Exception:
                        continue
        except Exception:
            continue

    # Newest-first for convenience.
    records.sort(key=lambda r: (r.eval_timestamp_utc, r.engine_timestamp_utc), reverse=True)
    return records


def _pct(num: int, den: int) -> str:
    if den <= 0:
        return "n/a"
    return f"{(100.0 * num / den):.1f}%"


def _write_csv(path: Path, records: list[AlertEvalRecord]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "eval_timestamp_utc",
        "engine_timestamp_utc",
        "pair",
        "mode",
        "event_currency",
        "event_name",
        "event_impact",
        "event_time_local_iso",
        "tte_minutes_at_signal",
        "availability",
        "availability_reason",
        "abs_move_atr_60m",
        "outcome_label_60m",
        "abs_move_pips_60m",
        "move_pips_60m",
        "mfe_pips_60m",
        "mae_pips_60m",
        "spread_pips_at_signal",
        "atr_pips_at_signal",
        "extension_atr_at_signal",
    ]
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for r in records:
            w.writerow(
                {
                    "eval_timestamp_utc": r.eval_timestamp_utc,
                    "engine_timestamp_utc": r.engine_timestamp_utc,
                    "pair": r.pair,
                    "mode": r.mode,
                    "event_currency": r.event_currency,
                    "event_name": r.event_name,
                    "event_impact": r.event_impact,
                    "event_time_local_iso": r.event_time_local_iso,
                    "tte_minutes_at_signal": r.tte_minutes_at_signal,
                    "availability": r.availability,
                    "availability_reason": r.availability_reason,
                    "abs_move_atr_60m": r.abs_move_atr_60m,
                    "outcome_label_60m": r.outcome_label_60m,
                    "abs_move_pips_60m": r.abs_move_pips_60m,
                    "move_pips_60m": r.move_pips_60m,
                    "mfe_pips_60m": r.mfe_pips_60m,
                    "mae_pips_60m": r.mae_pips_60m,
                    "spread_pips_at_signal": r.spread_pips_at_signal,
                    "atr_pips_at_signal": r.atr_pips_at_signal,
                    "extension_atr_at_signal": r.extension_atr_at_signal,
                }
            )


def _write_md(path: Path, records: list[AlertEvalRecord]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    total = len(records)
    available = [r for r in records if r.availability and r.outcome_label_60m != "unavailable"]
    unavailable = total - len(available)

    # Pair breakdown (available-only).
    by_pair: dict[str, Counter] = defaultdict(Counter)
    for r in available:
        by_pair[r.pair][r.outcome_label_60m] += 1

    # Mode breakdown (available-only).
    by_mode: dict[str, Counter] = defaultdict(Counter)
    for r in available:
        by_mode[r.mode][r.outcome_label_60m] += 1

    # Event name breakdown (available-only).
    by_event: dict[str, Counter] = defaultdict(Counter)
    for r in available:
        by_event[r.event_name][r.outcome_label_60m] += 1

    lines: list[str] = []
    lines.append("# FX Engine Alert Evaluation Report (Latest)")
    lines.append("")
    lines.append(f"- Total eval records: {total}")
    lines.append(f"- Available (usable): {len(available)}")
    lines.append(f"- Unavailable: {unavailable}")
    lines.append("")

    lines.append("## Hit-Rate By Pair (available-only)")
    lines.append("")
    lines.append("| Pair | Samples | Big | Small | Noisy | Big% |")
    lines.append("|---|---:|---:|---:|---:|---:|")
    for pair in sorted(by_pair.keys()):
        c = by_pair[pair]
        samples = sum(c.values())
        big = int(c.get("big_move", 0))
        small = int(c.get("small_move", 0))
        noisy = int(c.get("noisy", 0))
        lines.append(f"| {pair} | {samples} | {big} | {small} | {noisy} | {_pct(big, samples)} |")
    if not by_pair:
        lines.append("_No available evaluation records yet._")
    lines.append("")

    lines.append("## Breakdown By Mode (available-only)")
    lines.append("")
    lines.append("| Mode | Samples | Big | Small | Noisy | Big% |")
    lines.append("|---|---:|---:|---:|---:|---:|")
    for mode in sorted(by_mode.keys()):
        c = by_mode[mode]
        samples = sum(c.values())
        big = int(c.get("big_move", 0))
        small = int(c.get("small_move", 0))
        noisy = int(c.get("noisy", 0))
        lines.append(f"| {mode} | {samples} | {big} | {small} | {noisy} | {_pct(big, samples)} |")
    if not by_mode:
        lines.append("_No available evaluation records yet._")
    lines.append("")

    # Top 15 event types by frequency (available-only).
    event_freq = [(name, sum(c.values())) for name, c in by_event.items()]
    event_freq.sort(key=lambda x: x[1], reverse=True)
    top = event_freq[:15]

    lines.append("## Hit-Rate By Event Type (Top 15 by frequency, available-only)")
    lines.append("")
    lines.append("| Event | Samples | Big% |")
    lines.append("|---|---:|---:|")
    for name, samples in top:
        big = int(by_event[name].get("big_move", 0))
        lines.append(f"| {name} | {samples} | {_pct(big, samples)} |")
    if not top:
        lines.append("_No available evaluation records yet._")
    lines.append("")

    # Worst/Best lists (available-only) with a minimum sample count for stability.
    min_samples = 5
    scored: list[tuple[float, int, int, str]] = []
    for name, c in by_event.items():
        samples = sum(c.values())
        if samples < min_samples:
            continue
        big = int(c.get("big_move", 0))
        rate = big / samples if samples else 0.0
        scored.append((rate, big, samples, name))

    scored.sort(key=lambda x: (x[0], -x[2], x[3]))
    worst = scored[:10]
    best = list(reversed(scored[-10:])) if scored else []

    lines.append(f"## Worst Offenders (>= {min_samples} samples, low big_move%)")
    lines.append("")
    if not worst:
        lines.append("_Insufficient samples yet._")
    else:
        for rate, big, samples, name in worst:
            lines.append(f"- {name}: {_pct(big, samples)} ({samples} samples)")
    lines.append("")

    lines.append(f"## Best Edge (>= {min_samples} samples, high big_move%)")
    lines.append("")
    if not best:
        lines.append("_Insufficient samples yet._")
    else:
        for rate, big, samples, name in best:
            lines.append(f"- {name}: {_pct(big, samples)} ({samples} samples)")
    lines.append("")

    path.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate evaluation report (Markdown + CSV).")
    parser.parse_args(argv)

    records = _iter_eval_records()
    md_path = EVAL_DIR / "report_latest.md"
    csv_path = EVAL_DIR / "report_latest.csv"

    _write_md(md_path, records)
    _write_csv(csv_path, records)

    print(f"eval_report: records={len(records)}")
    print(f"markdown: {md_path}")
    print(f"csv: {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
