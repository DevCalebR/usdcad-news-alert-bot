from usdcad_alerts import bias


def test_event_weight_higher_for_cpi():
    high = {"event": "CPI", "category": "Inflation", "importance": 3}
    low = {"event": "Housing Starts", "category": "Housing", "importance": 1}
    assert bias.event_weight(high) > bias.event_weight(low)


def test_usdcad_relevance_for_us_ca():
    event = {"country": "United States", "importance": 2}
    assert bias.is_usdcad_relevant(event) is True


def test_compute_pre_event_bias_shape_and_bounds():
    event = {
        "country": "Canada",
        "event": "CPI",
        "category": "Inflation",
        "importance": 3,
        "forecast": 2.1,
        "previous": 1.9,
    }
    ctx = {"enabled": False}
    result = bias.compute_pre_event_bias(event, ctx)
    assert set(
        [
            "bias",
            "confidence",
            "expected_volatility",
            "no_trade_conditions",
            "rationale",
            "plan_before",
            "plan_during",
            "plan_after",
        ]
    ).issubset(result.keys())
    assert 0.5 <= result["confidence"] <= 0.85
