from usdcad_alerts import scheduler


def _event(name: str, importance: int, category: str = "", country: str = "United States") -> dict:
    return {
        "event": name,
        "importance": importance,
        "category": category,
        "country": country,
    }


def test_importance_filter_removes_low_importance():
    events = [
        _event("CPI", 3),
        _event("Low Impact Data", 1),
    ]
    selected, stats = scheduler.apply_event_filters(
        events,
        min_importance=2,
        max_events=10,
        exclude_speeches=False,
    )
    assert len(selected) == 1
    assert selected[0]["event"] == "CPI"
    assert stats["after_importance"] == 1


def test_speech_filter_and_max_events_cap():
    events = [
        _event("Non-Farm Employment Change", 3),
        _event("FOMC Member Powell Speaks", 3, category="Speech"),
        _event("Unemployment Rate", 3),
        _event("ISM Services PMI", 2),
    ]
    selected, stats = scheduler.apply_event_filters(
        events,
        min_importance=2,
        max_events=2,
        exclude_speeches=True,
    )
    assert all("speaks" not in e["event"].lower() for e in selected)
    assert len(selected) == 2
    assert stats["after_speeches"] == 3
    assert stats["selected"] == 2
