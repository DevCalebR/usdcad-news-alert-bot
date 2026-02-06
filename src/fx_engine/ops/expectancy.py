from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from fx_engine.config import expectancy as expectancy_config


DEFAULT_CALIBRATED_PATH = Path("data/eval/expectancy_calibrated.json")


@dataclass(frozen=True)
class ExpectancyMatch:
    expected_abs_move_atr_60m: float | None
    rule_pair: str | None
    rule_event_name_regex: str | None


def _rule_key(pair: str, event_name_regex: str) -> str:
    return f"{pair}|{event_name_regex}"


def load_calibrated_expectancy(path: Path = DEFAULT_CALIBRATED_PATH) -> dict[str, float]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8") or "{}")
    except Exception:
        return {}

    rules = payload.get("rules")
    if not isinstance(rules, list):
        return {}

    out: dict[str, float] = {}
    for item in rules:
        if not isinstance(item, dict):
            continue
        pair = str(item.get("pair") or "")
        regex = str(item.get("event_name_regex") or "")
        raw = item.get("expected_abs_move_atr_60m")
        if not pair or not regex or raw is None:
            continue
        try:
            out[_rule_key(pair, regex)] = float(raw)
        except Exception:
            continue
    return out


def match_expectancy(
    *,
    pair: str,
    event_name: str,
    rules: Iterable[expectancy_config.EventExpectancyRule] | None = None,
    calibrated: dict[str, float] | None = None,
) -> ExpectancyMatch:
    """
    Pair-specific rules take precedence over wildcard ("*") rules.

    Returns (expected_abs_move_atr_60m, rule_pair, rule_regex).
    """

    rules_list = list(rules) if rules is not None else list(expectancy_config.EXPECTANCY_RULES)
    calibrated_map = calibrated if calibrated is not None else load_calibrated_expectancy()

    def iter_rules() -> Iterable[expectancy_config.EventExpectancyRule]:
        for r in rules_list:
            if r.pair == pair:
                yield r
        for r in rules_list:
            if r.pair == "*":
                yield r

    name = str(event_name or "")
    for rule in iter_rules():
        try:
            if re.search(rule.event_name_regex, name, flags=re.IGNORECASE):
                key = _rule_key(rule.pair, rule.event_name_regex)
                expected = calibrated_map.get(key, rule.expected_abs_move_atr_60m)
                return ExpectancyMatch(
                    expected_abs_move_atr_60m=float(expected) if expected is not None else None,
                    rule_pair=rule.pair,
                    rule_event_name_regex=rule.event_name_regex,
                )
        except re.error:
            # Bad user regex shouldn't crash the engine.
            continue

    return ExpectancyMatch(expected_abs_move_atr_60m=None, rule_pair=None, rule_event_name_regex=None)

