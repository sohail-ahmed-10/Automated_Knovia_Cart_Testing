"""
Local settings, read from Automate_upto_catalog/.env (gitignored):

    GEMINI_API_KEY=your-key
    GEMINI_MODEL=gemini-3.5-flash-lite

The file is re-read on every run, so edits take effect without restarting the server.
Environment variables with the same names are used when .env does not set a value.
"""

import os
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"


def _read_env_file():
    values = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                values[k.strip()] = v.strip().strip('"').strip("'")
    return values


def _get(name):
    return _read_env_file().get(name) or os.environ.get(name) or None


def gemini_api_key():
    return _get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")


def gemini_model():
    return _get("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL
