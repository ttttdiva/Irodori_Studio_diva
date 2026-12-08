import json
from pathlib import Path
from scripts.normalize_tag_translations import normalize, phrase

def test_speech_glossary_corrections():
    assert phrase("abrupt choked gasp") == "突然、喉につかえるように息をのむ音"
    assert phrase("soft inhalation") == "静かに息を吸う音"
    assert phrase("measured narration") == "落ち着いた一定の調子のナレーション"
    assert "呼吸困難" not in normalize("quick gasp with something", "呼吸困難")
    root = Path(__file__).resolve().parents[1]
    official = json.loads((root / "studio_backend/irodori_tags.json").read_text(encoding="utf-8"))
    ja = json.loads((root / "studio_backend/irodori_tags_ja.json").read_text(encoding="utf-8"))
    assert len(ja) == 17425 and set(ja) == {x[0] for x in official}
    assert all(v.strip() for v in ja.values())
