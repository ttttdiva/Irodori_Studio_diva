from pathlib import Path

import pytest
from fastapi import HTTPException

from studio_backend.caption_presets import CaptionPresetCollection, CaptionPresetStore


class Profiles:
    def get(self, identifier):
        if identifier != "voice-1":
            raise KeyError(identifier)
        return {"profile_id": identifier}


def test_persistence_conflict_and_default_validation(tmp_path: Path):
    path = tmp_path / "caption-presets.json"
    store = CaptionPresetStore(path, Profiles())
    payload = CaptionPresetCollection(revision=0, defaultPresetId="p1", presets=[{"id": "p1", "name": "通常", "caption": "静かに"}])
    assert store.put("voice-1", payload)["revision"] == 1
    assert CaptionPresetStore(path, Profiles()).get("voice-1")["presets"][0]["caption"] == "静かに"
    with pytest.raises(HTTPException) as conflict:
        store.put("voice-1", payload)
    assert conflict.value.status_code == 409
    with pytest.raises(HTTPException):
        store.put("voice-1", CaptionPresetCollection(revision=1, defaultPresetId="missing"))
    assert store.get("voice-1")["defaultPresetId"] == "p1"
    with pytest.raises(HTTPException) as missing:
        store.get("unknown")
    assert missing.value.status_code == 404


def test_corrupt_index_is_not_overwritten(tmp_path: Path):
    path = tmp_path / "caption-presets.json"
    path.write_text("bad", encoding="utf-8")
    store = CaptionPresetStore(path, Profiles())
    with pytest.raises(ValueError):
        store.put("voice-1", CaptionPresetCollection(revision=0))
    assert path.read_text(encoding="utf-8") == "bad"
