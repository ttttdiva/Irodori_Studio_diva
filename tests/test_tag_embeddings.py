import threading
from pathlib import Path
import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from studio_backend import jev_director as j, tag_embeddings as e, llm_providers as llm

class FakeEncoder:
    count = 0
    opened = 0
    closed = 0
    fail_at = None

    def __init__(self, model, cancelled=None, executable=""):
        self.cancelled = cancelled

    def __enter__(self):
        type(self).opened += 1
        return self

    def __exit__(self, *exc):
        type(self).closed += 1

    def encode(self, texts):
        cls = type(self)
        if cls.fail_at is not None and cls.count >= cls.fail_at:
            raise ValueError("test interruption")
        cls.count += len(texts)
        raw = np.zeros((len(texts), e.NATIVE_DIM), dtype=np.float32)
        for i, text in enumerate(texts):
            raw[i, 0 if "gentle" in text else 1] = 1
        return e._normalize(raw, len(texts))

@pytest.fixture
def small_index(monkeypatch, tmp_path):
    rows = tuple(r for r in e._rows() if r.text in {"gentle", "calm", "pause", "soft inhalation", "cheerful"})
    assert len(rows) == 5
    monkeypatch.setattr(e, "_rows", lambda: rows)
    monkeypatch.setattr(e, "_model_path", lambda download=False: Path("test-model"))
    monkeypatch.setattr(e, "BATCH", 2)
    monkeypatch.setattr(e, "_fingerprint", lambda: "test-fingerprint")
    FakeEncoder.count = FakeEncoder.opened = FakeEncoder.closed = 0
    FakeEncoder.fail_at = None
    return e.TagEmbeddings(tmp_path, embedder=FakeEncoder)

def test_prepare_resume_and_filter(small_index):
    index = small_index
    assert not index.status()["ready"]
    FakeEncoder.fail_at = 2
    with pytest.raises(ValueError, match="test interruption"):
        index.prepare()
    assert index.status()["done"] == 2 and index.partial.exists()
    assert FakeEncoder.opened == FakeEncoder.closed
    FakeEncoder.fail_at = None
    assert index.prepare()["ready"]
    assert FakeEncoder.count == 5
    assert not index.partial.exists() and not index.checkpoint.exists()
    before = FakeEncoder.opened
    with index.retrieval() as retrieve:
        assert FakeEncoder.opened == before
        assert retrieve("gentle", False, set(), 1)[0].text == "gentle"
        assert all(row.groups & j.EVENTS.keys() for row in retrieve("gentle", True, set(), 8))
        assert all(row.text != "gentle" for row in retrieve("gentle", False, {"gentle"}, 8))
    assert FakeEncoder.opened == FakeEncoder.closed
    assert index.prepare()["ready"] and FakeEncoder.count == 6

def test_invalid_index_and_normalization(small_index):
    index = small_index
    index.prepare()
    index.path.write_bytes(b"PK invalid zip")
    assert not index.status()["ready"]
    with pytest.raises(ValueError, match="未準備"):
        with index.retrieval():
            pass
    with pytest.raises(ValueError):
        e._normalize([[0.0] * e.NATIVE_DIM], 1)
    with pytest.raises(ValueError):
        e._normalize([[float("nan")] * e.NATIVE_DIM], 1)

def test_semantic_merge_bounded_and_fallback():
    from studio_backend.irodori_tags import plain_text
    text = "今日はいい天気です。"
    baseline = j.shortlist(["emotion"], "neutral", "", text[:100], False)
    extra = next(row for row in j.tag_index() if row.text not in {r.text for r in baseline} and not row.groups & j.EVENTS.keys())
    def answer(value):
        return {"type":"choice","choice":value,"probabilities":{value:1.0}}
    def ask(state, questions):
        if "plans" not in state:
            return {key:answer("emotion" if key == "p0_delivery" else "neutral" if key.endswith("_facet") else "none") for key in questions}
        result = {}
        for key,q in questions.items():
            if q["type"] == "noul":
                result[key]={"type":"noul","noul":0.99}
            else:
                assert len(q["criteria"]) <= 33
                selected = next((k for k,v in q["criteria"].items() if v == extra.text), "none")
                result[key] = answer(selected)
        return result
    def retrieve(text,event,excluded,limit):
        assert not event and limit == 8 and len(excluded) <= 24
        return [extra]
    result=j.annotate(text,"",{},ask,retrieve=retrieve)
    assert result["embedding_used"] and result["decisions"][0]["tag"] == extra.text
    assert plain_text(result["text"]) == text
    def fail(*args):
        raise ValueError("local unavailable")
    result=j.annotate(text,"",{},ask,retrieve=fail)
    assert not result["embedding_used"] and result["embedding_warning"] == "local unavailable"
    assert plain_text(result["text"]) == text

def test_embedding_setting_defaults_off_and_persists(tmp_path):
    app = FastAPI()
    app.include_router(llm.create_llm_router(tmp_path/"workspace"))
    client = TestClient(app)
    assert client.get("/api/llm/settings").json()["embedding_enabled"] is False
    assert client.get("/api/llm/embedding").json()["ready"] is False
    assert client.put("/api/llm/embedding",json={"enabled":True}).json()["embedding_enabled"] is True
    assert client.get("/api/llm/settings").json()["embedding_enabled"] is True
    assert client.put("/api/llm/embedding",json={"enabled":False,"runtime_path":"invalid"}).status_code == 400
    assert client.put("/api/llm/embedding",json={"enabled":False},headers={"Origin":"https://attacker.test"}).status_code == 403
