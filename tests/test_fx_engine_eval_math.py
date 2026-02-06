from __future__ import annotations

from fx_engine.ops import eval_math


def test_midpoint():
    assert eval_math.midpoint(1.0, 3.0) == 2.0


def test_pip_multiplier_for_pair_prefers_config_and_falls_back():
    assert eval_math.pip_multiplier_for_pair("USD_JPY") == 100
    assert eval_math.pip_multiplier_for_pair("EUR_USD") == 10000

    # Not in config, but still a JPY pair -> degrade gracefully.
    assert eval_math.pip_multiplier_for_pair("EUR_JPY") == 100
    assert eval_math.pip_multiplier_for_pair("JPY_USD") == 100

    # Non-JPY unknown.
    assert eval_math.pip_multiplier_for_pair("AUD_NZD") == 10000


def test_compute_mfe_mae_two_sided_excursions():
    mfe, mae, max_up, max_down = eval_math.compute_mfe_mae(
        [1.0, 1.0002, 0.9995],
        ref=1.0,
        pip_multiplier=10000,
    )
    assert mfe == 2.0
    assert mae == 5.0
    assert max_up == 2.0
    assert max_down == -5.0


def test_compute_mfe_mae_clamps_max_up_to_zero_when_all_down():
    mfe, mae, max_up, max_down = eval_math.compute_mfe_mae(
        [0.9990, 0.9995],
        ref=1.0,
        pip_multiplier=10000,
    )
    assert mfe == 0.0
    assert max_up == 0.0
    assert max_down == -10.0
    assert mae == 10.0


def test_compute_abs_move():
    assert eval_math.compute_abs_move(ref=1.0, end=1.0003, pip_multiplier=10000) == 3.0


def test_classify_outcome_thresholds():
    assert eval_math.classify_outcome(None) == "unavailable"
    assert eval_math.classify_outcome(0.39) == "noisy"
    assert eval_math.classify_outcome(0.4) == "small_move"
    assert eval_math.classify_outcome(0.79) == "small_move"
    assert eval_math.classify_outcome(0.8) == "big_move"

