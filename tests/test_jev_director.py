import json
import threading
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from studio_backend import jev_director as jev, llm_providers as llm
from studio_backend.irodori_tags import official_tags, plain_text

def answer(choice):
    return {"type":"choice","choice":choice,"probabilities":{choice:1.0},"confidence":1.0}

def test_catalog_covers_all_official_tags():
    index = jev.tag_index()
    assert len(index) == len(official_tags())
    assert {r.text for r in index} == set(official_tags())
    assert all(r.groups and r.groups <= set(jev.EVENTS) | set(jev.DELIVERY) for r in index)
    assert all(jev.by_group().values())
    for group in jev.by_group():
        rows = jev.shortlist([group], "soft", "静かに", "", group in jev.EVENTS)
        assert 0 < len(rows) <= 32
        assert all(group in row.groups for row in rows)

def test_two_pass_position_and_source_preservation():
    text = "こんにちは、今日もよろしく。"
    calls = []
    def ask(state, questions):
        calls.append((state,questions))
        if "plans" not in state:
            result = {}
            for key, question in questions.items():
                selected = "neutral" if key.endswith("_facet") else "none"
                if key == "p0_delivery":
                    selected = "emotion"
                if key == "p1_event":
                    selected = "pause"
                result[key] = answer(selected)
            return result
        result = {}
        for key, q in questions.items():
            if q["type"] == "noul":
                result[key] = {"type":"noul","noul":0.98}
            else:
                assert 2 <= len(q["criteria"]) <= 33
                result[key] = answer(next(k for k in q["criteria"] if k != "none"))
        return result
    result = jev.annotate(text, "穏やかに話し、読点で一度間を取る", {}, ask)
    assert len(calls) == 2 and result["requests"] == 2
    assert plain_text(result["text"]) == text
    assert result["text"].startswith("[")
    assert "、[" in result["text"]
    assert all(item["tag"] in official_tags() for item in result["decisions"])

def test_none_is_valid_and_avoids_second_api_call():
    def ask(state, questions):
        assert "plans" not in state
        return {key:answer("neutral" if key.endswith("_facet") else "none") for key in questions}
    result = jev.annotate("こんにちは。", "", {}, ask)
    assert result["text"] == "こんにちは。" and result["requests"] == 1

def test_manual_markup_is_not_modified_and_emoji_offset_is_valid():
    text = "[gentle]😊こんにちは、<soft>また明日。</soft>"
    assert all(not (0 <= p.offset <= len("[gentle]")) for p in jev.positions(text))
    def ask(state, questions):
        return {key:answer("neutral" if key.endswith("_facet") else "none") for key in questions}
    assert jev.annotate(text, "", {}, ask)["text"] == text

def test_unknown_answer_and_cancel_are_rejected():
    with pytest.raises(ValueError):
        jev.annotate("こんにちは。", "", {}, lambda s,q: {key:answer("invented") for key in q})
    stop = threading.Event()
    stop.set()
    with pytest.raises(ValueError, match="cancelled"):
        jev.annotate("こんにちは。", "", {}, lambda s,q: {}, stop)

def test_default_jev_migrates_once_and_remembers_llm(tmp_path):
    store = llm.ProviderStore(tmp_path/"workspace"/"llm-providers.json")
    store.path.parent.mkdir()
    store.path.write_text(json.dumps({"providers":{"local":{"name":"Local","base_url":"http://127.0.0.1:8080/v1"}},
        "selected_provider":"local","selected_model":"previous","selected_models":{}}),encoding="utf-8")
    settings=store.settings()
    assert settings["selected_provider"]=="jev" and settings["selected_model"]=="jev-latest"
    assert settings["selected_models"]["local"]=="previous"
    store.select(llm.Selection(provider_id="local",model="previous"))
    assert store.settings()["selected_provider"]=="local"

def test_jev_provider_routing_and_credential_redaction(tmp_path,monkeypatch):
    monkeypatch.delenv("TYPESAFE_API_KEY",raising=False)
    monkeypatch.delenv("JEV_API_KEY",raising=False)
    (tmp_path/".env").write_text("JEV_API_KEY=test-jev-secret\n",encoding="utf-8")
    app=FastAPI()
    app.include_router(llm.create_llm_router(tmp_path/"workspace"))
    client=TestClient(app)
    data=client.get("/api/llm/settings").json()
    assert data["selected_provider"]=="jev" and data["selected_model"]=="jev-latest"
    p=next(p for p in data["providers"] if p["id"]=="jev")
    assert p["kind"]=="jev" and p["api_key_source"]=="dotenv"
    assert "test-jev-secret" not in json.dumps(data)
    assert client.get("/api/llm/providers/jev/models").json()=={"models":["jev-latest"]}
    def request(provider, route, body=None):
        assert route == "/systemone"
        assert provider["_startup_jev_key"] == "test-jev-secret"
        assert body["model"]=="jev-latest"
        return {"answers":{key:answer("neutral" if key.endswith("_facet") else "none") for key in body["questions"]}}
    monkeypatch.setattr(llm,"_request",request)
    result=client.post("/api/llm/annotate",json={"provider_id":"jev","model":"jev-latest","text":"こんにちは。"})
    assert result.status_code==200 and result.json()["engine"]=="jev"
    assert client.put("/api/llm/providers/jev",json={"name":"Jev","base_url":"https://example.test/v1"}).status_code==400


def test_no_match_and_numeric_literals():
    text = "温度は12.5度です。"
    assert all(p.offset != text.index(".")+1 for p in jev.positions(text))
    def ask(state, questions):
        if "plans" not in state:
            return {key:answer("emotion" if key == "p0_delivery" else "neutral" if key.endswith("_facet") else "none") for key in questions}
        return {key:({"type":"noul","noul":0.1} if question["type"] == "noul" else answer(next(k for k in question["criteria"] if k != "none"))) for key,question in questions.items()}
    assert jev.annotate(text, "自然に話す", {}, ask)["text"] == text


def test_long_input_is_batched_and_bounded():
    text = "今日は。"*10
    calls = []
    def ask(state, questions):
        calls.append(state)
        assert len(state["positions"]) <= jev.BATCH_SIZE
        return {key:answer("neutral" if key.endswith("_facet") else "none") for key in questions}
    assert jev.annotate(text, "", {}, ask)["text"] == text
    assert len(calls) == 3
    with pytest.raises(ValueError, match="対象位置"):
        jev.annotate("今日は。"*81, "", {}, ask)
