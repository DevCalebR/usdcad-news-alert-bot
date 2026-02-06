from __future__ import annotations

import os
from pathlib import Path

try:
    from dotenv import load_dotenv as _dotenv_load
except Exception:  # pragma: no cover - fallback for missing dependency
    _dotenv_load = None


def load_dotenv(path: str | None = None) -> None:
    env_path = Path(path) if path else Path.cwd() / ".env"
    if not env_path.exists():
        return
    if _dotenv_load is not None:
        _dotenv_load(dotenv_path=env_path, override=False)
        return

    try:
        content = env_path.read_text(encoding="utf-8")
    except Exception:
        return

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if (value.startswith("\"") and value.endswith("\"")) or (
            value.startswith("'") and value.endswith("'")
        ):
            value = value[1:-1]
        os.environ.setdefault(key, value)
