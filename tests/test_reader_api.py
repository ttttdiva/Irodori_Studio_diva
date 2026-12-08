from __future__ import annotations

import json
import wave
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from studio_backend.reader_api import (
    ReaderCORSMiddleware,
    ReaderTokenStore,
    create_reader_router,
    parse_bearer_token,
)


class _FakeEngine:
    def __init__(self, audio_dir: Path) -> None:
        self.audio_dir = audio_dir
        self.jobs: dict[str, dict] = {}
        self.next_id = 0

    def status(self) -> dict:
        return {"loaded": True, "queue_depth": 0}

    def create_job(self, payload) -> dict:
        self.next_id += 1
        job_id = f"engine-{self.next_id}"
        audio_file = f"{job_id}.wav"
        with wave.open(str(self.audio_dir / audio_file), "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(16_000)
            output.writeframes(b"\x00\x00" * 160)
        self.jobs[job_id] = {
            "id": job_id,
            "status": "completed",
            "audio_file": audio_file,
            "sample_rate": 16_000,
            "duration": 0.01,
            "used_seed": 42,
        }
        return {"id": job_id}

    def get_job(self, job_id: str) -> dict:
        return self.jobs[job_id]

    def cancel_job(self, job_id: str) -> dict:
        self.jobs[job_id]["status"] = "cancelled"
        return self.jobs[job_id]


class _FakeProfiles:
    profiles = {
        "profile-a": {
            "profile_id": "profile-a",
            "speaker_uuid": "speaker-a",
            "style_id": 1000,
            "name": "A",
            "style_name": "ノーマル",
            "enabled": True,
            "source_type": "none",
            "speed": 1.0,
            "num_steps": 4,
        },
    }

    def get(self, profile_id: str) -> dict:
        if profile_id not in self.profiles:
            raise KeyError(profile_id)
        return dict(self.profiles[profile_id])

    def list(self, *, enabled_only: bool = False) -> list[dict]:
        values = [dict(profile) for profile in self.profiles.values()]
        return values if enabled_only else values


def _client(tmp_path: Path, *, origins: list[str] | None = None):
    token_store = ReaderTokenStore(tmp_path / "reader-api.json", allowed_origins=origins)
    engine = _FakeEngine(tmp_path)
    app = FastAPI()
    app.add_middleware(
        ReaderCORSMiddleware,
        origin_provider=lambda: token_store.allowed_origins,
    )
    app.include_router(
        create_reader_router(
            engine=engine,
            voice_profile_store=_FakeProfiles(),
            audio_dir=tmp_path,
            token_store=token_store,
        )
    )
    return TestClient(app), token_store


def test_bearer_parser_rejects_ambiguous_headers() -> None:
    assert parse_bearer_token("Bearer abc") == "abc"
    assert parse_bearer_token("bearer abc") == "abc"
    assert parse_bearer_token("Basic abc") is None
    assert parse_bearer_token("Bearer abc def") is None


def test_token_is_explicitly_generated_and_persisted_as_hash(tmp_path: Path) -> None:
    store = ReaderTokenStore(tmp_path / "token.json")
    assert store.status()["configured"] is False
    token = store.rotate()
    assert store.verify(token)
    data = (tmp_path / "token.json").read_text(encoding="utf-8")
    assert token not in data
    assert store.status()["token_hint"]
    reloaded = ReaderTokenStore(tmp_path / "token.json")
    assert reloaded.verify(token)


def test_token_rotation_requires_current_secret_after_first_issue(tmp_path: Path) -> None:
    client, store = _client(tmp_path)
    first = store.rotate()
    assert client.post("/reader-api/v1/auth/rotate").status_code == 401
    second = client.post(
        "/reader-api/v1/auth/rotate",
        json={"current_token": first},
    ).json()["token"]
    assert second != first
    assert client.get(
        "/reader-api/v1/speakers",
        headers={"Authorization": f"Bearer {first}"},
    ).status_code == 401


def test_reader_routes_use_resident_engine_and_support_extension_aliases(tmp_path: Path) -> None:
    client, store = _client(tmp_path)
    assert client.get("/reader-api/v1/health").status_code == 503
    token = store.rotate()
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/reader-api/v1/speakers", headers=headers).json()[0]["profile_id"] == "profile-a"

    response = client.post(
        "/reader-api/v1/jobs",
        headers=headers,
        json={"lines": [{"text": "一行目", "speaker": "profile-a"}, {"text": "二行目", "speaker": "profile-a"}]},
    )
    assert response.status_code == 202
    job = response.json()
    assert job["jobId"] == job["id"]
    assert all(line["ready"] and line["durationSecs"] == 0.01 for line in job["lines"])

    status = client.get(f"/reader-api/v1/jobs/{job['jobId']}", headers=headers)
    assert status.status_code == 200
    audio = client.get(f"/reader-api/v1/jobs/{job['jobId']}/lines/0", headers=headers)
    assert audio.status_code == 200
    assert audio.headers["content-type"].startswith("audio/wav")
    concat = client.post(
        f"/reader-api/v1/jobs/{job['jobId']}/concat",
        headers=headers,
        json={"silenceMs": 10},
    )
    assert concat.status_code == 200
    assert concat.content.startswith(b"RIFF")


def test_reader_cancel_keeps_session_state_after_client_request(tmp_path: Path) -> None:
    client, store = _client(tmp_path)
    token = store.rotate()
    headers = {"Authorization": f"Bearer {token}"}
    job = client.post(
        "/reader-api/v1/jobs",
        headers=headers,
        json={"text": "一行", "profile_id": "profile-a"},
    ).json()
    cancelled = client.post(f"/reader-api/v1/jobs/{job['id']}/cancel", headers=headers)
    # Fake jobs complete immediately; the manager still retains and reports the
    # session rather than deleting it when cancellation arrives late.
    assert cancelled.status_code == 200
    assert client.get(f"/reader-api/v1/jobs/{job['id']}", headers=headers).status_code == 200


def test_reader_cors_is_exact_and_does_not_apply_to_generic_api(tmp_path: Path) -> None:
    client, _ = _client(tmp_path, origins=["chrome-extension://abc"])
    allowed = client.options(
        "/reader-api/v1/health",
        headers={"Origin": "chrome-extension://abc", "Access-Control-Request-Method": "GET"},
    )
    assert allowed.status_code == 204
    assert allowed.headers["access-control-allow-origin"] == "chrome-extension://abc"
    denied = client.options(
        "/reader-api/v1/health",
        headers={"Origin": "chrome-extension://other", "Access-Control-Request-Method": "GET"},
    )
    assert denied.status_code == 403


def test_explicit_empty_origin_environment_revokes_persisted_allowlist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "reader-api.json"
    seeded = ReaderTokenStore(path, allowed_origins=["chrome-extension://old"])
    assert seeded.allowed_origins == ["chrome-extension://old"]
    assert "allowed_origins" not in json.loads(path.read_text(encoding="utf-8"))
    monkeypatch.setenv("IRODORI_READER_EXTENSION_ORIGINS", "")
    revoked = ReaderTokenStore(path)
    assert revoked.allowed_origins == []


@pytest.mark.parametrize("bad_profile", ["../secret", "C:\\secret", "profile/a"])
def test_reader_rejects_path_like_profile_ids(tmp_path: Path, bad_profile: str) -> None:
    client, store = _client(tmp_path)
    token = store.rotate()
    response = client.post(
        "/reader-api/v1/jobs",
        headers={"Authorization": f"Bearer {token}"},
        json={"text": "一行", "profile_id": bad_profile},
    )
    assert response.status_code == 400
