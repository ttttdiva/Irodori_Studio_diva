from __future__ import annotations

import json
import threading
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field


class CaptionPreset(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=100)
    caption: str = Field(default="", max_length=1000)
    voiceCaption: str | None = Field(default=None, max_length=1000)


class CaptionPresetCollection(BaseModel):
    revision: int = Field(ge=0)
    defaultPresetId: str | None = None
    presets: list[CaptionPreset] = Field(default_factory=list, max_length=500)


class CaptionPresetStore:
    """Profile-keyed templates, written atomically and guarded against lost updates."""

    def __init__(self, path: Path, profiles: Any):
        self.path = path
        self.profiles = profiles
        self.lock = threading.RLock()

    def _read(self) -> dict:
        if not self.path.exists():
            return {"schema_version": 1, "voices": {}}
        # Do not silently overwrite a corrupt index with an empty collection.
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if data.get("schema_version") != 1 or not isinstance(data.get("voices"), dict):
            raise ValueError("Invalid caption preset index")
        return data

    def _profile(self, profile_id: str) -> None:
        try:
            self.profiles.get(profile_id)
        except (KeyError, ValueError):
            raise HTTPException(status_code=404, detail="Voice profile not found")

    def get(self, profile_id: str) -> dict:
        self._profile(profile_id)
        with self.lock:
            return self._read()["voices"].get(profile_id, {"revision": 0, "defaultPresetId": None, "presets": []})

    def put(self, profile_id: str, collection: CaptionPresetCollection) -> dict:
        self._profile(profile_id)
        items = [item.model_dump() for item in collection.presets]
        ids = [item["id"] for item in items]
        if len(ids) != len(set(ids)) or any(not item["name"].strip() for item in items):
            raise HTTPException(status_code=422, detail="Preset IDs must be unique and names cannot be blank")
        if collection.defaultPresetId is not None and collection.defaultPresetId not in ids:
            raise HTTPException(status_code=422, detail="Default preset does not exist")
        with self.lock:
            data = self._read()
            current = data["voices"].get(profile_id, {"revision": 0})
            if current["revision"] != collection.revision:
                raise HTTPException(status_code=409, detail="Presets changed elsewhere; reload and retry")
            result = {"revision": collection.revision + 1, "defaultPresetId": collection.defaultPresetId, "presets": items}
            data["voices"][profile_id] = result
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_name(f".{self.path.name}.{uuid.uuid4().hex}.tmp")
            try:
                temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                temporary.replace(self.path)
            finally:
                temporary.unlink(missing_ok=True)
            return result


def create_caption_presets_router(profiles: Any, path: Path) -> APIRouter:
    store = CaptionPresetStore(path, profiles)
    router = APIRouter()

    @router.get("/api/voice-profiles/{profile_id}/caption-presets")
    def get_caption_presets(profile_id: str) -> dict:
        return store.get(profile_id)

    @router.put("/api/voice-profiles/{profile_id}/caption-presets")
    def put_caption_presets(profile_id: str, collection: CaptionPresetCollection) -> dict:
        return store.put(profile_id, collection)

    return router
