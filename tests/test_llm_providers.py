import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from studio_backend import llm_providers as llm


@pytest.fixture
def client(tmp_path):
    app = FastAPI()
    app.include_router(llm.create_llm_router(tmp_path))
    return TestClient(app)


def test_settings_and_live_discovery_redact_credentials(client, monkeypatch, tmp_path):
    monkeypatch.setattr(llm, "_crypt", lambda value, decrypt=False: value[::-1])
    assert client.put("/api/llm/providers/custom", json={"name": "Custom", "base_url": "https://example.test/v1", "api_key": "test-secret"}).status_code == 200
    assert "test-secret" not in json.dumps(client.get("/api/llm/settings").json())
    assert "test-secret" not in (tmp_path / "llm-providers.json").read_text(encoding="utf-8")
    assert client.put("/api/llm/providers/custom", json={"name": "Custom", "base_url": "https://other.test/v1"}).status_code == 400
    monkeypatch.setattr(llm, "_request", lambda provider, route, body=None: {"data": [{"id": "one"}, {"id": "one"}, {"id": "two"}]})
    assert client.get("/api/llm/providers/custom/models").json() == {"models": ["one", "two"]}
    assert client.put("/api/llm/selection", json={"provider_id": "custom", "model": "two"}).status_code == 200
    assert client.get("/api/llm/settings").json()["selected_model"] == "two"
    assert client.delete("/api/llm/providers/custom").json()["selected_provider"] == "local"


def test_annotation_passes_context_and_rejects_changed_text(client, monkeypatch):
    seen = []
    def complete(provider, route, body=None):
        seen.append(body)
        return {"choices": [{"message": {"content": json.dumps({"text": "[gentle]こんにちは。"}, ensure_ascii=False)}}]}
    monkeypatch.setattr(llm, "_request", complete)
    payload = {"provider_id": "local", "model": "actual", "text": "こんにちは。", "context": {"before": "前の台詞", "character": "話者"}}
    result = client.post("/api/llm/annotate", json=payload)
    assert result.status_code == 200 and result.json()["text"] == "[gentle]こんにちは。"
    context = json.loads(seen[0]["messages"][1]["content"].split("\n", 1)[0])["context"]
    assert context["before"] == "前の台詞" and context["character"] == "話者"
    payload["text"] = "別の台詞。"
    assert client.post("/api/llm/annotate", json=payload).status_code == 400


def test_provider_rejects_insecure_or_credential_urls(client):
    for url in ("http://example.test/v1", "https://key@example.test/v1", "http://localhost/admin", "http://localhost:99999/v1", "http://localhost:bad/v1"):
        assert client.put("/api/llm/providers/custom", json={"name": "x", "base_url": url}).status_code == 400


def test_credentials_validation_does_not_echo_input_and_blocks_cross_origin(client):
    key = "secret-sentinel-" + "x" * 5000
    body = {"name": "x", "base_url": "http://127.0.0.1:8080/v1", "api_key": key}
    response = client.put("/api/llm/providers/custom", json=body)
    assert response.status_code == 422 and key not in response.text
    assert client.put("/api/llm/providers/custom", json=body, headers={"Origin": "https://attacker.test"}).status_code == 403
    assert client.get("/api/llm/providers/local/models", headers={"Origin": "https://attacker.test"}).status_code == 403
    assert client.post("/api/llm/annotate", json={"provider_id": "local", "model": "x", "text": "text"}, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403


def test_single_shortlist_tag_is_strict_and_preserves_input(client, monkeypatch):
    output = ["[gentle]"]
    monkeypatch.setattr(llm, "_request", lambda *args: {"choices": [{"message": {"content": output[0]}}]})
    payload = {"provider_id": "local", "model": "actual", "text": "[読み]こんにちは。"}
    assert client.post("/api/llm/annotate", json=payload).json()["text"] == "[gentle][読み]こんにちは。"
    for invalid in ("[穏やか]", "[made up]", "[gentle] extra", "[gentle][gentle]"):
        output[0] = invalid
        assert client.post("/api/llm/annotate", json=payload).status_code == 400
    output[0] = "[gentle]"
    payload["text"] = "[gentle]こんにちは。"
    assert client.post("/api/llm/annotate", json=payload).status_code == 400
    payload["text"] = "a" * 4000
    assert client.post("/api/llm/annotate", json=payload).status_code == 400
