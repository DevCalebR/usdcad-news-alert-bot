from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fx_engine.config.pairs import PairConfig
from fx_engine.core import catalyst
from fx_engine.data.forexfactory_client import ForexFactoryEvent
from fx_engine.models.schemas import RegimeState


ET = ZoneInfo("America/New_York")


@dataclass
class FakeFF:
    events: list[ForexFactoryEvent]

    def fetch_events_with_meta(self, *, days_ahead: int = 7):
        return list(self.events), {"calendar_source": "cache", "calendar_source_age_minutes": 1}


def _regime(label: str) -> RegimeState:
    return RegimeState(
        available=True,
        base_currency="USD",
        quote_currency="JPY",
        lookback_trend_observations=20,
        flat_threshold=0.0005,
        score_threshold=0.35,
        base_pressure=1.0,
        quote_pressure=0.0,
        regime=label,  # type: ignore[arg-type]
        confidence=0.9,
        drivers=[],
        warnings=[],
    )


def test_catalyst_no_events_returns_none_and_zero_score():
    ff = FakeFF(events=[])
    pair_cfg = PairConfig(instrument="USD_JPY", pip_multiplier=100)
    state = catalyst.compute_catalyst_state(
        pair="USD_JPY",
        base_currency="USD",
        quote_currency="JPY",
        regime=_regime("base_dominant"),
        ff=ff,  # type: ignore[arg-type]
        pair_cfg=pair_cfg,
        relevance_threshold=0.75,
        lookahead_hours=72,
    )
    assert state.available is True
    assert state.next_event is None
    assert state.relevance_score == 0.0


def test_catalyst_prefers_high_impact_over_soonest():
    now = datetime.now(ET)
    events = [
        ForexFactoryEvent(
            name="Some Medium Event",
            currency="USD",
            importance=2,
            datetime_et=now + timedelta(hours=1),
            forecast=None,
            previous=None,
            actual=None,
        ),
        ForexFactoryEvent(
            name="High Impact Later",
            currency="USD",
            importance=3,
            datetime_et=now + timedelta(hours=10),
            forecast=None,
            previous=None,
            actual=None,
        ),
    ]
    ff = FakeFF(events=events)
    pair_cfg = PairConfig(instrument="USD_JPY", pip_multiplier=100)
    state = catalyst.compute_catalyst_state(
        pair="USD_JPY",
        base_currency="USD",
        quote_currency="JPY",
        regime=_regime("base_dominant"),
        ff=ff,  # type: ignore[arg-type]
        pair_cfg=pair_cfg,
        relevance_threshold=0.75,
        lookahead_hours=72,
    )
    assert state.next_event is not None
    assert state.next_event.name == "High Impact Later"


def test_catalyst_neutral_regime_caps_relevance():
    now = datetime.now(ET)
    events = [
        ForexFactoryEvent(
            name="CPI (matches keyword)",
            currency="USD",
            importance=3,
            datetime_et=now + timedelta(hours=4),
            forecast=None,
            previous=None,
            actual=None,
        )
    ]
    ff = FakeFF(events=events)
    pair_cfg = PairConfig(instrument="USD_JPY", pip_multiplier=100)
    state = catalyst.compute_catalyst_state(
        pair="USD_JPY",
        base_currency="USD",
        quote_currency="JPY",
        regime=_regime("Neutral_transition"),
        ff=ff,  # type: ignore[arg-type]
        pair_cfg=pair_cfg,
        relevance_threshold=0.75,
        lookahead_hours=72,
    )
    assert state.next_event is not None
    assert state.relevance_score <= 0.6

