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


def oanda_enabled() -> bool:
    settings = get_settings()
    return bool(settings.oanda_token and settings.oanda_account_id)


def telegram_enabled() -> bool:
    settings = get_settings()
    return bool(settings.telegram_token and settings.telegram_chat_id)


def get(key: str, default=None):
    return os.getenv(key, default)
