# Forex UI (Read-Only Dashboard)

This folder contains a viewer-only Flask + Jinja UI that **never talks to OANDA/FRED/ForexFactory directly**.
It only reads data from the existing backend API server (`fx_engine.runners.api_server`) via UI proxy routes:

- `GET /api_proxy/*`  →  proxies to backend `GET /api/*`

## Ports + Environment

- Backend default: `http://127.0.0.1:5000`
  - Override: `FX_API_BASE_URL`
- UI default: `http://127.0.0.1:5008`
  - Override: `FX_UI_WEB_PORT`

## Setup

From repo root:

```bash
python -m venv .venv-ui
source .venv-ui/bin/activate
pip install -r forex-ui/requirements.txt
```

## Run

1) Start backend API (from repo root):

```bash
python -m fx_engine.runners.api_server
```

2) Start UI (from repo root, in another terminal):

```bash
python forex-ui/app.py
```

Open:
- `http://127.0.0.1:5008/dashboard`

## Pages

- `/dashboard` – latest snapshot per pair
- `/analyze/<pair>` – chart + latest layer details
- `/history` – table view over recent EngineResult snapshots
- `/health` – engine operational health state
- `/eval` – local evaluation report viewer (if `data/eval/report_latest.*` exists)

## Eval Reports (Optional Local Files)

The UI can display/download:
- `data/eval/report_latest.md`
- `data/eval/report_latest.csv`

If missing, generate them from repo root:

```bash
python -m fx_engine.runners.evaluate_alerts --since-days 7 --max 200
python -m fx_engine.runners.eval_report
python -m fx_engine.runners.calibrate_expectancy
```

## Troubleshooting

- Backend unavailable:
  - The UI will still start, but `/api_proxy/*` will return `502 backend_unavailable`.
  - Fix: start backend `python -m fx_engine.runners.api_server`

- No engine data yet:
  - `/api/latest` / `/api/history` may return 404 if no JSONL logs exist.
  - Fix: run engine once `python -m fx_engine.runners.engine_run`

- Wrong backend base URL:
  - Set `FX_API_BASE_URL`, e.g.:
    - `export FX_API_BASE_URL=http://127.0.0.1:5000`

- UI port already in use:
  - Set `FX_UI_WEB_PORT`, e.g.:
    - `export FX_UI_WEB_PORT=5010`

