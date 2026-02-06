from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EventExpectancyRule:
    """
    Expectancy rule for an event type (matched by regex) optionally scoped to a pair.

    Calibration writes updated values to `data/eval/expectancy_calibrated.json` so this file
    can remain a human-edited set of defaults/overrides.
    """

    pair: str  # instrument, e.g. "EUR_USD", or "*" for any
    event_name_regex: str
    min_samples: int = 10
    expected_abs_move_atr_60m: float | None = None
    last_calibrated_utc: str | None = None


# Starter rules for commonly-used high impact events. Keep these broad and stable.
# These are defaults only; the calibrator will output calibrated values to JSON.
EXPECTANCY_RULES: list[EventExpectancyRule] = [
    EventExpectancyRule(pair="*", event_name_regex=r"\bCPI\b", min_samples=10),
    EventExpectancyRule(pair="*", event_name_regex=r"\bNon[- ]Farm\b|\bNFP\b", min_samples=10),
    EventExpectancyRule(pair="*", event_name_regex=r"\bEmployment\b", min_samples=10),
    EventExpectancyRule(pair="*", event_name_regex=r"\bGDP\b", min_samples=10),
    EventExpectancyRule(
        pair="*",
        event_name_regex=r"Rate Decision|Federal Funds Rate|FOMC|ECB|BoE|BoC|BoJ",
        min_samples=10,
    ),
]
