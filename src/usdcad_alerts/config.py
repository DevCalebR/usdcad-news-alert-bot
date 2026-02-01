import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()

TIMEZONE = os.getenv("TIMEZONE", "America/New_York")


@dataclass(frozen=True)
class Settings:
    te_api_key: str | None
    telegram_token: str | None
    telegram_chat_id: str | None
    oanda_token: str | None
    oanda_account_id: str | None
    oanda_env: str
    timezone: str


def get_settings() -> Settings:
    return Settings(
        te_api_key=os.getenv("TE_API_KEY"),
        telegram_token=os.getenv("TELEGRAM_BOT_TOKEN"),
        telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID"),
        oanda_token=os.getenv("OANDA_TOKEN"),
        oanda_account_id=os.getenv("OANDA_ACCOUNT_ID"),
        oanda_env=os.getenv("OANDA_ENV", "practice"),
        timezone=TIMEZONE,
    )


def require_calendar_keys() -> None:
    settings = get_settings()
    if not settings.te_api_key:
        raise RuntimeError("TE_API_KEY is required for calendar operations.")


def oanda_enabled() -> bool:
    settings = get_settings()
    return bool(settings.oanda_token and settings.oanda_account_id)


def telegram_enabled() -> bool:
    settings = get_settings()
    return bool(settings.telegram_token and settings.telegram_chat_id)


def get(key: str, default=None):
    return os.getenv(key, default)
