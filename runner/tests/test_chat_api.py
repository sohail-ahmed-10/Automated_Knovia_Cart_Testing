"""The chat API client against a fake Knovia Cart API (module contract v1)."""

import re

import pytest
from fake_cart_api import FakeCartApi

from runner.chat_api import ChatApiError, ChatClient, ChatTimeout, active_catalog


@pytest.fixture
def api():
    with FakeCartApi() as fake:
        yield fake


def test_a_turn_sends_the_contract_body_and_reads_the_json_answer(api):
    client = ChatClient(api.url, timeout_s=5, end_user="kc-runner-test")
    reply = client.send("hello", cart=[{"product_id": "P1", "quantity": 2}])

    assert reply.status == "ok"
    assert reply.text == "You said: hello"
    assert reply.conversation_id == "conv-1"
    assert reply.usage["input_tokens"] == 1000
    sent = api.requests[0]
    # Contract v1: no thread_id / web_search / cart at the top level (Cart refuses extra fields).
    assert sent["body"] == {"message": "hello", "context": {"cart": [{"product_id": "P1", "quantity": 2}]}}
    headers = {k.lower(): v for k, v in sent["headers"].items()}
    assert headers["x-knovia-end-user"] == "kc-runner-test"
    assert re.fullmatch(r"[0-9a-f]{12}", headers["x-request-id"])
    assert reply.request_id == headers["x-request-id"]
    assert "x-knovia-tenant-id" not in headers  # local run: Cart falls back to its dev tenant


def test_the_conversation_id_is_sent_back_and_a_tenant_header_is_optional(api):
    client = ChatClient(api.url, timeout_s=5, tenant_id="kotn")
    client.send("again", conversation_id="conv-7")

    sent = api.requests[0]
    assert sent["body"]["conversation_id"] == "conv-7"
    assert {k.lower(): v for k, v in sent["headers"].items()}["x-knovia-tenant-id"] == "kotn"


def test_products_and_their_sources_come_back(api):
    reply = ChatClient(api.url, timeout_s=5).send("CARD please")

    assert reply.products[0]["name"] == "The Classic Tote"
    assert reply.sources[0]["snippet"] == "Roomy canvas tote."


def test_an_error_answer_keeps_its_error_object(api):
    reply = ChatClient(api.url, timeout_s=5).send("LIMIT me")

    assert reply.status == "error"
    assert reply.error["retryable"] is True


def test_an_http_error_shows_the_contract_error_message(api):
    with pytest.raises(ChatApiError, match="HTTP 500: Internal error."):
        ChatClient(api.url, timeout_s=5).send("BROKEN")


def test_a_slow_answer_times_out(api):
    with pytest.raises(ChatTimeout):
        ChatClient(api.url, timeout_s=0.5).send("SLOW")


def test_an_unreachable_api_is_a_clear_error():
    with pytest.raises(ChatApiError, match="not reachable"):
        ChatClient("http://127.0.0.1:9", timeout_s=2).send("hi")


def test_the_active_catalog_comes_from_categories_when_health_has_no_catalog_flag(api):
    # Cart on OpenSearch: /health says {"opensearch": true}, without "active".
    info = active_catalog(api.url)

    assert info["catalog_active"] is True
    assert info["total_products"] == 3
    assert info["categories"] == [{"category": "bags", "products": 3}]
    assert info["model"] == "fake-model"


def test_no_active_catalog_is_reported_as_inactive():
    with FakeCartApi(total_products=0) as api:
        info = active_catalog(api.url)

    assert info["catalog_active"] is False
    assert info["total_products"] == 0
