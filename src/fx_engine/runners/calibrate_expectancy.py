from __future__ import annotations

import argparse
import json
import re
import statistics
from datetime import datetime, timezone
from pathlib import Path

from fx_engine.config import expectancy as expectancy_config
from fx_engine.ops.eval_models import AlertEvalRecord
from fx_engine.ops.state import atomic_write_json

EVAL_DIR = Path("data/eval")
OUT_PATH = EVAL_DIR / "expectancy_calibrated.json"


def _iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _iter_eval_records() -> list[AlertEvalRecord]:
    if not EVAL_DIR.exists():
        return []
    records: list[AlertEvalRecord] = []
    for path in sorted(EVAL_DIR.glob("alerts_eval_*.jsonl")):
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
    return records


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Calibrate expectancy values from eval records (median abs move ATR@60m).")
    parser.parse_args(argv)

    now = datetime.now(timezone.utc)
    records = _iter_eval_records()

    usable = [
        r
        for r in records
        if r.availability and r.abs_move_atr_60m is not None and r.outcome_label_60m != "unavailable"
    ]

    calibrated_rules: list[dict] = []

    for rule in expectancy_config.EXPECTANCY_RULES:
        values: list[float] = []
        try:
            rx = re.compile(rule.event_name_regex, flags=re.IGNORECASE)
        except re.error:
            rx = None

        for r in usable:
            if rule.pair != "*" and r.pair != rule.pair:
                continue
            if rx is None:
                continue
            if not rx.search(r.event_name):
                continue
            try:
                values.append(float(r.abs_move_atr_60m))
            except Exception:
                continue

        sample_count = len(values)
        expected: float | None = None
        last_cal: str | None = rule.last_calibrated_utc

        if sample_count >= int(rule.min_samples) and values:
            expected = float(statistics.median(values))
            last_cal = _iso_z(now)

        calibrated_rules.append(
            {
                "pair": rule.pair,
                "event_name_regex": rule.event_name_regex,
                "min_samples": int(rule.min_samples),
                "sample_count": sample_count,
                "expected_abs_move_atr_60m": expected,
                "last_calibrated_utc": last_cal,
            }
        )

    payload = {
        "schema_version": "1.0",
        "generated_at_utc": _iso_z(now),
        "rules": calibrated_rules,
    }
    atomic_write_json(OUT_PATH, payload)

    calibrated = sum(1 for r in calibrated_rules if r.get("expected_abs_move_atr_60m") is not None)
    print(f"calibrate_expectancy: eval_records={len(records)} usable={len(usable)} calibrated_rules={calibrated}/{len(calibrated_rules)}")
    print(f"output: {OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

