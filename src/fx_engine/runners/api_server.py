from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

from fx_engine.config import pairs as pairs_config
from fx_engine.ops.health import DEFAULT_HEALTH_PATH, default_health_state
from fx_engine.ops.state import read_json


def _tz() -> ZoneInfo:
    return ZoneInfo(os.getenv("TIMEZONE", "America/New_York"))


def _json_response(handler: BaseHTTPRequestHandler, *, status: int, payload: Any) -> None:
    body = json.dumps(payload, ensure_ascii=True).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _error(handler: BaseHTTPRequestHandler, *, status: int, message: str) -> None:
    _json_response(handler, status=status, payload={"error": message})


def _iter_jsonl_lines_reverse(path: Path, *, chunk_size: int = 8192) -> Iterator[str]:
    # Reads a text file in reverse without loading it all into memory.
    with path.open("rb") as f:
        f.seek(0, 2)
        pos = f.tell()
        buffer = b""
        while pos > 0:
            read_size = min(chunk_size, pos)
            pos -= read_size
            f.seek(pos)
            chunk = f.read(read_size)
            buffer = chunk + buffer
            lines = buffer.split(b"\n")
            buffer = lines[0]
            for raw in reversed(lines[1:]):
                if not raw:
                    continue
                yield raw.decode("utf-8", errors="replace")
        if buffer:
            yield buffer.decode("utf-8", errors="replace")


def _recent_log_paths(*, days: int) -> list[Path]:
    base = Path("data/engine_logs")
    now_local = datetime.now(_tz())
    out: list[Path] = []
    for i in range(max(1, days)):
        d = (now_local - timedelta(days=i)).strftime("%Y-%m-%d")
        out.append(base / f"{d}.jsonl")
    return out


def _iter_engine_results_for_pair(*, pair: str, log_paths: list[Path]) -> Iterator[dict[str, Any]]:
    for path in log_paths:
        if not path.exists():
            continue
        for line in _iter_jsonl_lines_reverse(path):
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if not isinstance(obj, dict):
                continue
            if str(obj.get("pair")) != pair:
                continue
            yield obj


class ApiHandler(BaseHTTPRequestHandler):
    server_version = "fx-engine-api/1.0"

    def log_message(self, fmt: str, *args: object) -> None:  # pragma: no cover
        # Quiet by default; can be enabled by running with PYTHONUNBUFFERED and capturing stdout if desired.
        return

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if path == "/api/pairs":
            _json_response(self, status=HTTPStatus.OK, payload=sorted(pairs_config.list_instruments()))
            return

        if path == "/api/health":
            payload = read_json(DEFAULT_HEALTH_PATH)
            if isinstance(payload, dict):
                _json_response(self, status=HTTPStatus.OK, payload=payload)
                return
            _json_response(
                self,
                status=HTTPStatus.OK,
                payload=default_health_state(now_utc=datetime.now(timezone.utc)),
            )
            return

        if path in ("/api/latest", "/api/history"):
            pair = (query.get("pair", [""])[0] or "").strip().upper()
            if not pair:
                _error(self, status=HTTPStatus.BAD_REQUEST, message="Missing required query param: pair")
                return
            if pair not in pairs_config.PAIRS:
                _error(self, status=HTTPStatus.BAD_REQUEST, message=f"Unknown pair {pair}. See /api/pairs.")
                return

            if path == "/api/latest":
                for obj in _iter_engine_results_for_pair(pair=pair, log_paths=_recent_log_paths(days=7)):
                    _json_response(self, status=HTTPStatus.OK, payload=obj)
                    return
                _error(self, status=HTTPStatus.NOT_FOUND, message=f"No EngineResult found for {pair} in recent logs.")
                return

            raw_limit = (query.get("limit", ["50"])[0] or "50").strip()
            try:
                limit = max(1, min(500, int(raw_limit)))
            except Exception:
                _error(self, status=HTTPStatus.BAD_REQUEST, message=f"Invalid limit: {raw_limit!r}")
                return

            out: list[dict[str, Any]] = []
            for obj in _iter_engine_results_for_pair(pair=pair, log_paths=_recent_log_paths(days=14)):
                out.append(obj)
                if len(out) >= limit:
                    break
            if not out:
                _error(self, status=HTTPStatus.NOT_FOUND, message=f"No EngineResult found for {pair} in recent logs.")
                return
            _json_response(self, status=HTTPStatus.OK, payload=out)
            return

        _error(self, status=HTTPStatus.NOT_FOUND, message="Not found")


def main() -> None:
    port = int(os.getenv("FX_UI_PORT", "5000"))
    server = ThreadingHTTPServer(("127.0.0.1", port), ApiHandler)
    print(f"FX engine API server listening on http://127.0.0.1:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

