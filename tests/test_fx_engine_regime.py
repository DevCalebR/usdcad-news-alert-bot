from __future__ import annotations

from fx_engine.core.regime import _regime_from_pressures


def test_regime_classifier_base_dominant():
    regime, conf = _regime_from_pressures(base_pressure=1.0, quote_pressure=0.0, score_threshold=0.35)
    assert regime == "base_dominant"
    assert 0.0 < conf <= 1.0


def test_regime_classifier_neutral_when_below_threshold():
    regime, conf = _regime_from_pressures(base_pressure=0.2, quote_pressure=0.0, score_threshold=0.35)
    assert regime == "Neutral_transition"
    assert conf == 0.0


def test_regime_classifier_quote_dominant():
    regime, conf = _regime_from_pressures(base_pressure=0.0, quote_pressure=1.0, score_threshold=0.35)
    assert regime == "quote_dominant"
    assert 0.0 < conf <= 1.0

