# FX News + Prediction Alert Bot (Plain Text)

This bot fetches upcoming US/Canada economic events, ranks them, and schedules plain-text alerts with optional USD/CAD context from OANDA.
By default it uses ForexFactory calendar scraping (free) with a local 10-minute cache to keep request frequency respectful.

## Prediction Alert Engine (Deterministic, Explainable, No Auto-Trading)
This repo now includes a deterministic, explainable “prediction alert engine” under `src/fx_engine/` (it does **not** place trades).

Initial supported pairs:
- `USD_JPY`, `USD_CAD`, `EUR_USD`, `GBP_USD`

Data sources (engine):
- OANDA: pricing + daily/weekly candles (single source of truth for FX pricing)
- ForexFactory: economic calendar
- FRED: slow-moving macro regime proxies (cached locally)

Engine output is fully schema'd (Pydantic) and persisted as JSONL to:
- `data/engine_logs/YYYY-MM-DD.jsonl`

FRED responses are cached to:
- `data/fred_cache/`

Operational state (dedupe + health) is stored in:
- `data/engine_state/last_alerts.json` (dedupe/cooldown)
- `data/engine_state/health.json` (engine health)

Operational defaults (override in code/config as needed):
- Dedupe window: 6h (one alert per `(pair,next_event)` within window)
- Daily engine health summary: 09:00 local (`America/New_York` by default)

Add/modify supported pairs via:
- `src/fx_engine/config/pairs.py`

Runtime integration:
- `python -m usdcad_alerts run` schedules the existing event alerts and also evaluates the FX engine on an interval (default every 5 minutes).
- Telegram is only sent when `DecisionState.should_alert=true`; suppressed runs are logged with reasons.

## macOS setup
1) Create and activate a virtual environment:
   `python3 -m venv venv && source venv/bin/activate`
2) Install dependencies:
   `pip install -r requirements.txt`
3) Install this repo as an editable package (so `python -m usdcad_alerts ...` works):
   `pip install -e .`
4) Create `.env`:
   `cp .env.example .env` (or create it manually with the template below)

## .env template
```
TE_API_KEY=your_tradingeconomics_key
FRED_API_KEY=your_fred_api_key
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
FX_UI_PORT=5000
```

Notes:
- Default calendar provider is `forexfactory`.
- Set `CALENDAR_PROVIDER=tradingeconomics` to use TradingEconomics (`TE_API_KEY` required in that mode).
- The prediction engine does **not** use TradingEconomics.
- `FRED_API_KEY` is required for the engine’s macro regime layer (missing key suppresses alerts).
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
- Prediction engine logs rotate daily under `data/engine_logs/`.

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
- Run the FX engine once (prints to stdout, writes JSONL log):
  `python -m fx_engine.runners.engine_run`
- Run the (read-only) API server for future frontend work:
  `python -m fx_engine.runners.api_server`
- Post-event evaluation (requires OANDA creds; reads `data/engine_logs/*.jsonl` and writes to `data/eval/`):
  `python -m fx_engine.runners.evaluate_alerts --since-days 7 --max 200`
- Generate latest evaluation report (Markdown + CSV under `data/eval/`):
  `python -m fx_engine.runners.eval_report`
- Calibrate expectancy medians from evaluation records (writes `data/eval/expectancy_calibrated.json`):
  `python -m fx_engine.runners.calibrate_expectancy`
- Send a test alert:
  `python -m usdcad_alerts test-notify`
- Send an immediate heartbeat:
  `python -m usdcad_alerts heartbeat`
- Run the scheduler:
  `python -m usdcad_alerts run`

API examples:
```bash
export FX_UI_PORT=5000  # optional
curl 'http://127.0.0.1:5000/api/pairs'
curl 'http://127.0.0.1:5000/api/latest?pair=USD_CAD'
curl 'http://127.0.0.1:5000/api/history?pair=USD_CAD&limit=50'
curl 'http://127.0.0.1:5000/api/health'
```

## Post-Event Evaluation + Expectancy (Calibration First)
The engine is deterministic. To improve rules over time without ML, the repo includes a cheap post-event evaluator that:
- Replays past engine alerts (from `data/engine_logs/`)
- Samples OANDA mid prices around the event time (M1 candles)
- Computes simple outcome stats (60m abs move in ATR units) and labels outcomes deterministically

Artifacts:
- Evaluation records: `data/eval/alerts_eval_YYYY-MM-DD.jsonl`
- Report: `data/eval/report_latest.md` + `data/eval/report_latest.csv`
- Calibrated expectancy registry: `data/eval/expectancy_calibrated.json`

Workflow:
1) Run evaluator (after events have occurred):
   `python -m fx_engine.runners.evaluate_alerts --since-days 7 --max 200`
2) Generate report:
   `python -m fx_engine.runners.eval_report`
3) Calibrate expectancy medians:
   `python -m fx_engine.runners.calibrate_expectancy`
4) (Optional) Enable expectancy filter gate only after calibration:
   - Edit `src/fx_engine/config/thresholds.py` and set `EXPECTANCY_FILTER_ENABLED = True`
   - The engine will suppress events with calibrated expectancy below `EXPECTANCY_MIN_ABS_MOVE_ATR_60M`

## Restart & Recovery (macOS)
This bot is designed to run continuously via `launchd` (user LaunchAgent).

1) Install/update the launch script and agent:
   `mkdir -p ~/bin ~/Library/LaunchAgents`
   `cp scripts/usdcadbot.sh ~/bin/usdcadbot.sh`
   `chmod +x ~/bin/usdcadbot.sh`
   `cp launchd/com.usdcadbot.plist ~/Library/LaunchAgents/com.usdcadbot.plist`
   `./venv/bin/python -m pip install -e .`
2) Reload the agent (bootout + bootstrap + kickstart):
   `launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.usdcadbot.plist || true`
   `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.usdcadbot.plist`
   `launchctl kickstart -k gui/$(id -u)/com.usdcadbot`
3) Check status:
   `launchctl print gui/$(id -u)/com.usdcadbot | head -n 60`
4) Stop the agent:
   `launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.usdcadbot.plist`
5) Check logs:
   - `tail -n 200 /tmp/usdcadbot.out`
   - `tail -n 200 /tmp/usdcadbot.err`
   - Structured logs: `logs/usdcadbot.jsonl`
6) Manual health check from repo root:
   `./venv/bin/python -m usdcad_alerts heartbeat`
7) Verify Telegram is working:
   `./venv/bin/python -m usdcad_alerts test-notify`

Notes:
- Update `launchd/com.usdcadbot.plist` and `scripts/usdcadbot.sh` if you move the repo.
- The LaunchAgent uses `~/bin/usdcadbot.sh` and restarts automatically if the process exits.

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
