import json

import httpx
import pytest
from groq import APIStatusError
from fastapi.testclient import TestClient
from groq.resources.chat.completions import AsyncCompletions
from groq.types.chat import ChatCompletion

from app.main import app


@pytest.fixture(autouse=True)
def configure(monkeypatch):
    monkeypatch.setenv("PLANNER_MODE", "demo")
    monkeypatch.delenv("SERVICE_API_KEY", raising=False)


def run(client, order_id, **kwargs):
    return client.post("/v1/investigations", json={"order_id": order_id}, **kwargs)


@pytest.mark.parametrize("number,finding,sources", [
    (1001, "carrier_delay", ["order", "carrier"]),
    (1002, "warehouse_delay", ["order", "warehouse"]),
    (1003, "delivery_recorded", ["order", "carrier"]),
    (1004, "needs_review", ["order", "warehouse", "carrier"]),
])
def test_examples(number, finding, sources):
    with TestClient(app) as client:
        response = run(client, f"HYD-{number}")
        assert response.status_code == 200
        report = response.json()
        assert report["finding"] == finding
        assert [item["source"] for item in report["evidence"]] == sources


def test_validation_and_auth(monkeypatch):
    monkeypatch.setenv("SERVICE_API_KEY", "local-test")
    with TestClient(app) as client:
        assert client.get("/healthz").json()["planner"] == "demo"
        assert run(client, "HYD-1001").status_code == 401
        headers = {"X-Service-Key": "local-test"}
        assert run(client, "HYD-9999", headers=headers).status_code == 404
        assert run(client, "bad", headers=headers).status_code == 422


@pytest.mark.parametrize("choice,expected", [("warehouse", 200), ("finish", 503)])
def test_groq_routing(monkeypatch, choice, expected):
    for name in ("ALL_PROXY", "all_proxy", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PLANNER_MODE", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-only")
    monkeypatch.setenv("SERVICE_API_KEY", "local-test")

    async def completion(self, **kwargs):
        assert kwargs["response_format"] == {"type": "json_object"}
        return ChatCompletion.model_validate({
            "id": "mock", "created": 0, "model": "mock", "object": "chat.completion",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {
                "role": "assistant", "content": json.dumps({"action": choice})}}],
        })

    monkeypatch.setattr(AsyncCompletions, "create", completion)
    with TestClient(app) as client:
        response = run(client, "HYD-1001", headers={"X-Service-Key": "local-test"})
        assert response.status_code == expected
        if expected == 200:
            report = response.json()
            assert report["mode"] == "groq"
            assert report["finding"] == "carrier_delay"
            assert [e["source"] for e in report["evidence"]] == ["order", "warehouse", "carrier"]

@pytest.mark.parametrize("status,code,expected", [
    (401, "invalid_api_key", "GROQ_API_KEY"),
    (403, "permission_denied", "permissions"),
    (400, "model_decommissioned", "GROQ_MODEL"),
    (404, "model_not_found", "GROQ_MODEL"),
    (429, "rate_limit_exceeded", "limits"),
    (503, None, "Provider unavailable"),
])
def test_provider_diagnostics(status, code, expected):
    from app.agent import groq_error

    exc = APIStatusError("sensitive upstream message",
                         response=httpx.Response(status, request=httpx.Request("POST", "https://example.org")),
                         body={"error": {"code": code}})
    detail = groq_error(exc)
    assert f"Groq HTTP {status}" in detail
    assert expected in detail
    assert "sensitive" not in detail
