from __future__ import annotations

from fx_engine.config.expectancy import EventExpectancyRule
from fx_engine.ops.expectancy import match_expectancy


def test_match_expectancy_pair_specific_precedence():
    rules = [
        EventExpectancyRule(pair="EUR_USD", event_name_regex="CPI", expected_abs_move_atr_60m=0.9),
        EventExpectancyRule(pair="*", event_name_regex="CPI", expected_abs_move_atr_60m=0.5),
    ]
    m = match_expectancy(pair="EUR_USD", event_name="CPI y/y", rules=rules, calibrated={})
    assert m.expected_abs_move_atr_60m == 0.9
    assert m.rule_pair == "EUR_USD"


def test_match_expectancy_falls_back_to_wildcard():
    rules = [
        EventExpectancyRule(pair="EUR_USD", event_name_regex="CPI", expected_abs_move_atr_60m=0.9),
        EventExpectancyRule(pair="*", event_name_regex="CPI", expected_abs_move_atr_60m=0.5),
    ]
    m = match_expectancy(pair="GBP_USD", event_name="CPI y/y", rules=rules, calibrated={})
    assert m.expected_abs_move_atr_60m == 0.5
    assert m.rule_pair == "*"


def test_match_expectancy_uses_calibrated_override_when_present():
    rules = [
        EventExpectancyRule(pair="*", event_name_regex="CPI", expected_abs_move_atr_60m=0.5),
    ]
    calibrated = {"*|CPI": 0.8}
    m = match_expectancy(pair="USD_CAD", event_name="CPI y/y", rules=rules, calibrated=calibrated)
    assert m.expected_abs_move_atr_60m == 0.8


def test_match_expectancy_handles_bad_regex_gracefully():
    rules = [EventExpectancyRule(pair="*", event_name_regex="(", expected_abs_move_atr_60m=0.5)]
    m = match_expectancy(pair="EUR_USD", event_name="CPI y/y", rules=rules, calibrated={})
    assert m.expected_abs_move_atr_60m is None
    assert m.rule_pair is None

