import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()

TIMEZONE = os.getenv("TIMEZONE", "America/New_York")
CALENDAR_PROVIDER = os.getenv("CALENDAR_PROVIDER", "forexfactory").strip().lower()
MIN_IMPORTANCE = os.getenv("MIN_IMPORTANCE", "2")
MAX_EVENTS = os.getenv("MAX_EVENTS", "12")
EXCLUDE_SPEECHES = os.getenv("EXCLUDE_SPEECHES", "1")
HEARTBEAT_ENABLED = os.getenv("HEARTBEAT_ENABLED", "1")
HEARTBEAT_TIMES_ET = os.getenv("HEARTBEAT_TIMES_ET", "09:00,14:00,18:00")
HEARTBEAT_ON_START = os.getenv("HEARTBEAT_ON_START", "0")
HEALTH_ALERTS_ENABLED = os.getenv("HEALTH_ALERTS_ENABLED", "1")
HEALTH_COOLDOWN_MINUTES = os.getenv("HEALTH_COOLDOWN_MINUTES", "60")
HEALTH_STATE_PATH = os.getenv("HEALTH_STATE_PATH", ".state/health.json")
ATR_TIMEFRAME = os.getenv("ATR_TIMEFRAME", "M15")
ATR_PERIODS = os.getenv("ATR_PERIODS", "96")
ATR_MULT_EXTENDED = os.getenv("ATR_MULT_EXTENDED", "1.5")
SPREAD_MAX_PIPS = os.getenv("SPREAD_MAX_PIPS", "2.5")
NO_TRADE_IF_OVERLAP_MIN = os.getenv("NO_TRADE_IF_OVERLAP_MIN", "30")
NO_TRADE_IMPORTANCE_MIN = os.getenv("NO_TRADE_IMPORTANCE_MIN", "3")
PLAN_MODE = os.getenv("PLAN_MODE", "conditional").strip().lower()
OANDA_STALE_MINUTES = os.getenv("OANDA_STALE_MINUTES", "10")
DAILY_HEALTH_SUMMARY_ENABLED = os.getenv("DAILY_HEALTH_SUMMARY_ENABLED", "1")
DAILY_HEALTH_SUMMARY_TIME_ET = os.getenv("DAILY_HEALTH_SUMMARY_TIME_ET", "18:30")
CALENDAR_AUDIT_ENABLED = os.getenv("CALENDAR_AUDIT_ENABLED", "1")
CALENDAR_AUDIT_LOOKAHEAD_DAYS = os.getenv("CALENDAR_AUDIT_LOOKAHEAD_DAYS", "7")
CALENDAR_AUDIT_MIN_EVENTS = os.getenv("CALENDAR_AUDIT_MIN_EVENTS", "3")
CALENDAR_AUDIT_IMPORTANCE_MIN = os.getenv("CALENDAR_AUDIT_IMPORTANCE_MIN", "2")
CALENDAR_INCLUDE_SOURCE_IN_ALERTS = os.getenv("CALENDAR_INCLUDE_SOURCE_IN_ALERTS", "0")
CALENDAR_SNAPSHOT_PATH = os.getenv("CALENDAR_SNAPSHOT_PATH", ".state/calendar_snapshot.json")
CALENDAR_SNAPSHOT_MAX_AGE_MINUTES = os.getenv("CALENDAR_SNAPSHOT_MAX_AGE_MINUTES", "1440")
MACRO_CONTEXT_ENABLED = os.getenv("MACRO_CONTEXT_ENABLED", "0")
MACRO_REFRESH_MINUTES = os.getenv("MACRO_REFRESH_MINUTES", "360")
MACRO_CACHE_DIR = os.getenv("MACRO_CACHE_DIR", ".cache/macro")
FRED_API_KEY = os.getenv("FRED_API_KEY")
EVENT_HEURISTICS_ENABLED = os.getenv("EVENT_HEURISTICS_ENABLED", "0")


def _parse_int(value: str, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _parse_bool_int(value: str, default: bool) -> bool:
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return default


def _parse_float(value: str, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class Settings:
    te_api_key: str | None
    calendar_provider: str
    min_importance: int
    max_events: int
    exclude_speeches: bool
    heartbeat_enabled: bool
    heartbeat_times_et: str
    heartbeat_on_start: bool
    health_alerts_enabled: bool
    health_cooldown_minutes: int
    health_state_path: str
    atr_timeframe: str
    atr_periods: int
    atr_mult_extended: float
    spread_max_pips: float
    no_trade_if_overlap_min: int
    no_trade_importance_min: int
    plan_mode: str
    oanda_stale_minutes: int
    daily_health_summary_enabled: bool
    daily_health_summary_time_et: str
    calendar_audit_enabled: bool
    calendar_audit_lookahead_days: int
    calendar_audit_min_events: int
    calendar_audit_importance_min: int
    calendar_include_source_in_alerts: bool
    calendar_snapshot_path: str
    calendar_snapshot_max_age_minutes: int
    macro_context_enabled: bool
    macro_refresh_minutes: int
    macro_cache_dir: str
    fred_api_key: str | None
    event_heuristics_enabled: bool
    telegram_token: str | None
    telegram_chat_id: str | None
    oanda_token: str | None
    oanda_account_id: str | None
    oanda_env: str
    timezone: str


def get_settings() -> Settings:
    return Settings(
        te_api_key=os.getenv("TE_API_KEY"),
        calendar_provider=CALENDAR_PROVIDER,
        min_importance=max(1, _parse_int(MIN_IMPORTANCE, 2)),
        max_events=max(1, _parse_int(MAX_EVENTS, 12)),
        exclude_speeches=_parse_bool_int(EXCLUDE_SPEECHES, True),
        heartbeat_enabled=_parse_bool_int(HEARTBEAT_ENABLED, True),
        heartbeat_times_et=str(HEARTBEAT_TIMES_ET).strip() or "09:00,14:00,18:00",
        heartbeat_on_start=_parse_bool_int(HEARTBEAT_ON_START, False),
        health_alerts_enabled=_parse_bool_int(HEALTH_ALERTS_ENABLED, True),
        health_cooldown_minutes=max(1, _parse_int(HEALTH_COOLDOWN_MINUTES, 60)),
        health_state_path=str(HEALTH_STATE_PATH).strip() or ".state/health.json",
        atr_timeframe=(str(ATR_TIMEFRAME).strip().upper() or "M15"),
        atr_periods=max(14, _parse_int(ATR_PERIODS, 96)),
        atr_mult_extended=max(0.5, _parse_float(ATR_MULT_EXTENDED, 1.5)),
        spread_max_pips=max(0.1, _parse_float(SPREAD_MAX_PIPS, 2.5)),
        no_trade_if_overlap_min=max(1, _parse_int(NO_TRADE_IF_OVERLAP_MIN, 30)),
        no_trade_importance_min=max(1, _parse_int(NO_TRADE_IMPORTANCE_MIN, 3)),
        plan_mode="conditional" if PLAN_MODE not in {"conditional", "bias_only"} else PLAN_MODE,
        oanda_stale_minutes=max(1, _parse_int(OANDA_STALE_MINUTES, 10)),
        daily_health_summary_enabled=_parse_bool_int(DAILY_HEALTH_SUMMARY_ENABLED, True),
        daily_health_summary_time_et=str(DAILY_HEALTH_SUMMARY_TIME_ET).strip() or "18:30",
        calendar_audit_enabled=_parse_bool_int(CALENDAR_AUDIT_ENABLED, True),
        calendar_audit_lookahead_days=max(1, _parse_int(CALENDAR_AUDIT_LOOKAHEAD_DAYS, 7)),
        calendar_audit_min_events=max(0, _parse_int(CALENDAR_AUDIT_MIN_EVENTS, 3)),
        calendar_audit_importance_min=max(1, _parse_int(CALENDAR_AUDIT_IMPORTANCE_MIN, 2)),
        calendar_include_source_in_alerts=_parse_bool_int(CALENDAR_INCLUDE_SOURCE_IN_ALERTS, False),
        calendar_snapshot_path=str(CALENDAR_SNAPSHOT_PATH).strip() or ".state/calendar_snapshot.json",
        calendar_snapshot_max_age_minutes=max(1, _parse_int(CALENDAR_SNAPSHOT_MAX_AGE_MINUTES, 1440)),
        macro_context_enabled=_parse_bool_int(MACRO_CONTEXT_ENABLED, False),
        macro_refresh_minutes=max(5, _parse_int(MACRO_REFRESH_MINUTES, 360)),
        macro_cache_dir=str(MACRO_CACHE_DIR).strip() or ".cache/macro",
        fred_api_key=FRED_API_KEY,
        event_heuristics_enabled=_parse_bool_int(EVENT_HEURISTICS_ENABLED, False),
        telegram_token=os.getenv("TELEGRAM_BOT_TOKEN"),
        telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID"),
        oanda_token=os.getenv("OANDA_TOKEN"),
        oanda_account_id=os.getenv("OANDA_ACCOUNT_ID"),
        oanda_env=os.getenv("OANDA_ENV", "practice"),
        timezone=TIMEZONE,
    )


def require_calendar_keys() -> None:
    settings = get_settings()
    if settings.calendar_provider == "tradingeconomics" and not settings.te_api_key:
        raise RuntimeError("TE_API_KEY is required for calendar operations.")


def get_calendar_provider() -> str:
    provider = get_settings().calendar_provider
    if provider not in {"forexfactory", "tradingeconomics"}:
        return "forexfactory"
    return provider


def get_min_importance() -> int:
    return get_settings().min_importance


def get_max_events() -> int:
    return get_settings().max_events


def get_exclude_speeches() -> bool:
    return get_settings().exclude_speeches


def get_heartbeat_enabled() -> bool:
    return get_settings().heartbeat_enabled


def get_heartbeat_times_et() -> str:
    return get_settings().heartbeat_times_et


def get_heartbeat_on_start() -> bool:
    return get_settings().heartbeat_on_start


def get_health_alerts_enabled() -> bool:
    return get_settings().health_alerts_enabled


def get_health_cooldown_minutes() -> int:
    return get_settings().health_cooldown_minutes


def get_health_state_path() -> str:
    return get_settings().health_state_path


def get_atr_timeframe() -> str:
    return get_settings().atr_timeframe


def get_atr_periods() -> int:
    return get_settings().atr_periods


def get_atr_mult_extended() -> float:
    return get_settings().atr_mult_extended


def get_spread_max_pips() -> float:
    return get_settings().spread_max_pips


def get_no_trade_if_overlap_min() -> int:
    return get_settings().no_trade_if_overlap_min


def get_no_trade_importance_min() -> int:
    return get_settings().no_trade_importance_min


def get_plan_mode() -> str:
    return get_settings().plan_mode


def get_oanda_stale_minutes() -> int:
    return get_settings().oanda_stale_minutes


def get_daily_health_summary_enabled() -> bool:
    return get_settings().daily_health_summary_enabled


def get_daily_health_summary_time_et() -> str:
    return get_settings().daily_health_summary_time_et


def get_calendar_audit_enabled() -> bool:
    return get_settings().calendar_audit_enabled


def get_calendar_audit_lookahead_days() -> int:
    return get_settings().calendar_audit_lookahead_days


def get_calendar_audit_min_events() -> int:
    return get_settings().calendar_audit_min_events


def get_calendar_audit_importance_min() -> int:
    return get_settings().calendar_audit_importance_min


def get_calendar_include_source_in_alerts() -> bool:
    return get_settings().calendar_include_source_in_alerts


def get_calendar_snapshot_path() -> str:
    return get_settings().calendar_snapshot_path


def get_calendar_snapshot_max_age_minutes() -> int:
    return get_settings().calendar_snapshot_max_age_minutes


def get_macro_context_enabled() -> bool:
    return get_settings().macro_context_enabled


def get_macro_refresh_minutes() -> int:
    return get_settings().macro_refresh_minutes


def get_macro_cache_dir() -> str:
    return get_settings().macro_cache_dir


def get_fred_api_key() -> str | None:
    return get_settings().fred_api_key


def get_event_heuristics_enabled() -> bool:
    return get_settings().event_heuristics_enabled


def oanda_enabled() -> bool:
    settings = get_settings()
    return bool(settings.oanda_token and settings.oanda_account_id)


def telegram_enabled() -> bool:
    settings = get_settings()
    return bool(settings.telegram_token and settings.telegram_chat_id)


def get(key: str, default=None):
    return os.getenv(key, default)
