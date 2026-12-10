"""Client for the Knovia Chatbot Evaluator's HTTP API (the same calls its web page makes).

Flow for one evaluation:

    POST /api/upload                          conversation JSON   -> {upload_id, stats}
    POST /api/uploads/{upload_id}/answer-key  qa.txt
    POST /api/evaluate/{upload_id}                                 -> {id, status}
    GET  /api/runs/{run_id}                   until status is no longer queued / running
    GET  /api/results/{run_id}/export?format=json|csv|pdf

The API is described by the evaluator itself at /openapi.json.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx

#: Statuses that mean "still working" (the evaluator page polls while it sees these).
IN_PROGRESS = ("queued", "running")


class EvaluatorError(RuntimeError):
    """A failed call. `retryable`: a network problem or a 5xx, so the same call may work
    if tried again; False for answers that will not change (4xx, bad JSON)."""

    def __init__(self, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class EvaluatorClient:
    def __init__(
        self,
        base_url: str,
        timeout_s: float = 60.0,
        connect_timeout_s: float = 5.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        """`connect_timeout_s`: how long to wait for the connection to open. On the LAN a
        live evaluator connects in milliseconds, so a short wait finds a dead one quickly
        (Windows alone gives up after ~21 s). `timeout_s` covers the rest (uploads, PDF)."""
        self.base_url = base_url.rstrip("/")
        timeout = httpx.Timeout(timeout_s, connect=connect_timeout_s)
        self._http = httpx.Client(base_url=self.base_url, timeout=timeout, transport=transport)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> EvaluatorClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- calls ---------------------------------------------------------------

    def health(self) -> dict[str, Any]:
        return self._json("GET", "/api/health")

    def upload_conversation(self, path: Path, name: str | None = None) -> dict[str, Any]:
        """`name`: the file name the evaluator shows (default: the file's own name)."""
        with path.open("rb") as fh:
            return self._json("POST", "/api/upload", files={"file": (name or path.name, fh, "application/json")})

    def set_answer_key(self, upload_id: str, path: Path, name: str | None = None) -> dict[str, Any]:
        with path.open("rb") as fh:
            return self._json(
                "POST", f"/api/uploads/{upload_id}/answer-key", files={"file": (name or path.name, fh, "text/plain")}
            )

    def start_evaluation(self, upload_id: str) -> dict[str, Any]:
        return self._json("POST", f"/api/evaluate/{upload_id}")

    def run_status(self, run_id: str) -> dict[str, Any]:
        return self._json("GET", f"/api/runs/{run_id}")

    def export(self, run_id: str, fmt: str) -> bytes:
        response = self._request("GET", f"/api/results/{run_id}/export", params={"format": fmt})
        return response.content

    # -- plumbing ------------------------------------------------------------

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = self._http.request(method, path, **kwargs)
        except httpx.TransportError as exc:  # no connection, timeout, connection dropped
            raise EvaluatorError(f"{method} {self.base_url}{path} failed: {_describe(exc)}", retryable=True) from exc
        except httpx.HTTPError as exc:
            raise EvaluatorError(f"{method} {self.base_url}{path} failed: {_describe(exc)}") from exc
        if response.status_code >= 400:
            raise EvaluatorError(
                f"{method} {path} returned {response.status_code}: {_error_text(response)}",
                retryable=response.status_code >= 500,
            )
        return response

    def _json(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        response = self._request(method, path, **kwargs)
        try:
            data = response.json()
        except ValueError as exc:
            raise EvaluatorError(f"{method} {path}: the answer is not JSON") from exc
        if not isinstance(data, dict):
            raise EvaluatorError(f"{method} {path}: expected a JSON object, got {type(data).__name__}")
        return data


def _describe(exc: httpx.HTTPError) -> str:
    """The error's text, or its type when it has none (httpx timeouts often carry no text)."""
    return str(exc) or type(exc).__name__


def _error_text(response: httpx.Response) -> str:
    """The evaluator's own message (FastAPI 'detail', or 'message' + 'errors'), else the body."""
    try:
        data = response.json()
    except ValueError:
        return response.text[:300]
    if isinstance(data, dict):
        detail = data.get("detail") or data.get("message")
        if isinstance(detail, list):  # FastAPI validation errors
            return "; ".join(f"{'.'.join(map(str, d.get('loc', [])))}: {d.get('msg')}" for d in detail)[:300]
        if detail:
            return str(detail)[:300]
    return str(data)[:300]
