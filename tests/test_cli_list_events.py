from datetime import datetime
from zoneinfo import ZoneInfo

from usdcad_alerts import cli


def _event():
    return {
        "event": "CPI y/y",
        "country": "United States",
        "importance": 3,
        "datetime_et": datetime(2026, 2, 3, 8, 30, tzinfo=ZoneInfo("America/New_York")),
    }


def _setup_common(monkeypatch):
    monkeypatch.setattr(cli.config, "get_calendar_provider", lambda: "forexfactory")
    monkeypatch.setattr(cli.config, "get_min_importance", lambda: 1)
    monkeypatch.setattr(cli.config, "get_max_events", lambda: 5)
    monkeypatch.setattr(cli.config, "get_exclude_speeches", lambda: False)
    monkeypatch.setattr(cli.scheduler_module, "apply_event_filters", lambda events, **kwargs: (events, {}))


def test_list_events_prints_live_calendar_source(monkeypatch, capsys):
    _setup_common(monkeypatch)
    monkeypatch.setattr(
        cli.calendar_ff,
        "fetch_events_usdcad_ff_with_meta",
        lambda days_ahead=14: ([_event()], {"calendar_source": "live", "calendar_source_age_minutes": 0}),
    )

    cli.list_events()
    out = capsys.readouterr().out.strip().splitlines()

    assert out[0] == "Calendar source: live (forexfactory)"


def test_list_events_prints_cache_calendar_source(monkeypatch, capsys):
    _setup_common(monkeypatch)
    monkeypatch.setattr(
        cli.calendar_ff,
        "fetch_events_usdcad_ff_with_meta",
        lambda days_ahead=14: ([_event()], {"calendar_source": "cache", "calendar_source_age_minutes": 12}),
    )

    cli.list_events()
    out = capsys.readouterr().out.strip().splitlines()

    assert out[0] == "Calendar source: cache (forexfactory) age=12m"


def test_list_events_prints_unavailable_calendar_source(monkeypatch, capsys):
    _setup_common(monkeypatch)
    monkeypatch.setattr(
        cli.calendar_ff,
        "fetch_events_usdcad_ff_with_meta",
        lambda days_ahead=14: ([], {"calendar_source": "unavailable", "calendar_source_age_minutes": None}),
    )

    cli.list_events()
    out = capsys.readouterr().out.strip().splitlines()

    assert out == ["Calendar source: unavailable (forexfactory)"]


def test_list_events_prints_stale_cache_calendar_source(monkeypatch, capsys):
    _setup_common(monkeypatch)
    monkeypatch.setattr(
        cli.calendar_ff,
        "fetch_events_usdcad_ff_with_meta",
        lambda days_ahead=14: (
            [_event()],
            {"calendar_source": "cache", "calendar_source_age_minutes": 90, "cache_stale": True},
        ),
    )

    cli.list_events()
    out = capsys.readouterr().out.strip().splitlines()

    assert out[0] == "Calendar source: cache (stale) age=90m"


def test_list_events_prints_snapshot_calendar_source(monkeypatch, capsys):
    _setup_common(monkeypatch)
    monkeypatch.setattr(
        cli.calendar_ff,
        "fetch_events_usdcad_ff_with_meta",
        lambda days_ahead=14: (
            [_event()],
            {"calendar_source": "snapshot", "calendar_source_age_minutes": 45},
        ),
    )

    cli.list_events()
    out = capsys.readouterr().out.strip().splitlines()

    assert out[0] == "Calendar source: snapshot age=45m"
