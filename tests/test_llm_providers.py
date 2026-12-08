import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from studio_backend import llm_providers as llm


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "_local_catalog", lambda provider: {"actual": provider["base_url"]})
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

def test_cli_providers_are_builtin_and_dispatch_one_shot(client, monkeypatch):
    from studio_backend import director_cli
    monkeypatch.setattr(director_cli, "executable", lambda kind: [kind + ".exe"])
    providers = {item["id"]: item for item in client.get("/api/llm/settings").json()["providers"]}
    for kind in ("codex", "claude", "grok"):
        assert providers[kind]["kind"] == kind and providers[kind]["base_url"] == ""
        assert "default" in client.get(f"/api/llm/providers/{kind}/models").json()["models"]
    calls = []
    def complete(kind, model, messages, scratch, cancelled):
        calls.append((kind, model, messages))
        return "[gentle]"
    monkeypatch.setattr(director_cli, "complete", complete)
    for kind in ("codex", "claude", "grok"):
        result = client.post("/api/llm/annotate", json={"provider_id": kind, "model": "default", "text": "こんにちは。"})
        assert result.status_code == 200
        assert result.json()["text"] == "[gentle]こんにちは。"
    assert [x[0] for x in calls] == ["codex", "claude", "grok"]


def test_openai_prefers_actual_models_and_reasoning_token_parameter(client, monkeypatch):
    seen = []
    def request(provider, route, body=None):
        if route == "/models":
            return {"data": [{"id": "gpt-5.6-luna"}, {"id": "gpt-6.1-sol"}, {"id": "text-embedding-3-small"}]}
        seen.append(body)
        return {"choices": [{"message": {"content": "[gentle]"}}]}
    monkeypatch.setattr(llm, "_request", request)
    assert client.get("/api/llm/providers/openai/models").json()["models"] == ["gpt-6.1-sol", "gpt-5.6-luna"]
    response = client.post("/api/llm/annotate", json={"provider_id": "openai", "model": "gpt-6.1-sol", "text": "hello"})
    assert response.status_code == 200
    assert "max_completion_tokens" in seen[0] and "max_tokens" not in seen[0] and "temperature" not in seen[0]


def test_provider_selection_remembers_each_model(client):
    for provider, model in (("codex", "gpt-6.2-sol"), ("claude", "opus")):
        assert client.put("/api/llm/selection", json={"provider_id": provider, "model": model}).status_code == 200
    assert client.get("/api/llm/settings").json()["selected_models"] == {"codex": "gpt-6.2-sol", "claude": "opus"}


def test_cli_parser_and_rejects_option_injection(monkeypatch, tmp_path):
    from studio_backend import director_cli as cli
    monkeypatch.setattr(cli, "executable", lambda kind: [kind + ".exe"])
    for kind in ("codex", "claude", "grok"):
        with pytest.raises(ValueError):
            cli.command(kind, "--dangerous", tmp_path)
    assert cli.output_text("codex", '\n'.join((json.dumps({"type":"item.completed","item":{"type":"agent_message","text":"[gentle]"}}),json.dumps({"type":"turn.completed"})))) == "[gentle]"
    assert cli.output_text("claude", json.dumps({"result":"[gentle]","is_error":False})) == "[gentle]"
    assert cli.output_text("grok", "[gentle]") == "[gentle]"

def test_studio_dotenv_loaded_at_router_startup_without_export(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    (tmp_path / ".env").write_text(
        '# local settings\nexport OPENAI_API_KEY = "test-only-value" # comment\n',
        encoding="utf-8-sig",
    )
    workspace = tmp_path / "workspace"
    app = FastAPI()
    app.include_router(llm.create_llm_router(workspace))
    client = TestClient(app)
    settings = client.get("/api/llm/settings").json()
    provider = next(p for p in settings["providers"] if p["id"] == "openai")
    assert provider["has_api_key"] and not provider["has_saved_api_key"]
    assert provider["api_key_source"] == "dotenv"
    assert "test-only-value" not in json.dumps(settings)
    assert llm.os.getenv("OPENAI_API_KEY") is None
    seen = []
    def request(provider, route, body=None):
        seen.append(provider)
        return {"data": [{"id": "gpt-6.1-sol"}, {"id": "gpt-5.6-luna"}]}
    monkeypatch.setattr(llm, "_request", request)
    assert client.get("/api/llm/providers/openai/models").json()["models"] == ["gpt-6.1-sol", "gpt-5.6-luna"]
    assert seen[-1]["_startup_openai_key"] == "test-only-value"
    assert client.put("/api/llm/selection", json={"provider_id":"openai","model":"gpt-6.1-sol"}).status_code == 200
    assert "test-only-value" not in (workspace / "llm-providers.json").read_text(encoding="utf-8")
    client.get("/api/llm/providers/openrouter/models")
    assert "_startup_openai_key" not in seen[-1]
    assert client.put("/api/llm/providers/openai", json={"name":"OpenAI","base_url":"https://example.test/v1"}).status_code == 200
    client.get("/api/llm/providers/openai/models")
    assert "_startup_openai_key" not in seen[-1]


def test_studio_dotenv_precedence_and_invalid_input(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    path = tmp_path / ".env"
    path.write_text("OPENAI_API_KEY='test-file-value'\n", encoding="utf-8")
    assert llm._startup_openai_credential(tmp_path) == ("test-file-value", "dotenv")
    monkeypatch.setenv("OPENAI_API_KEY", "test-environment-value")
    assert llm._startup_openai_credential(tmp_path) == ("test-environment-value", "environment")
    monkeypatch.delenv("OPENAI_API_KEY")
    path.write_text('OPENAI_API_KEY="invalid value"\n', encoding="utf-8")
    assert llm._startup_openai_credential(tmp_path) == ("", "")
