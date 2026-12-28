from __future__ import annotations

from fastapi.testclient import TestClient

from tools.simulate_super_butler import build_payload
from xianyu_helper.pipeline import Pipeline
from xianyu_helper.server import create_app
from xianyu_helper.state import StateStore

GOOD_REPLY = "这个价格已经是最实在的啦，包含 2 次修改，您可以先看看细节～"


def _client(cfg, llm) -> TestClient:
    pipe = Pipeline(cfg, llm=llm, state=StateStore(cfg.logging.db_path))
    return TestClient(create_app(cfg, pipeline=pipe))


def test_health_and_chat_completions(cfg, make_fake_llm):
    llm = make_fake_llm({"type": "direct_bargain", "strategy": "s", "text": GOOD_REPLY,
                         "basis": "含 2 次修改", "missing": []})
    client = _client(cfg, llm)
    health = client.get("/health").json()
    assert health["status"] == "ok" and health["llm_configured"] is True

    resp = client.post("/v1/chat/completions", json=build_payload("能便宜点吗"))
    assert resp.status_code == 200
    data = resp.json()
    assert data["object"] == "chat.completion"
    assert data["choices"][0]["message"]["role"] == "assistant"
    assert data["choices"][0]["message"]["content"] == GOOD_REPLY
    assert data["choices"][0]["finish_reason"] == "stop"


def test_auth_token(cfg, make_fake_llm):
    cfg.server.auth_token = "secret"
    client = _client(cfg, make_fake_llm(available=False))
    assert client.post("/v1/chat/completions", json=build_payload("能便宜点吗")).status_code == 401
    headers = {"Authorization": "Bearer secret"}
    assert client.post("/v1/chat/completions", json=build_payload("能便宜点吗"), headers=headers).status_code == 200
    assert client.get("/v1/models", headers=headers).json()["data"][0]["id"] == "xianyu-guard"
    assert client.get("/v1/models").status_code == 401


def test_llm_unavailable_returns_fallback(cfg, make_fake_llm):
    client = _client(cfg, make_fake_llm(available=False))
    resp = client.post("/v1/chat/completions", json=build_payload("能便宜点吗"))
    assert resp.status_code == 200
    assert resp.json()["choices"][0]["message"]["content"] == cfg.fallback.negotiation


def test_decisions_endpoint(cfg, make_fake_llm):
    client = _client(cfg, make_fake_llm(available=False))
    client.post("/v1/chat/completions", json=build_payload("能便宜点吗"))
    items = client.get("/decisions?limit=5").json()["items"]
    assert len(items) == 1
    assert items[0]["capability"] == "negotiation"


def test_content_parts_and_extra_fields(cfg, make_fake_llm):
    client = _client(cfg, make_fake_llm(available=False))
    payload = build_payload("能便宜点吗")
    payload["messages"][-1]["content"] = [{"type": "text", "text": "能便宜点吗"}]
    payload["stream"] = False
    resp = client.post("/v1/chat/completions", json=payload)
    assert resp.status_code == 200
    assert resp.json()["choices"][0]["message"]["content"] == cfg.fallback.negotiation


def test_stream_true_rejected(cfg, make_fake_llm):
    client = _client(cfg, make_fake_llm(available=False))
    payload = build_payload("能便宜点吗")
    payload["stream"] = True
    resp = client.post("/v1/chat/completions", json=payload)
    assert resp.status_code == 400
    assert "stream" in resp.json()["detail"]
