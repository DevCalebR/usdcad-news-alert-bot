# USD/CAD News Alert Bot (Plain Text)

This bot fetches upcoming US/Canada economic events, ranks them, and schedules plain-text alerts with optional USD/CAD context from OANDA.
By default it uses ForexFactory calendar scraping (free) with a local 10-minute cache to keep request frequency respectful.

## macOS setup
1) Create and activate a virtual environment:
   `python3 -m venv venv && source venv/bin/activate`
2) Install dependencies:
   `pip install -r requirements.txt`
3) Create `.env`:
   `cp .env.example .env` (or create it manually with the template below)

## .env template
```
TE_API_KEY=your_tradingeconomics_key
CALENDAR_PROVIDER=forexfactory
MIN_IMPORTANCE=2
MAX_EVENTS=12
EXCLUDE_SPEECHES=1
HEARTBEAT_ENABLED=1
HEARTBEAT_TIMES_ET=09:00,14:00,18:00
HEARTBEAT_ON_START=0
HEALTH_ALERTS_ENABLED=1
HEALTH_COOLDOWN_MINUTES=60
HEALTH_STATE_PATH=.state/health.json
TELEGRAM_BOT_TOKEN=your_telegram_bot_token
TELEGRAM_CHAT_ID=your_chat_id
OANDA_TOKEN=your_oanda_token
OANDA_ACCOUNT_ID=your_oanda_account_id
OANDA_ENV=practice
ATR_TIMEFRAME=M15
ATR_PERIODS=96
ATR_MULT_EXTENDED=1.5
SPREAD_MAX_PIPS=2.5
NO_TRADE_IF_OVERLAP_MIN=30
NO_TRADE_IMPORTANCE_MIN=3
PLAN_MODE=conditional
OANDA_STALE_MINUTES=10
DAILY_HEALTH_SUMMARY_ENABLED=1
DAILY_HEALTH_SUMMARY_TIME_ET=18:30
CALENDAR_AUDIT_ENABLED=1
CALENDAR_AUDIT_LOOKAHEAD_DAYS=7
CALENDAR_AUDIT_MIN_EVENTS=3
CALENDAR_AUDIT_IMPORTANCE_MIN=2
CALENDAR_INCLUDE_SOURCE_IN_ALERTS=0
CALENDAR_SNAPSHOT_PATH=.state/calendar_snapshot.json
CALENDAR_SNAPSHOT_MAX_AGE_MINUTES=1440
EVENT_HEURISTICS_ENABLED=0
TIMEZONE=America/New_York
```

Notes:
- Default calendar provider is `forexfactory`.
- Set `CALENDAR_PROVIDER=tradingeconomics` to use TradingEconomics (`TE_API_KEY` required in that mode).
- `MIN_IMPORTANCE` drops low-impact events (default `2`).
- `MAX_EVENTS` caps ranked events sent to scheduler/list output (default `12`).
- `EXCLUDE_SPEECHES=1` removes speech-only events like "FOMC Member ... Speaks" (default enabled).
- `HEARTBEAT_ENABLED=1` enables automatic heartbeat status alerts while the bot is running.
- `HEARTBEAT_TIMES_ET` sets comma-separated daily heartbeat times in ET (default `09:00,14:00,18:00`).
- `HEARTBEAT_ON_START=1` sends one immediate heartbeat right after scheduler startup (default off).
- `HEALTH_ALERTS_ENABLED=1` sends health/failure alerts for calendar, scheduler, OANDA, and delivery issues.
- `HEALTH_COOLDOWN_MINUTES` throttles duplicate health keys (default `60`).
- `HEALTH_STATE_PATH` stores cooldown state on disk (default `.state/health.json`) so restarts do not spam.
- Telegram and OANDA are optional; alerts fall back to stdout if Telegram is missing.
- `OANDA_ENV` can be `practice` or `live`.
- `ATR_TIMEFRAME` and `ATR_PERIODS` control ATR context used in no-trade checks.
- `ATR_MULT_EXTENDED` defines when price is already extended vs ATR (default `1.5`).
- `SPREAD_MAX_PIPS` blocks trade plans when spread is too wide (default `2.5`).
- `NO_TRADE_IF_OVERLAP_MIN` sets overlap window for nearby high-impact events (default `30`).
- `NO_TRADE_IMPORTANCE_MIN` keeps trade suggestions for high-importance releases only (default `3`).
- `PLAN_MODE=conditional` outputs two-sided conditional plans (`bias_only` for lighter output).
- `OANDA_STALE_MINUTES` warns when latest OANDA candle is older than this threshold (default `10`).
- `DAILY_HEALTH_SUMMARY_ENABLED=1` enables one concise health summary each day.
- `DAILY_HEALTH_SUMMARY_TIME_ET` sets summary time in ET (default `18:30`).
- `CALENDAR_AUDIT_ENABLED=1` enables daily calendar completeness audit (default on).
- `CALENDAR_AUDIT_LOOKAHEAD_DAYS` sets audit window in days (default `7`).
- `CALENDAR_AUDIT_MIN_EVENTS` sets minimum expected events in window (default `3`).
- `CALENDAR_AUDIT_IMPORTANCE_MIN` filters audit count to this importance or higher (default `2`).
- `CALENDAR_INCLUDE_SOURCE_IN_ALERTS=1` appends calendar source at the bottom of alerts (default off).
- `CALENDAR_SNAPSHOT_PATH` sets the parsed snapshot fallback path (default `.state/calendar_snapshot.json`).
- `CALENDAR_SNAPSHOT_MAX_AGE_MINUTES` limits snapshot fallback age (default `1440`).
- `EVENT_HEURISTICS_ENABLED=1` appends event-type heuristic line to pre-event alerts (default off).
- Macro series configuration lives in `config/macro_series.json` (edit series IDs there).
- If ForexFactory parsing looks broken, the latest raw page is saved to `.state/ff_last.html` for debugging.
- ForexFactory HTML is cached at `.cache/forexfactory_calendar.html` for 10 minutes.
- Calendar source banners show `cache (stale)` when a stale cached page is used after a failed live fetch.

## Telegram setup (BotFather + chat ID)
1) In Telegram, talk to `@BotFather` and create a bot with `/newbot`.
2) Copy the bot token into `TELEGRAM_BOT_TOKEN`.
3) Get your chat ID:
   - Start a conversation with your bot and send a message.
   - Visit `https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates` in a browser.
   - Find `chat.id` in the response and set `TELEGRAM_CHAT_ID`.

## OANDA token notes
- Create a personal access token in the OANDA portal.
- Use the practice account unless you explicitly want live.
- `OANDA_ACCOUNT_ID` is required for context; otherwise context is disabled.

## Commands
- List upcoming events:
  `python -m usdcad_alerts list-events`
- Send a test alert:
  `python -m usdcad_alerts test-notify`
- Run the scheduler:
  `python -m usdcad_alerts run`

## Example alert output
```
USD/CAD ALERT (T-60m)
Event: CPI (United States)
Time (ET): 2026-02-01 08:30 ET
Forecast: 2.1
Previous: 1.9
Bias: BUY | Confidence: 0.70
Expected volatility: high
No-trade: Price sitting at/above prior day high.
Levels: close=1.34567 PDH=1.34650 PDL=1.33920 ATR(H1,14)=0.00180
Plan before: Keep size small or stay flat until data prints. | Set alerts around prior day high/low if available. | Invalidation: bias is void if price breaks opposite level pre-release.
```
