"""The Knovia Cart API, called the way Knovia core calls it (module contract v1).

- `active_catalog`: read-only checks before a run (no LLM calls): /health and /v1/categories.
- `ChatClient.send`: one chat turn, POST /v1/chat in JSON mode. The JSON answer carries the
  turn's status (ok / blocked / error), which the SSE stream does not.

Contract v1 (app/contract.py and app/main.py in the Cart repo, milestone/M1-soft-launch):
the body is {message, conversation_id?, context: {cart}}; any other field is refused. Cart
answers in one language, the store's. Locally (`make run`) Cart serves its dev tenant, so no
X-Knovia-Tenant-Id is needed; set one to test another tenant.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx

#: Contract v1's message limit (MAX_INPUT_CHARS in Cart).
MAX_MESSAGE_CHARS = 4000
#: Longest wait for a connection to Cart to open.
CONNECT_TIMEOUT_S = 5.0


class ChatApiError(RuntimeError):
    pass


class ChatTimeout(ChatApiError):
    pass


def _error_message(response: httpx.Response) -> str:
    """The contract's {"error": {"message"}} (or FastAPI's "detail"), else the status alone."""
    try:
        body = response.json()
    except ValueError:
        return f"HTTP {response.status_code}"
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict) and error.get("message"):
        return f"HTTP {response.status_code}: {error['message']}"
    if isinstance(body, dict) and isinstance(body.get("detail"), str):
        return f"HTTP {response.status_code}: {body['detail']}"
    return f"HTTP {response.status_code}"


def _get(client: httpx.Client, url: str) -> httpx.Response:
    try:
        return client.get(url)
    except httpx.HTTPError as exc:
        raise ChatApiError(f"GET {url} failed: {exc}") from exc


def active_catalog(api_url: str, timeout: float = 30.0) -> dict[str, Any]:
    """Model status, active catalog size and its categories, from /health and /v1/categories.

    On OpenSearch, /health's catalog is only {"opensearch": true}: the catalog counts as
    active when /v1/categories lists products (Cart answers 503 when none is active).
    The timeout is generous: Cart builds a tenant's catalog and agent on its first request
    after a start (~5 s measured 14.12), later calls take milliseconds.
    """
    with httpx.Client(timeout=timeout) as client:
        response = _get(client, f"{api_url}/health")
        if response.status_code != 200:
            raise ChatApiError(f"GET {api_url}/health failed: {_error_message(response)}")
        health = response.json()
        model = health.get("model") or {}
        info: dict[str, Any] = {
            "model": model.get("id"),
            "model_ready": model.get("ready"),
            "catalog_active": False,
            "total_products": 0,
            "categories": [],
        }
        response = _get(client, f"{api_url}/v1/categories")
        if response.status_code == 503:
            return info
        if response.status_code != 200:
            raise ChatApiError(f"GET {api_url}/v1/categories failed: {_error_message(response)}")
        cats = response.json()
    info["total_products"] = cats.get("total_products") or 0
    info["catalog_active"] = info["total_products"] > 0
    info["categories"] = [
        {"category": c.get("category"), "products": c.get("product_count")} for c in cats.get("categories", [])
    ]
    return info


@dataclass
class ChatReply:
    """One turn's answer, as the contract's JSON body gives it."""

    status: str
    text: str
    conversation_id: str | None
    request_id: str
    products: list[dict[str, Any]] = field(default_factory=list)
    sources: list[dict[str, Any]] = field(default_factory=list)
    actions: list[dict[str, Any]] = field(default_factory=list)
    error: dict[str, Any] | None = None
    finish_reason: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)


class ChatClient:
    """Sends chat turns to Cart's POST /v1/chat, like core does."""

    def __init__(
        self,
        api_url: str,
        timeout_s: float,
        *,
        tenant_id: str | None = None,
        end_user: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.api_url = api_url.rstrip("/")
        self.timeout_s = timeout_s
        self.headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if tenant_id:
            self.headers["X-Knovia-Tenant-Id"] = tenant_id
        if end_user:
            # Cart binds a conversation to its end user: the same id keeps the same conversation.
            self.headers["X-Knovia-End-User"] = end_user
        self.transport = transport

    def send(
        self, message: str, conversation_id: str | None = None, cart: list[dict[str, Any]] | None = None
    ) -> ChatReply:
        request_id = uuid.uuid4().hex[:12]  # the shape Cart's /v1/feedback accepts
        body: dict[str, Any] = {"message": message}
        if conversation_id:
            body["conversation_id"] = conversation_id
        body["context"] = {"cart": cart or []}
        url = f"{self.api_url}/v1/chat"
        # A local API connects in milliseconds: give up on the connection quickly, then wait
        # up to timeout_s for the answer.
        timeout = httpx.Timeout(self.timeout_s, connect=min(CONNECT_TIMEOUT_S, self.timeout_s))
        try:
            with httpx.Client(timeout=timeout, transport=self.transport) as client:
                response = client.post(url, json=body, headers={**self.headers, "X-Request-Id": request_id})
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise ChatApiError(f"chat API not reachable at {self.api_url}: {exc or type(exc).__name__}") from exc
        except httpx.TimeoutException as exc:
            raise ChatTimeout(f"no answer within {self.timeout_s:.0f} s") from exc
        except httpx.HTTPError as exc:
            raise ChatApiError(f"chat API not reachable at {self.api_url}: {exc}") from exc
        if response.status_code != 200:
            raise ChatApiError(_error_message(response))
        try:
            data = response.json()
        except ValueError as exc:
            raise ChatApiError("the chat API answered with something that is not JSON") from exc
        return ChatReply(
            status=data.get("status") or ("error" if data.get("error") else "ok"),
            text=data.get("answer") or "",
            conversation_id=data.get("conversation_id"),
            request_id=request_id,
            products=data.get("products") or [],
            sources=data.get("sources") or [],
            actions=data.get("actions") or [],
            error=data.get("error"),
            finish_reason=data.get("finish_reason"),
            usage=data.get("usage") or {},
        )
