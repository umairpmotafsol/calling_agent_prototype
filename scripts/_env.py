"""Small helpers shared by the setup scripts: load .env and write keys back to it."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"
sys.path.insert(0, str(ROOT))

load_dotenv(ENV_PATH)


def require(*names: str) -> dict[str, str]:
    values = {n: os.getenv(n, "").strip() for n in names}
    missing = [n for n, v in values.items() if not v]
    if missing:
        sys.exit(f"Missing in .env: {', '.join(missing)}")
    return values


def set_env(updates: dict[str, str]) -> None:
    """Set or replace KEY=value lines in .env, keeping everything else as is."""
    text = ENV_PATH.read_text(encoding="utf-8") if ENV_PATH.exists() else ""
    for key, value in updates.items():
        line = f"{key}={value}"
        pattern = re.compile(rf"^{re.escape(key)}=.*$", re.MULTILINE)
        if pattern.search(text):
            text = pattern.sub(lambda _m: line, text)
        else:
            text = text.rstrip("\n") + f"\n{line}\n"
        os.environ[key] = value
    ENV_PATH.write_text(text, encoding="utf-8")
    print(f"Updated .env: {', '.join(updates)}")
