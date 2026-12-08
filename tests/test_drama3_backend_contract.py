"""Focused Studio-side Drama3 HTTP and profile contract tests."""

from __future__ import annotations

import io
import json
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import FastAPI
from fastapi.testclient import TestClient

from studio_backend.drama3_service import (
    Drama3ServiceClient,
)
from studio_backend.engine import StudioEngine
from studio_backend.models import ModelLoadRequest, SynthesisPayload, VoiceProfileRequest
from studio_backend.profile_synthesis import build_profile_synthesis_payload
from studio_backend.reader_api import ReaderTokenStore, create_reader_router
from studio_backend.voice_profiles import VoiceProfileStore


def _wav() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(44100)
        writer.writeframes(b"\0\0" * 441)
    return buffer.getvalue()


class _Handler(BaseHTTPRequestHandler):
    load_models: list[str] = []
    requests: list[tuple[str, dict]] = []

    def log_message(self, *_args: object) -> None:
        return

    def _json(self, status: int, value: dict) -> None:
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/health":
            self._json(200, {"service": "drama3", "ok": True, "ready": True})
        elif self.path == "/v1/models":
            self._json(
                200,
                {
                    "data": [
                        {"id": "drama3-small", "available": True, "installed": True},
                        {"id": "drama3-q4_k", "available": False, "installed": False},
                        {"id": "drama3-q5_k", "available": False, "installed": False},
                    ]
                },
            )
        else:
            self._json(404, {"detail": "missing"})

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length) or b"{}")
        self.requests.append((self.path, body))
        if self.path == "/v1/drama3/load":
            self.load_models.append(body["model"])
            self._json(200, {"ok": True, "model": body["model"]})
        elif self.path == "/v1/audio/speech":
            audio = _wav()
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(audio)))
            self.end_headers()
            self.wfile.write(audio)
        elif self.path == "/v1/drama3/cancel":
            self._json(200, {"ok": True})
        elif self.path == "/v1/drama3/unload":
            self._json(200, {"ok": True})
        else:
            self._json(404, {"detail": "missing"})


def test_client_uses_identity_checked_health_and_openai_speech_contract() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = Drama3ServiceClient(f"http://127.0.0.1:{server.server_port}")
        assert client.health()["service"] == "drama3"
        assert client.models()[1]["available"] is False
        wav = client.synthesize(
            model="drama3-small",
            text="テスト",
            request_id="job-1",
            temperature=0.7,
            top_k=32,
            top_p=0.9,
        )
        assert wav.startswith(b"RIFF")
        path, request = _Handler.requests[-1]
        assert path == "/v1/audio/speech"
        assert request["request_id"] == "job-1"
        assert request["response_format"] == "wav"
    finally:
        server.shutdown()
        thread.join(timeout=2)


def test_profile_drama_references_round_trip_without_irodori_fields() -> None:
    with TemporaryDirectory() as directory:
        root = Path(directory)
        reference = root / "reference.wav"
        reference.write_bytes(b"wav")
        # The profile store validates/copies references; this test exercises the
        # request and payload boundary without requiring a model runtime.
        request = VoiceProfileRequest(
            name="Drama",
            engine="drama3",
            source_type="drama3",
            ref_wavs=[str(reference)],
            reference_transcripts=["こんにちは"],
            drama_model="drama3-small",
            drama_voice="none",
        )
        assert request.engine == "drama3"
        payload = build_profile_synthesis_payload(
            {**request.model_dump(), "ref_wavs": [str(reference)]},
            "読み上げ",
        )
        assert isinstance(payload, SynthesisPayload)
        assert payload.engine == "drama3"
        assert payload.drama_references == [{"path": str(reference), "transcript": "こんにちは"}]


class _FakeDramaClient:
    def __init__(self) -> None:
        self.loaded: list[str] = []
        self.cancelled = threading.Event()
        self.fail_unload = False

    def load(self, model: str) -> dict[str, object]:
        self.loaded.append(model)
        return {"ok": True, "model": model}

    def unload(self) -> dict[str, object]:
        if self.fail_unload:
            raise RuntimeError("unload failed")
        return {"ok": True}

    def synthesize(self, **_kwargs: object) -> bytes:
        if _kwargs.get("request_id") == "cancel-me":
            while not self.cancelled.wait(0.01):
                pass
            raise RuntimeError("request cancelled")
        return _wav()

    def cancel(self, _request_id: str) -> bool:
        self.cancelled.set()
        return True


class _FakeDramaManager:
    def __init__(self) -> None:
        self.client = _FakeDramaClient()
        self.config = type("Config", (), {"service_url": "http://127.0.0.1:18767"})()

    def ensure_running(self) -> dict[str, object]:
        return {
            "healthy": True,
            "models": [{"id": "drama3-small", "status": "available", "supported": True, "available": True}],
        }

    def status(self) -> dict[str, object]:
        return {
            "healthy": True,
            "running": True,
            "health": {"ready": True, "model": "drama3-small"},
            "models": [{"id": "drama3-small", "status": "available", "supported": True, "available": True}],
        }


def test_studio_engine_routes_drama_job_through_shared_fifo_and_persists_wav() -> None:
    with TemporaryDirectory() as directory:
        manager = _FakeDramaManager()
        engine = StudioEngine(audio_dir=Path(directory), drama3_manager=manager)  # type: ignore[arg-type]
        status = engine.load_model(ModelLoadRequest(engine="drama3", model="drama3-small"))
        assert status["engine"] == "drama3"
        job = engine.create_job(
            SynthesisPayload(engine="drama3", model="drama3-small", text="こんにちは", line_id="line:*1")
        )
        result = engine.wait_for_job(job["id"], timeout=5)
        assert result["status"] == "completed"
        assert result["sample_rate"] == 44100
        assert (Path(directory) / result["audio_file"]).is_file()
        assert manager.client.loaded == ["drama3-small"]


def test_cold_drama_job_cancel_avoids_uncancellable_eager_load() -> None:
    with TemporaryDirectory() as directory:
        manager = _FakeDramaManager()
        engine = StudioEngine(audio_dir=Path(directory), drama3_manager=manager)  # type: ignore[arg-type]
        job = engine.create_job(
            SynthesisPayload(
                engine="drama3",
                model="drama3-small",
                text="キャンセル",
                request_id="cancel-me",
            )
        )
        for _ in range(100):
            if engine.get_job(job["id"])["status"] == "running":
                break
            threading.Event().wait(0.01)
        engine.cancel_job(job["id"])
        result = engine.wait_for_job(job["id"], timeout=5)
        assert result["status"] == "cancelled"
        assert manager.client.loaded == []


def test_drama_unload_failure_does_not_report_a_false_unloaded_state() -> None:
    with TemporaryDirectory() as directory:
        manager = _FakeDramaManager()
        engine = StudioEngine(audio_dir=Path(directory), drama3_manager=manager)  # type: ignore[arg-type]
        engine.load_model(ModelLoadRequest(engine="drama3", model="drama3-small"))
        manager.client.fail_unload = True
        try:
            engine.unload_model()
        except RuntimeError as error:
            assert str(error) == "unload failed"
        else:
            raise AssertionError("unload failure was swallowed")
        assert engine.status()["loaded"] is True


class _ColdReaderEngine:
    def __init__(self) -> None:
        self.payloads: list[SynthesisPayload] = []

    def status(self) -> dict[str, object]:
        return {"loaded": False, "loading": False, "queue_depth": 0, "running_jobs": 0}

    def create_job(self, payload: SynthesisPayload) -> dict[str, str]:
        self.payloads.append(payload)
        return {"id": "reader-drama-job"}

    def get_job(self, _job_id: str) -> dict[str, object]:
        return {"id": "reader-drama-job", "status": "queued"}

    def cancel_job(self, _job_id: str) -> dict[str, object]:
        return {"id": "reader-drama-job", "status": "cancelled"}


class _ColdReaderProfiles:
    def __init__(self, profile: dict[str, object]) -> None:
        self.profile = profile

    def get(self, _profile_id: str) -> dict[str, object]:
        return dict(self.profile)

    def list(self, *, enabled_only: bool = False) -> list[dict[str, object]]:
        return [dict(self.profile)] if not enabled_only or self.profile.get("enabled") else []


def test_reader_drama_profile_can_queue_without_a_loaded_irodori_runtime() -> None:
    engine = _ColdReaderEngine()
    profiles = _ColdReaderProfiles(
        {
            "profile_id": "drama-profile",
            "name": "Drama",
            "enabled": True,
            "engine": "drama3",
            "source_type": "none",
            "drama_model": "drama3-small",
            "drama_voice": "none",
        }
    )
    with TemporaryDirectory() as directory:
        token_store = ReaderTokenStore(Path(directory) / "reader.json")
        token = token_store.rotate()
        app = FastAPI()
        app.include_router(
            create_reader_router(
                engine=engine,
                voice_profile_store=profiles,
                audio_dir=Path(directory),
                token_store=token_store,
            )
        )
        response = TestClient(app).post(
            "/reader-api/v1/jobs",
            headers={"Authorization": f"Bearer {token}"},
            json={"text": "こんにちは", "profile_id": "drama-profile"},
        )
    assert response.status_code == 202
    assert engine.payloads and engine.payloads[0].engine == "drama3"


def test_drama_profile_rename_preserves_sampling_and_cleanup_owns_only_managed_refs() -> None:
    with TemporaryDirectory() as directory:
        root = Path(directory)
        source = root / "source.wav"
        source.write_bytes(b"reference")
        store = VoiceProfileStore(root / "profiles.json")
        first = store.upsert(
            VoiceProfileRequest(
                name="Drama",
                engine="drama3",
                source_type="drama3",
                ref_wavs=[str(source)],
                reference_transcripts=["こんにちは"],
                temperature=1.2,
                top_k=42,
                top_p=0.8,
            )
        )
        managed = Path(first["ref_wavs"][0])
        renamed = store.upsert(VoiceProfileRequest(profile_id=first["profile_id"], name="Renamed"))
        assert renamed["engine"] == "drama3"
        assert renamed["ref_wavs"] == first["ref_wavs"]
        assert managed.is_file(), "Renaming must not delete the profile's managed reference"
        assert renamed["temperature"] == 1.2
        assert renamed["top_k"] == 42
        assert renamed["top_p"] == 0.8
        switched = store.upsert(
            VoiceProfileRequest(
                profile_id=first["profile_id"],
                name="Irodori",
                engine="irodori",
                source_type="none",
            )
        )
        assert switched["engine"] == "irodori"
        assert switched["ref_wavs"] == []
        assert switched["drama_references"] == []
        assert not managed.exists()
        assert source.exists()


class _FakeSocket:
    def __init__(self) -> None:
        self.shutdown_calls: list[int] = []

    def shutdown(self, how: int) -> None:
        self.shutdown_calls.append(how)


class _FakeConnection:
    def __init__(self) -> None:
        self.sock = _FakeSocket()
        self.closed = False

    def close(self) -> None:
        self.closed = True


def test_client_cancel_shutdowns_active_socket_before_canonical_cancel_route() -> None:
    client = Drama3ServiceClient("http://127.0.0.1:18767")
    connection = _FakeConnection()
    client._active["cancel-me"] = connection  # type: ignore[assignment]
    calls: list[str] = []

    def fake_request(_method: str, path: str, **_kwargs: object) -> tuple[int, dict, bytes]:
        calls.append(path)
        return (404, {}, b"{}") if path.startswith("/v1/audio/") else (202, {}, b"{}")

    client._request = fake_request  # type: ignore[method-assign]
    assert client.cancel("cancel-me") is True
    assert connection.sock.shutdown_calls
    assert connection.closed is True
    assert calls[-1] == "/v1/drama3/cancel"


def test_service_broker_waits_and_avoids_detached_process_flag() -> None:
    source = Path(__file__).parents[1] / "studio_backend" / "drama3_service.py"
    text = source.read_text(encoding="utf-8")
    assert "CREATE_NO_WINDOW" in text
    assert "CREATE_NEW_PROCESS_GROUP" in text
    assert "DETACHED_PROCESS" not in text
    assert "process.wait(timeout=90.0)" in text
