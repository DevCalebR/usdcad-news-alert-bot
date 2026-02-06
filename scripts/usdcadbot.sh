#!/bin/zsh
set -euo pipefail

BOT_DIR="${USDCAD_BOT_DIR:-/Users/caleb/Projects/usdcad-news-alert-bot}"
VENV_PYTHON="$BOT_DIR/venv/bin/python"

if [ ! -d "$BOT_DIR" ]; then
  echo "USD/CAD bot directory not found: $BOT_DIR" >&2
  exit 1
fi

if [ ! -x "$VENV_PYTHON" ]; then
  echo "Python venv missing at: $VENV_PYTHON" >&2
  exit 1
fi

export PYTHONUNBUFFERED=1
cd "$BOT_DIR"
if [ -f "$BOT_DIR/pyproject.toml" ]; then
  "$VENV_PYTHON" -m pip install -e . >/dev/null 2>&1 || true
fi
if ! "$VENV_PYTHON" -m usdcad_alerts heartbeat >/dev/null 2>&1; then
  export PYTHONPATH="$BOT_DIR/src"
fi
exec "$VENV_PYTHON" -m usdcad_alerts run
