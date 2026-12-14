"""A fake Knovia Cart API (module contract v1) on a local port, for the chat stage tests.

POST /v1/chat answers with the contract's JSON body. The message decides what happens:

- "SLOW ..."     waits 2 s before answering (longer than the tests' timeouts)
- "FAIL ..."     status error with an error object (not a rate limit)
- "LIMIT ..."    the AI provider's rate limit, in English
- "JALIMIT ..."  the same refusal in Japanese (the store's language)
- "BROKEN ..."   HTTP 500 with the contract's error body
- "CARD ..."     an answer with one product and its source
- "日本語 ..."    an answer in Japanese
- anything else  a short English answer

GET /health and /v1/categories answer like Cart on OpenSearch (no catalog.active).
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

USAGE = {"llm_in": 1000, "llm_out": 50, "embed_tokens": 0, "rerank_calls": 0, "tool_calls": 1,
         "model": "fake-model", "input_tokens": 1000, "output_tokens": 50}


def _answer(message: str) -> tuple[int, dict[str, Any]]:
    body: dict[str, Any] = {
        "status": "ok", "answer": f"You said: {message}", "sources": [], "products": [],
        "actions": [], "finish_reason": "stop", "usage": USAGE,
    }
    if message.startswith("SLOW"):
        time.sleep(2)
    elif message.startswith("FAIL"):
        body.update(status="error", answer="Something went wrong. Please try again.", finish_reason="error",
                    error={"code": "llm_unavailable", "message": "Something went wrong.", "retryable": False})
    elif message.startswith("LIMIT"):
        text = "The AI provider is rate limiting requests. Please wait and try again."
        body.update(status="error", answer=text, finish_reason="error",
                    error={"code": "llm_unavailable", "message": text, "retryable": True})
    elif message.startswith("JALIMIT"):
        text = "AIプロバイダーのリクエスト数が制限されています。しばらくしてからもう一度お試しください。"
        body.update(status="error", answer=text, finish_reason="error",
                    error={"code": "llm_unavailable", "message": text, "retryable": True})
    elif message.startswith("BROKEN"):
        return 500, {"error": {"code": "internal", "message": "Internal error.", "request_id": "r"}}
    elif message.startswith("CARD"):
        body.update(
            answer="This tote is roomy and light.",
            products=[{"id": "P1", "name": "The Classic Tote", "price": 1285, "currency": "JPY",
                       "price_as_of": None, "stock": 10, "url": None}],
            sources=[{"id": "prod:P1:default", "title": "The Classic Tote", "url": None,
                      "snippet": "Roomy canvas tote."}],
        )
    elif message.startswith("日本語"):
        body["answer"] = "こちらのトートバッグは軽くて大きめです。"
    return 200, body


class FakeCartApi:
    """Records every chat request (body and headers); `offline=True` answers /health with 503."""

    def __init__(self, total_products: int = 3, offline: bool = False) -> None:
        self.total_products = total_products
        self.offline = offline
        self.requests: list[dict[str, Any]] = []
        self.conversations = 0
        api = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:  # keep test output quiet
                pass

            def _send(self, status: int, body: dict[str, Any]) -> None:
                data = json.dumps(body, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                try:
                    self.wfile.write(data)
                except OSError:  # the client gave up (timeout test)
                    pass

            def do_GET(self) -> None:
                if self.path == "/health":
                    self._send(503 if api.offline else 200, {
                        "status": "ok", "contract": 1,
                        "model": {"id": "fake-model", "ready": True, "error": None},
                        "catalog": {"opensearch": True},
                    })
                elif self.path == "/v1/categories":
                    if api.total_products == 0:
                        self._send(503, {"error": {"code": "unavailable",
                                                   "message": "No product catalog is active for this store yet."}})
                    else:
                        self._send(200, {"total_products": api.total_products,
                                         "categories": [{"category": "bags", "product_count": api.total_products}]})
                else:
                    self._send(404, {"error": {"code": "not_found", "message": "Not found."}})

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                api.requests.append({"body": body, "headers": dict(self.headers.items())})
                if self.path != "/v1/chat":
                    self._send(404, {"error": {"code": "not_found", "message": "Not found."}})
                    return
                status, answer = _answer(body.get("message", ""))
                if status == 200:
                    conversation_id = body.get("conversation_id")
                    if not conversation_id:
                        api.conversations += 1
                        conversation_id = f"conv-{api.conversations}"
                    answer = {"conversation_id": conversation_id, **answer}
                self._send(status, answer)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> FakeCartApi:
        self.thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.server.shutdown()
        self.server.server_close()
