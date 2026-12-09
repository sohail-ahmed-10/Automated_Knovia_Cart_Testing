"""Read-only checks against the chat app's API (no LLM calls).

Used before a run that skips stage 3, to record which catalog is active.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any


class ChatApiError(RuntimeError):
    pass


def _get(url: str, timeout: float) -> Any:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 (local URL from settings)
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise ChatApiError(f"GET {url} failed: {exc}") from exc


def active_catalog(api_url: str, timeout: float = 5.0) -> dict[str, Any]:
    """Model status, active catalog size and its categories, from /health and /v1/categories."""
    health = _get(f"{api_url}/health", timeout)
    catalog = health.get("catalog") or {}
    info: dict[str, Any] = {
        "model": (health.get("model") or {}).get("id"),
        "model_ready": (health.get("model") or {}).get("ready"),
        "catalog_active": bool(catalog.get("active")),
        "total_products": catalog.get("total_products"),
        "categories": [],
    }
    if info["catalog_active"]:
        cats = _get(f"{api_url}/v1/categories", timeout)
        info["categories"] = [
            {"category": c.get("category"), "products": c.get("product_count")}
            for c in cats.get("categories", [])
        ]
    return info
