from __future__ import annotations

import json
import os
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen

try:
    from flask import Flask, Response, jsonify, redirect, render_template, request, send_file, url_for

    _FLASK_AVAILABLE = True
except Exception:  # pragma: no cover
    # This repo's CI / sandbox may not have network access to install Flask. We keep a tiny
    # stdlib fallback so the UI can still start and serve helpful HTML.
    Flask = None  # type: ignore[assignment]
    Response = None  # type: ignore[assignment]
    jsonify = None  # type: ignore[assignment]
    redirect = None  # type: ignore[assignment]
    render_template = None  # type: ignore[assignment]
    request = None  # type: ignore[assignment]
    send_file = None  # type: ignore[assignment]
    url_for = None  # type: ignore[assignment]
    _FLASK_AVAILABLE = False


def _repo_root() -> Path:
    # forex-ui/app.py -> repo root is one level up
    return Path(__file__).resolve().parents[1]


def _backend_base_url() -> str:
    return str(os.getenv("FX_API_BASE_URL", "http://127.0.0.1:5000")).rstrip("/")


def _ui_port() -> int:
    return int(os.getenv("FX_UI_WEB_PORT", "5008"))


def _proxy_get_bytes(
    subpath: str,
    *,
    query: dict[str, str] | None = None,
) -> tuple[int, bytes, str]:
    base = _backend_base_url()
    url = f"{base}/api/{subpath.lstrip('/')}"
    if query:
        url = url + "?" + urlencode(query)

    req = Request(url, method="GET", headers={"Accept": "application/json"})
    try:
        with urlopen(req, timeout=6) as resp:
            body = resp.read()
            ct = resp.headers.get("Content-Type", "application/json; charset=utf-8")
            return int(resp.status), body, ct
    except HTTPError as exc:
        try:
            body = exc.read() or b""
        except Exception:
            body = b""
        if not body:
            body = json.dumps({"error": f"backend_http_{exc.code}"}).encode("utf-8")
        return int(exc.code), body, "application/json; charset=utf-8"
    except (URLError, TimeoutError, OSError) as exc:
        body = json.dumps(
            {
                "error": "backend_unavailable",
                "backend": base,
                "detail": str(exc),
            }
        ).encode("utf-8")
        return 502, body, "application/json; charset=utf-8"


def _proxy_get_flask(subpath: str, *, query: dict[str, str] | None = None) -> Response:  # type: ignore[name-defined]
    status, body, ct = _proxy_get_bytes(subpath, query=query)
    out = Response(body, status=status)  # type: ignore[call-arg]
    out.headers["Content-Type"] = ct
    return out


def _eval_paths() -> tuple[Path, Path]:
    root = _repo_root()
    return root / "data/eval/report_latest.md", root / "data/eval/report_latest.csv"


if _FLASK_AVAILABLE:
    app = Flask(__name__)  # type: ignore[call-arg]
    app.config["TEMPLATES_AUTO_RELOAD"] = True

    @app.get("/")
    def index() -> Response:  # type: ignore[name-defined]
        return redirect(url_for("dashboard"))  # type: ignore[misc]

    @app.get("/dashboard")
    def dashboard() -> str:
        return render_template("dashboard.html", backend_base=_backend_base_url())  # type: ignore[misc]

    @app.get("/analyze/<pair>")
    def analyze(pair: str) -> str:
        pair = (pair or "").upper()
        return render_template("analyze.html", pair=pair, backend_base=_backend_base_url())  # type: ignore[misc]

    @app.get("/history")
    def history() -> str:
        return render_template("history.html", backend_base=_backend_base_url())  # type: ignore[misc]

    @app.get("/health")
    def health() -> str:
        return render_template("health.html", backend_base=_backend_base_url())  # type: ignore[misc]

    @app.get("/eval")
    def eval_page() -> str:
        md_path, csv_path = _eval_paths()
        md_text: str | None = None
        csv_preview: str | None = None
        csv_exists = csv_path.exists()
        md_exists = md_path.exists()

        if md_exists:
            try:
                md_text = md_path.read_text(encoding="utf-8")
            except Exception:
                md_text = None

        if csv_exists:
            try:
                lines: list[str] = []
                with csv_path.open("r", encoding="utf-8") as f:
                    for _ in range(25):
                        line = f.readline()
                        if not line:
                            break
                        lines.append(line.rstrip("\n"))
                csv_preview = "\n".join(lines)
            except Exception:
                csv_preview = None

        return render_template(  # type: ignore[misc]
            "eval.html",
            backend_base=_backend_base_url(),
            md_exists=md_exists,
            csv_exists=csv_exists,
            md_text=md_text,
            csv_preview=csv_preview,
        )

    @app.get("/eval/report_latest.md")
    def eval_download_md() -> Response:  # type: ignore[name-defined]
        md_path, _ = _eval_paths()
        if not md_path.exists():
            return jsonify({"error": "not_found", "message": "report_latest.md not found"}), 404  # type: ignore[misc]
        return send_file(  # type: ignore[misc]
            md_path,
            mimetype="text/markdown",
            as_attachment=True,
            download_name="report_latest.md",
        )

    @app.get("/eval/report_latest.csv")
    def eval_download_csv() -> Response:  # type: ignore[name-defined]
        _, csv_path = _eval_paths()
        if not csv_path.exists():
            return jsonify({"error": "not_found", "message": "report_latest.csv not found"}), 404  # type: ignore[misc]
        return send_file(  # type: ignore[misc]
            csv_path,
            mimetype="text/csv",
            as_attachment=True,
            download_name="report_latest.csv",
        )

    # Viewer-only API proxy routes (never call OANDA/FRED/FF directly from the UI).
    @app.get("/api_proxy/<path:subpath>")
    def api_proxy(subpath: str) -> Response:  # type: ignore[name-defined]
        query: dict[str, str] = {}
        for k, v in request.args.items():  # type: ignore[union-attr]
            query[str(k)] = str(v)
        return _proxy_get_flask(subpath, query=query)

    @app.get("/api_proxy")
    def api_proxy_root() -> Response:  # type: ignore[name-defined]
        return jsonify(  # type: ignore[misc]
            {
                "ok": True,
                "backend": _backend_base_url(),
                "now": datetime.utcnow().isoformat() + "Z",
                "routes": [
                    "/api_proxy/pairs",
                    "/api_proxy/latest?pair=EUR_USD",
                    "/api_proxy/history?pair=EUR_USD&limit=50",
                    "/api_proxy/health",
                ],
            }
        )


def _fallback_html() -> bytes:
    body = """
<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>Forex UI</title>
    <style>
      body { font-family: system-ui, -apple-system, Segoe UI, Roboto, Helvetica, Arial, sans-serif; padding: 32px; }
      code, pre { font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", "Courier New", monospace; }
      .box { max-width: 760px; padding: 20px; border: 1px solid #ddd; border-radius: 12px; background: #fafafa; }
    </style>
  </head>
  <body>
    <div class="box">
      <h1>Forex UI</h1>
      <p>This UI is implemented with Flask + Jinja templates, but Flask is not installed in this environment.</p>
      <p>Install requirements and re-run:</p>
      <pre>pip install -r forex-ui/requirements.txt
python forex-ui/app.py</pre>
      <p>Backend proxy base: <code>__BACKEND__</code></p>
    </div>
  </body>
</html>
""".strip()
    body = body.replace("__BACKEND__", _backend_base_url())
    return body.encode("utf-8")


class _FallbackHandler(BaseHTTPRequestHandler):  # pragma: no cover
    server_version = "forex-ui-fallback/1.0"

    def log_message(self, fmt: str, *args: object) -> None:
        return

    def _send(self, *, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path or "/"
        query = parse_qs(parsed.query)

        if path == "/":
            self.send_response(HTTPStatus.FOUND)
            self.send_header("Location", "/dashboard")
            self.end_headers()
            return

        if path.startswith("/api_proxy/"):
            subpath = path[len("/api_proxy/") :]
            flat_query = {k: (v[0] if v else "") for k, v in (query or {}).items()}
            status, body, ct = _proxy_get_bytes(subpath, query=flat_query)
            self._send(status=status, body=body, content_type=ct)
            return

        if path == "/api_proxy":
            body = json.dumps(
                {
                    "ok": True,
                    "backend": _backend_base_url(),
                    "now": datetime.utcnow().isoformat() + "Z",
                    "routes": [
                        "/api_proxy/pairs",
                        "/api_proxy/latest?pair=EUR_USD",
                        "/api_proxy/history?pair=EUR_USD&limit=50",
                        "/api_proxy/health",
                    ],
                },
                ensure_ascii=True,
            ).encode("utf-8")
            self._send(status=200, body=body, content_type="application/json; charset=utf-8")
            return

        # Minimal HTML placeholder for all UI pages.
        if path in ("/dashboard", "/history", "/health", "/eval") or path.startswith("/analyze/"):
            self._send(status=200, body=_fallback_html(), content_type="text/html; charset=utf-8")
            return

        body = json.dumps({"error": "not_found"}).encode("utf-8")
        self._send(status=404, body=body, content_type="application/json; charset=utf-8")


def main() -> None:
    port = _ui_port()
    print(f"Forex UI listening on http://127.0.0.1:{port}")
    print(f"Backend base URL: {_backend_base_url()}")
    if _FLASK_AVAILABLE:
        app.run(host="127.0.0.1", port=port, debug=False)  # type: ignore[union-attr]
        return

    server = ThreadingHTTPServer(("127.0.0.1", port), _FallbackHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
