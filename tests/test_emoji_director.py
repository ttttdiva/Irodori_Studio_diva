import json
import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from studio_backend import emoji_director as em, llm_providers as llm
from studio_backend.model_catalog import supports_official_performance_emoji


def answer(key):
    return {"type": "choice", "choice": key}


def fake_ask(choices):
    return lambda state, questions: {key: answer(choices.get(key, "none")) for key in questions}


def test_official_dictionary():
    rows = em.emoji_index()
    official = "👂 😮‍💨 ⏸️ 🤭 🥵 📢 😏 🥺 🌬️ 😮 👅 💋 🫶 😭 😱 😪 😴 ⏩ 📞 🐢 🥤 🤧 😒 😰 😆 💥 😠 😲 🥱 😖 😟 🫣 🙄 😊 😎 👌 🙏 🥴 🎵 🤐 😌 🤔 💪 👃 📖".split()
    assert [row["emoji"] for row in rows.values()] == official
    assert all(row["meaning_ja"] and row["meaning_en"] for row in rows.values())
    assert set(em._menu("event")) | set(em._menu("delivery")) == set(rows) | {"none"}
    assert "e01" in em._menu("event") and "e08" in em._menu("event")
    assert "e00" in em._menu("delivery") and "e01" not in em._menu("delivery")


def test_one_pass_all_positions_and_preserved_source():
    text = "走った、もう着いた。"
    result = em.annotate(text, "息切れしてから安堵。最後にため息。", {}, fake_ask({
        "p0_event": "e08", "p1_delivery": "e40", "p2_event": "e01",
    }))
    assert result["text"] == "🌬️走った、😌もう着いた。😮‍💨"
    assert result["requests"] == 1
    assert result["embedding_used"] is False
    assert result["insertions"] == [
        {"position": 0, "text": "🌬️"}, {"position": 4, "text": "😌"},
        {"position": len(text), "text": "😮‍💨"},
    ]


def test_manual_emoji_zwj_combining_and_reading_spans():
    text = "😮‍💨😮‍💨こんにちは。👩‍👩‍👧‍👦！️今日は、明日。🇯🇵"
    positions = em.emoji_positions(text, [(text.index("今日"), text.index("明日")+2)])
    assert 0 not in [p.offset for p in positions]
    assert text.index("！") + 1 not in [p.offset for p in positions]
    assert text.index("、") + 1 not in [p.offset for p in positions]
    result = em.annotate(text, "", {}, fake_ask({}))
    assert result["text"] == text
    # Authored emoji adjacent to a candidate stays untouched.
    assert not em.emoji_positions("😮‍💨台詞。😮‍💨")
    assert not any(p.offset == 2 for p in em.emoji_positions("a!́b"))


def test_repeat_is_explicit_and_dual_use_deduplicated():
    source = "大丈夫。"
    choices = {"p0_event": "e13", "p0_delivery": "e13"}
    assert em.annotate(source, "", {}, fake_ask(choices))["text"] == "😭大丈夫。"
    assert em.annotate(source, "嗚咽を二回繰り返す", {}, fake_ask({**choices, "p0_repeat": "event"}))["text"] == "😭😭大丈夫。"
    assert em.annotate(source, "", {}, fake_ask({}))["text"] == source


def test_invalid_choice_cancel_and_batched():
    with pytest.raises(ValueError, match="outside"):
        em.annotate("こんにちは。", "", {}, fake_ask({"p0_event": "e99"}))
    stop = threading.Event()
    stop.set()
    with pytest.raises(ValueError, match="cancelled"):
        em.annotate("こんにちは。", "", {}, fake_ask({}), stop)
    assert em.annotate("こんにちは。"*10, "", {}, fake_ask({}))["requests"] == 3


@pytest.mark.parametrize("checkpoint", [
    "Aratako/Irodori-TTS-v4.1-Small",
    "Aratako/Irodori-TTS-v4-Small",
    "Aratako/Irodori-TTS-v4-Large-Quantized/int8-weight-only",
    "D:/models/Irodori-TTS-v4.1-Small/model.safetensors",
    "D:/hub/models--Aratako--Irodori-TTS-v4-Large/snapshots/hash/model.safetensors",
])
def test_official_checkpoint_support(checkpoint):
    assert supports_official_performance_emoji(checkpoint)


@pytest.mark.parametrize("checkpoint", [
    "Aratako/Irodori-TTS-600M-v3-VoiceDesign", "Aratako/Irodori-TTS-v5-Small",
    "phasefield-audio/Irodori-TTS-v4.1-Anime", "D:/custom/model.safetensors",
])
def test_other_checkpoint_not_inferred(checkpoint):
    assert not supports_official_performance_emoji(checkpoint)


def test_api_jev_and_embedding_bypass(tmp_path, monkeypatch):
    monkeypatch.setattr(llm.tag_embeddings.TagEmbeddings, "retrieval", lambda *_: pytest.fail("v4 must not start embedding"))
    def request(provider, route, body=None):
        assert route == "/systemone"
        return {"answers": fake_ask({"p0_delivery": "e12"})(body["state"], body["questions"])}
    monkeypatch.setattr(llm, "_request", request)
    app = FastAPI()
    app.include_router(llm.create_llm_router(tmp_path / "workspace"))
    client = TestClient(app)
    assert client.put("/api/llm/embedding", json={"enabled": True}).status_code == 200
    payload = {"provider_id": "jev", "model": "jev-latest", "annotation_format": "v4_emoji", "text": "こんにちは。"}
    result = client.post("/api/llm/annotate", json=payload)
    assert result.status_code == 200, result.text
    assert result.json()["text"] == "🫶こんにちは。"
    assert result.json()["embedding_used"] is False
    assert client.post("/api/llm/annotate", json={**payload, "protected_spans": [[0, 99]]}).status_code == 400
    assert client.post("/api/llm/annotate", json={**payload, "annotation_format": "bad"}).status_code == 422


def test_llm_provider_returns_choices_not_rewritten_text(monkeypatch):
    def request(provider, route, body=None):
        assert route == "/chat/completions"
        questions = json.loads(body["messages"][1]["content"])["questions"]
        return {"choices": [{"message": {"content": json.dumps({key: "e12" if key == "p0_delivery" else "none" for key in questions})}}]}
    monkeypatch.setattr(llm, "_request", request)
    result = llm._annotate({"id": "openai"}, llm.DirectorRequest(
        provider_id="openai", model="test", annotation_format="v4_emoji", text="こんにちは。"))
    assert result["text"] == "🫶こんにちは。" and result["engine"] == "llm"

def test_continuous_delivery_dedup_but_explicit_repeat_preserved():
    source = "やった、完成した。"
    choices = {"p0_delivery": "e24", "p1_delivery": "e24"}
    assert em.annotate(source, "喜びながら", {}, fake_ask(choices))["text"] == "😆やった、完成した。"
    result = em.annotate(source, "読点で喜びを強調", {}, fake_ask({**choices, "p1_repeat": "delivery"}))
    assert result["text"] == "😆やった、😆😆完成した。"
    assert not em.emoji_positions("🌬台詞。🌬")


def test_edge_continuations_never_join_inserted_emoji():
    assert all(p.offset != 0 for p in em.emoji_positions("́こんにちは。"))
    text = "こんにちは。\u200d"
    assert all(p.offset != len(text) for p in em.emoji_positions(text))
