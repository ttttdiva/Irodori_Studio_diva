from __future__ import annotations

from studio_backend.reading_annotations import (
    apply_readings,
    detect_annotations,
    katakana_to_hiragana,
)


def _one(text: str, **kwargs):
    hits = detect_annotations(text, **kwargs)
    assert hits
    return hits[0]


def test_codepoint_offsets_include_emoji_before_fullwidth_date():
    text = "😀２０２６年８月２２日"
    hit = _one(text)
    assert hit["kind"] == "numeric"
    assert (hit["start"], hit["end"]) == (1, len(text))
    assert hit["surface"] == text[1:]
    assert any("ねん" in c["reading"] for c in hit["candidates"])


def test_time_fullwidth_colon_is_detected():
    hit = _one("１２:３０")
    assert hit["surface"] == "１２:３０"
    assert any(c["reading"] == "じゅうにじさんじゅうぷん" for c in hit["candidates"])


def test_slash_fraction_keeps_ambiguous_candidates():
    hit = _one("1/2")
    labels = {candidate.get("label") for candidate in hit["candidates"]}
    assert "分数" in labels
    assert "分数読み" in labels
    assert any(candidate["reading"] == "にぶんのいち" for candidate in hit["candidates"])


def test_counter_uses_irregular_three_people_reading():
    hit = _one("３人")
    assert hit["surface"] == "３人"
    assert hit["candidates"][0]["reading"] == "さんにん"


def test_seed_and_custom_heteronyms_are_hiragana():
    seed = _one("今日")
    assert {candidate["reading"] for candidate in seed["candidates"]} >= {"きょう", "こんにち"}
    custom = _one(
        "重複",
        extra_homographs=[{"surface": "重複", "readings": ["チョウフク", "ジュウフク"]}],
    )
    assert [candidate["reading"] for candidate in custom["candidates"]] == ["ちょうふく", "じゅうふく"]
    assert katakana_to_hiragana("テストー") == "てすとー"


def test_no_automatic_english_detector_but_explicit_dictionary_is_supported():
    assert detect_annotations("hello world") == []
    hit = _one(
        "hello",
        reading_dict=[{"kind": "english", "surface": "hello", "reading": "ハロー"}],
    )
    assert hit["kind"] == "english"
    assert hit["candidates"][0]["reading"] == "ハロー"


def test_apply_readings_rejects_stale_and_overlapping_spans_and_replaces_backwards():
    text = "😀今日、３人"
    readings = [
        {"kind": "heteronym", "start": 1, "end": 3, "surface": "今日", "reading": "キョウ"},
        # This span is stale after an edit and must be ignored.
        {"kind": "numeric", "start": 4, "end": 6, "surface": "３人", "reading": "さんにん"},
        # Exact numeric span is valid; the nested span must not overlap it.
        {"kind": "numeric", "start": 4, "end": 6, "surface": "３人", "reading": "サンニン"},
        {"kind": "numeric", "start": 4, "end": 5, "surface": "３", "reading": "さん"},
    ]
    assert apply_readings(text, readings) == "😀きょう、さん人"


def test_apply_readings_preserves_original_when_all_entries_stale():
    text = "今日"
    assert apply_readings(text, [{"start": 0, "end": 2, "surface": "明日", "reading": "あした"}]) == text
