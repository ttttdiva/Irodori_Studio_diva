import pytest

from studio_backend.irodori_tags import official_tags, guide, validate_annotation, validated_base


def test_official_v5_dictionary():
    rows = official_tags()
    assert len(rows) == 17425
    assert list(rows.values()).count(1) == 916
    assert "gentle" in rows
    assert "gentle" in guide("優しく")
    assert "<whisper>" in guide()


def test_tag_annotation_keeps_spoken_text_and_balances_scopes():
    assert validate_annotation("こんにちは。", "[gentle]<soft>こんにちは。</soft>") == []
    assert validate_annotation("[注記]こんにちは。", "[gentle][注記]こんにちは。") == []
    assert validate_annotation("<note>こんにちは。</note>", "[gentle]<note>こんにちは。</note>") == []
    assert validate_annotation("<soft>こんにちは。", "[gentle]<soft>こんにちは。") == []
    with pytest.raises(ValueError):
        validate_annotation("<soft>こんにちは。", "[gentle]こんにちは。")
    with pytest.raises(ValueError):
        validate_annotation("[注記]こんにちは。", "[gentle]こんにちは。")
    with pytest.raises(ValueError):
        validate_annotation("こんにちは。", "[gentle]こんばんは。")
    with pytest.raises(ValueError):
        validate_annotation("こんにちは。", "<soft>こんにちは。</slow>")
    with pytest.raises(ValueError):
        validate_annotation("こんにちは。", "<soft>こんにちは。")


def test_tag_provider_restricts_external_destinations():
    assert validated_base("http://127.0.0.1:8080/v1") == "http://127.0.0.1:8080/v1"
    for target in ["http://example.com/v1", "http://127.0.0.1:8080/admin", "http://user@127.0.0.1:8080/v1"]:
        with pytest.raises(ValueError):
            validated_base(target)
