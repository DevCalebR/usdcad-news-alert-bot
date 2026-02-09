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
    meta: dict | None = None

    def fetch_events_with_meta(self, *, days_ahead: int = 7):
        payload = {"calendar_source": "cache", "calendar_source_age_minutes": 1}
        if self.meta:
            payload.update(self.meta)
        return list(self.events), payload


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
    assert state.available is False
    assert state.error == "calendar_parse_suspect"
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
    assert state.next_event.name == "Some Medium Event"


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
    assert state.relevance_score <= 0.7


def test_catalyst_calendar_fetch_populated_for_cache():
    now = datetime.now(ET)
    events = [
        ForexFactoryEvent(
            name="Core CPI",
            currency="USD",
            importance=3,
            datetime_et=now + timedelta(hours=2),
            forecast=None,
            previous=None,
            actual=None,
        )
    ]
    ff = FakeFF(
        events=events,
        meta={
            "calendar_source": "cache",
            "calendar_source_age_minutes": 3,
            "fetch_url": "https://www.forexfactory.com/calendar",
            "fetched_at_utc": "2099-02-01T00:00:00+00:00",
            "page_reported_timezone": "America/Chicago",
            "printed_at_text": "Printed Feb 8, 2026 at 7:31pm",
            "calendar_html_hash": "abc123",
        },
    )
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
    assert state.calendar_fetch is not None
    assert state.calendar_fetch.fetch_url == "https://www.forexfactory.com/calendar"
    assert state.calendar_fetch.page_reported_timezone == "America/Chicago"
    assert state.calendar_fetch.printed_at_utc == "2026-02-09T01:31:00+00:00"
    assert state.calendar_fetch.raw_event_count_in_window >= 1
    assert state.calendar_fetch.top_events_preview
    assert "printed_time_unparsed_or_ambiguous" not in state.warnings


def test_calendar_printed_time_mismatch_warning():
    now = datetime.now(ET)
    events = [
        ForexFactoryEvent(
            name="CPI",
            currency="USD",
            importance=3,
            datetime_et=now + timedelta(hours=2),
            forecast=None,
            previous=None,
            actual=None,
        )
    ]
    ff = FakeFF(
        events=events,
        meta={
            "calendar_source": "live",
            "calendar_source_age_minutes": 0,
            "fetch_url": "https://www.forexfactory.com/calendar",
            "fetched_at_utc": "2026-02-03T02:00:00Z",
            "page_reported_timezone": "America/Chicago",
            "printed_at_text": "Printed Feb 02 2026 7:00pm",
        },
    )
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
    assert "calendar_printed_time_mismatch" in state.warnings


def test_calendar_timezone_fallback_to_env(monkeypatch):
    monkeypatch.setenv("TIMEZONE", "America/New_York")
    now = datetime.now(ET)
    events = [
        ForexFactoryEvent(
            name="CPI",
            currency="USD",
            importance=3,
            datetime_et=now + timedelta(hours=2),
            forecast=None,
            previous=None,
            actual=None,
        )
    ]
    ff = FakeFF(
        events=events,
        meta={
            "calendar_source": "live",
            "calendar_source_age_minutes": 0,
            "fetch_url": "https://www.forexfactory.com/calendar",
            "fetched_at_utc": "2026-02-09T02:00:00+00:00",
            "page_reported_timezone": "America/New",
            "printed_at_text": "Printed Feb 8, 2026 at 7:31pm",
        },
    )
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
    assert state.calendar_fetch is not None
    assert state.calendar_fetch.page_reported_timezone is None
    assert state.calendar_fetch.printed_at_utc == "2026-02-09T00:31:00+00:00"
    assert "calendar_timezone_fallback_to_env" in state.warnings
    assert "printed_time_unparsed_or_ambiguous" not in state.warnings
