"""Local, bearer-authenticated API used by the Irodori Studio Reader.

The Reader deliberately lives outside the normal ``/api`` surface.  A browser
extension can therefore be granted access to this small, read-oriented surface
without making the project manager, training and backend-management endpoints
cross-origin accessible.  All synthesis is delegated to the resident
``StudioEngine`` and the shared ``VoiceProfileStore``; this module never loads a
second inference runtime.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import re
import secrets
import threading
import uuid
import wave
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import ValidationError
from starlette.middleware.base import BaseHTTPMiddleware

from studio_backend.models import (
    ReaderConcatRequest,
    ReaderJobCreateRequest,
    ReaderTokenRotateRequest,
)
from studio_backend.profile_synthesis import build_profile_synthesis_payload, profile_engine
from studio_backend.reading_annotations import apply_readings

READER_API_PREFIX = "/reader-api/v1"
_SAFE_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient", "testserver"}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _normalise_origins(origins: Iterable[str] | None) -> list[str]:
    """Return exact origins only; wildcard CORS is intentionally unsupported."""

    if origins is None:
        raw = os.environ.get("IRODORI_READER_EXTENSION_ORIGINS", "")
        origins = raw.split(",")
    result: list[str] = []
    for origin in origins:
        value = str(origin).strip().rstrip("/")
        if not value or value == "*" or value in result:
            continue
        # ``Origin`` is a scheme + authority value.  Do not accept a path or
        # whitespace, because a malformed value would make CORS policy unclear.
        if any(char.isspace() for char in value) or "/" in value.split("://", 1)[-1]:
            continue
        result.append(value)
    return result


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _token_hint(token: str) -> str:
    if len(token) <= 10:
        return "*" * len(token)
    return f"{token[:4]}…{token[-4:]}"


def parse_bearer_token(authorization: str | None) -> str | None:
    """Parse one RFC 6750-style header without accepting ambiguous values."""

    if not authorization:
        return None
    scheme, separator, credentials = authorization.strip().partition(" ")
    if not separator or scheme.lower() != "bearer":
        return None
    credentials = credentials.strip()
    if not credentials or " " in credentials or "\t" in credentials:
        return None
    return credentials


class ReaderTokenStore:
    """Persist a hash of the Reader token and never write the secret to disk.

    The raw token is returned only by an explicit first-party Studio provisioning
    or authenticated ``rotate`` call. The external Reader router never creates
    an unauthenticated secret; subsequent rotations require the current token
    (the route also accepts it in the request body for clients that cannot set
    an Authorization header).
    """

    SCHEMA_VERSION = 1

    def __init__(self, path: Path, *, allowed_origins: Iterable[str] | None = None) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._origins_authoritative = (
            allowed_origins is not None
            or "IRODORI_READER_EXTENSION_ORIGINS" in os.environ
        )
        self._configured_origins = _normalise_origins(allowed_origins)
        self._ensure_shape()

    def _read(self) -> dict[str, Any]:
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, json.JSONDecodeError):
            value = {}
        if not isinstance(value, dict):
            value = {}
        # CORS is process configuration, not a bearer-secret persistence
        # concern. Keep the JSON file limited to token metadata; an explicit
        # constructor/env allowlist is held in memory for this process only.
        origins = self._configured_origins if self._origins_authoritative else []
        value.setdefault("schema_version", self.SCHEMA_VERSION)
        value.setdefault("token_hash", None)
        value.setdefault("token_hint", None)
        value.setdefault("created_at", None)
        value.setdefault("updated_at", None)
        value["allowed_origins"] = _normalise_origins(origins)
        return value

    def _write(self, value: dict[str, Any]) -> None:
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        persisted = {key: item for key, item in value.items() if key != "allowed_origins"}
        temporary.write_text(
            json.dumps(persisted, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        temporary.replace(self.path)

    def _ensure_shape(self) -> None:
        with self._lock:
            value = self._read()
            changed = not self.path.is_file() or value.get("schema_version") != self.SCHEMA_VERSION
            if self._origins_authoritative and value.get("allowed_origins") != self._configured_origins:
                value["allowed_origins"] = list(self._configured_origins)
                changed = True
            value["schema_version"] = self.SCHEMA_VERSION
            if changed:
                self._write(value)

    @property
    def allowed_origins(self) -> list[str]:
        with self._lock:
            return list(self._read()["allowed_origins"])

    @property
    def configured(self) -> bool:
        with self._lock:
            return bool(self._read().get("token_hash"))

    def verify(self, token: str | None) -> bool:
        if not token:
            return False
        with self._lock:
            expected = self._read().get("token_hash")
        return bool(expected) and hmac.compare_digest(str(expected), _hash_token(token))

    def status(self) -> dict[str, Any]:
        with self._lock:
            value = self._read()
            configured = bool(value.get("token_hash"))
            return {
                "configured": configured,
                "token_hint": value.get("token_hint") if configured else None,
                "created_at": value.get("created_at") if configured else None,
                "updated_at": value.get("updated_at") if configured else None,
                "allowed_origins": list(value.get("allowed_origins") or []),
                "local_only": True,
            }

    def rotate(self) -> str:
        token = secrets.token_urlsafe(32)
        now = _utc_now()
        with self._lock:
            value = self._read()
            value.update(
                {
                    "schema_version": self.SCHEMA_VERSION,
                    "token_hash": _hash_token(token),
                    "token_hint": _token_hint(token),
                    "created_at": value.get("created_at") or now,
                    "updated_at": now,
                }
            )
            self._write(value)
        return token


def _is_local_request(request: Request) -> bool:
    """Enforce loopback clients while keeping Starlette's test client usable."""

    host = request.client.host if request.client else ""
    return not host or host.lower() in _LOOPBACK_HOSTS


def reader_auth_dependency(token_store: ReaderTokenStore) -> Callable[..., None]:
    """Create a FastAPI dependency for the dedicated Reader surface."""

    def require_reader_auth(
        request: Request,
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> None:
        if not _is_local_request(request):
            raise HTTPException(status_code=403, detail="Reader API is local-only")
        if not token_store.configured:
            raise HTTPException(status_code=503, detail="Reader API token is not configured")
        if not token_store.verify(parse_bearer_token(authorization)):
            raise HTTPException(
                status_code=401,
                detail="Reader API bearer token is required",
                headers={"WWW-Authenticate": "Bearer"},
            )

    return require_reader_auth


class ReaderCORSMiddleware(BaseHTTPMiddleware):
    """Apply exact-origin CORS headers to ``/reader-api/v1`` only.

    The normal Studio ``/api`` middleware remains unchanged, so adding a Chrome
    extension origin here cannot grant that extension cross-origin access to
    projects, model management, training, or backend setup routes.
    """

    def __init__(self, app: Any, *, origin_provider: Callable[[], Sequence[str]]) -> None:
        super().__init__(app)
        self.origin_provider = origin_provider

    def _allowed(self, origin: str | None) -> bool:
        return bool(origin) and origin in self.origin_provider()

    async def dispatch(self, request: Request, call_next: Callable[..., Any]) -> Response:
        if not (
            request.url.path == READER_API_PREFIX
            or request.url.path.startswith(f"{READER_API_PREFIX}/")
        ):
            return await call_next(request)
        origin = request.headers.get("origin")
        if request.method == "OPTIONS":
            if not self._allowed(origin):
                return Response(status_code=403, content="Origin is not allowed")
            return Response(
                status_code=204,
                headers={
                    "Access-Control-Allow-Origin": origin or "",
                    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                    "Access-Control-Allow-Headers": "Authorization, Content-Type",
                    "Access-Control-Max-Age": "600",
                    "Vary": "Origin",
                },
            )
        response = await call_next(request)
        if self._allowed(origin):
            response.headers["Access-Control-Allow-Origin"] = origin or ""
            response.headers["Access-Control-Expose-Headers"] = "Content-Disposition"
            response.headers["Vary"] = "Origin"
        return response


def _safe_identifier(value: str, *, label: str) -> str:
    value = str(value).strip()
    if not _SAFE_IDENTIFIER.fullmatch(value) or ".." in value:
        raise ValueError(f"Invalid {label}")
    return value


def _safe_audio_path(audio_dir: Path, audio_file: str | None) -> Path:
    if not audio_file:
        raise ValueError("Audio is not available")
    candidate = Path(str(audio_file)).expanduser()
    # Engine-generated files must be a direct child WAV.  This rejects absolute
    # paths and traversal even if a compromised job record is supplied.
    if candidate.name != str(audio_file) or candidate.suffix.lower() != ".wav":
        raise ValueError("Invalid generated audio path")
    root = audio_dir.resolve()
    resolved = (root / candidate.name).resolve()
    if resolved.parent != root or not resolved.is_file():
        raise FileNotFoundError("Generated audio not found")
    return resolved


@dataclass
class _ReaderLine:
    id: str
    text: str
    profile_id: str
    engine_job_id: str
    status: str = "queued"
    audio_file: str | None = None
    error: str | None = None
    used_seed: int | None = None
    duration: float | None = None
    sample_rate: int | None = None

    def public_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "profile_id": self.profile_id,
            "status": self.status,
            # Historical extension clients use ready/durationSecs while the
            # Studio API uses audio_available/duration.  Keep both spellings
            # stable so an extension update is not coupled to a Studio update.
            "ready": self.status == "completed" and bool(self.audio_file),
            "audio_available": bool(self.audio_file),
            "audio_file": self.audio_file,
            "error": self.error,
            "used_seed": self.used_seed,
            "duration": self.duration,
            "durationSecs": self.duration,
            "sample_rate": self.sample_rate,
        }


@dataclass
class _ReaderJob:
    id: str
    lines: list[_ReaderLine]
    created_at: str = field(default_factory=_utc_now)
    cancel_requested: bool = False
    finished_at: str | None = None

    def public_dict(self) -> dict[str, Any]:
        statuses = [line.status for line in self.lines]
        if self.cancel_requested and any(status in {"queued", "running"} for status in statuses):
            status = "cancelling"
        elif any(status == "failed" for status in statuses):
            status = "failed"
        elif any(status == "cancelled" for status in statuses) and not any(
            status in {"queued", "running"} for status in statuses
        ):
            status = "cancelled"
        elif all(status == "completed" for status in statuses):
            status = "completed"
        elif any(status == "running" for status in statuses):
            status = "running"
        else:
            status = "queued"
        if status in {"completed", "failed", "cancelled"} and self.finished_at is None:
            self.finished_at = _utc_now()
        return {
            "id": self.id,
            "jobId": self.id,
            "status": status,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
            "cancel_requested": self.cancel_requested,
            "line_count": len(self.lines),
            "completed_count": sum(line.status == "completed" for line in self.lines),
            "lines": [line.public_dict() for line in self.lines],
        }


class ReaderJobManager:
    """Adapter from Reader sessions to the resident StudioEngine queue."""

    def __init__(self, *, engine: Any, voice_profile_store: Any, audio_dir: Path) -> None:
        self.engine = engine
        self.voice_profile_store = voice_profile_store
        self.audio_dir = audio_dir
        self.audio_dir.mkdir(parents=True, exist_ok=True)
        self._jobs: dict[str, _ReaderJob] = {}
        self._lock = threading.RLock()

    def _sync_line(self, line: _ReaderLine) -> None:
        try:
            result = self.engine.get_job(line.engine_job_id)
        except (KeyError, LookupError):
            line.status = "failed"
            line.error = "Engine job not found"
            return
        line.status = str(result.get("status") or "queued")
        line.audio_file = result.get("audio_file") or line.audio_file
        line.error = result.get("error")
        line.used_seed = result.get("used_seed")
        line.duration = result.get("duration")
        line.sample_rate = result.get("sample_rate")

    def _sync_job(self, job: _ReaderJob) -> None:
        for line in job.lines:
            self._sync_line(line)
        statuses = [line.status for line in job.lines]
        if statuses and all(status in {"completed", "failed", "cancelled"} for status in statuses):
            if job.finished_at is None:
                job.finished_at = _utc_now()

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            jobs = sorted(self._jobs.values(), key=lambda item: item.created_at, reverse=True)
            for job in jobs:
                self._sync_job(job)
            return [job.public_dict() for job in jobs[: max(1, min(limit, 200))]]

    def get(self, job_id: str) -> dict[str, Any]:
        job_id = _safe_identifier(job_id, label="job ID")
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError(job_id)
            self._sync_job(job)
            return job.public_dict()

    def _get_state(self, job_id: str) -> _ReaderJob:
        job_id = _safe_identifier(job_id, label="job ID")
        job = self._jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        self._sync_job(job)
        return job

    def create(self, request: ReaderJobCreateRequest) -> dict[str, Any]:
        lines_request = request.normalized_lines()
        if not lines_request:
            raise ValueError("At least one line is required")
        if len(lines_request) > 256:
            raise ValueError("Reader job contains too many lines")
        default_profile = request.profile_id or request.speaker
        seen_ids: set[str] = set()
        states: list[_ReaderLine] = []
        reader_id = uuid.uuid4().hex
        try:
            for index, line_request in enumerate(lines_request):
                line_id = _safe_identifier(
                    line_request.id or f"line-{index + 1}-{uuid.uuid4().hex[:8]}",
                    label="line ID",
                )
                if line_id in seen_ids:
                    raise ValueError(f"Duplicate line ID: {line_id}")
                seen_ids.add(line_id)
                profile_id = _safe_identifier(
                    line_request.resolved_profile_id or default_profile or "",
                    label="profile ID",
                )
                try:
                    profile = self.voice_profile_store.get(profile_id)
                except (KeyError, LookupError) as exc:
                    raise LookupError(f"Voice profile not found: {profile_id}") from exc
                if profile.get("enabled") is False:
                    raise ValueError(f"Voice profile is disabled: {profile_id}")
                payload = build_profile_synthesis_payload(
                    profile,
                    line_request.text,
                    line_id=f"reader-{reader_id}-{line_id}",
                    caption=line_request.caption,
                    speed=line_request.speed,
                    num_steps=line_request.num_steps,
                    seed=line_request.seed,
                )
                if line_request.synthesis_text:
                    payload.synthesis_text = line_request.synthesis_text
                elif line_request.readings:
                    payload.synthesis_text = apply_readings(line_request.text, line_request.readings)
                engine_result = self.engine.create_job(payload)
                engine_job_id = str(engine_result.get("id") or "").strip()
                if not engine_job_id:
                    raise RuntimeError("Engine did not return a job ID")
                states.append(
                    _ReaderLine(
                        id=line_id,
                        text=line_request.text,
                        profile_id=profile_id,
                        engine_job_id=engine_job_id,
                    )
                )
        except Exception:
            for line in states:
                try:
                    self.engine.cancel_job(line.engine_job_id)
                except Exception:
                    pass
            raise
        job = _ReaderJob(id=reader_id, lines=states)
        with self._lock:
            self._jobs[job.id] = job
            self._sync_job(job)
            return job.public_dict()

    def cancel(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._get_state(job_id)
            job.cancel_requested = True
            for line in job.lines:
                if line.status in {"queued", "running"}:
                    try:
                        self.engine.cancel_job(line.engine_job_id)
                    except KeyError:
                        line.status = "failed"
                        line.error = "Engine job not found"
            self._sync_job(job)
            return job.public_dict()

    def line_path(self, job_id: str, line_id: str) -> Path:
        with self._lock:
            job = self._get_state(job_id)
            line_id = _safe_identifier(line_id, label="line ID")
            line = next((item for item in job.lines if item.id == line_id), None)
            if line is None:
                raise KeyError(line_id)
            if line.status != "completed":
                raise RuntimeError(f"Line is not complete ({line.status})")
            return _safe_audio_path(self.audio_dir, line.audio_file)

    def line_path_by_ref(self, job_id: str, line_ref: str) -> Path:
        """Resolve either a stable line ID or the zero-based extension index."""

        with self._lock:
            job = self._get_state(job_id)
            try:
                index = int(line_ref)
            except (TypeError, ValueError):
                index = -1
            if 0 <= index < len(job.lines):
                line_id = job.lines[index].id
            else:
                line_id = line_ref
        return self.line_path(job_id, line_id)

    def concat_path_data(
        self, job_id: str, *, line_ids: Sequence[str] | None, gap_ms: int
    ) -> tuple[bytes, str]:
        with self._lock:
            job = self._get_state(job_id)
            wanted = list(line_ids) if line_ids is not None else [line.id for line in job.lines]
            if not wanted:
                raise ValueError("No lines selected")
            selected: list[_ReaderLine] = []
            for raw_id in wanted:
                safe_id = _safe_identifier(raw_id, label="line ID")
                line = next((item for item in job.lines if item.id == safe_id), None)
                if line is None:
                    raise KeyError(safe_id)
                if line not in selected:
                    selected.append(line)
            paths = [self.line_path(job.id, line.id) for line in selected]

        # Read outside the manager lock.  The generated WAVs are immutable once
        # an engine job has completed, so this cannot race a writer.
        params: tuple[int, int, int] | None = None
        frames: list[bytes] = []
        for index, path in enumerate(paths):
            try:
                with wave.open(str(path), "rb") as source:
                    if source.getcomptype() != "NONE":
                        raise ValueError("Only PCM WAV files can be concatenated")
                    current = (source.getnchannels(), source.getsampwidth(), source.getframerate())
                    if params is None:
                        params = current
                    elif params != current:
                        raise ValueError("Reader lines have incompatible WAV formats")
                    if index and gap_ms:
                        assert params is not None
                        gap_frames = round(params[2] * gap_ms / 1000)
                        silence_byte = b"\x80" if params[1] == 1 else b"\x00"
                        frames.append(silence_byte * params[0] * params[1] * gap_frames)
                    frames.append(source.readframes(source.getnframes()))
            except (wave.Error, EOFError, OSError) as exc:
                raise ValueError("Invalid generated WAV file") from exc
        if params is None:
            raise ValueError("No audio frames available")
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as output:
            output.setnchannels(params[0])
            output.setsampwidth(params[1])
            output.setframerate(params[2])
            output.writeframes(b"".join(frames))
        return buffer.getvalue(), f"reader-{job_id[:12]}.wav"


def _public_profile(profile: dict[str, Any]) -> dict[str, Any]:
    """Expose stable speaker metadata while hiding local asset paths."""

    return {
        key: profile.get(key)
        for key in (
            "profile_id",
            "speaker_uuid",
            "style_id",
            "name",
            "style_name",
            "display_order",
            "enabled",
            "source_type",
        )
        if key in profile
    }


def create_reader_router(
    *,
    engine: Any,
    voice_profile_store: Any,
    audio_dir: Path,
    token_store: ReaderTokenStore,
) -> APIRouter:
    """Build the dedicated router without importing the global ``server`` app."""

    router = APIRouter(prefix=READER_API_PREFIX, tags=["reader"])
    manager = ReaderJobManager(
        engine=engine, voice_profile_store=voice_profile_store, audio_dir=audio_dir
    )
    auth = reader_auth_dependency(token_store)

    @router.get("/auth/status")
    def auth_status(request: Request) -> dict[str, Any]:
        if not _is_local_request(request):
            raise HTTPException(status_code=403, detail="Reader API is local-only")
        return token_store.status()

    @router.post("/auth/rotate")
    def rotate_token(
        request: Request,
        body: ReaderTokenRotateRequest | None = None,
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> dict[str, Any]:
        if not _is_local_request(request):
            raise HTTPException(status_code=403, detail="Reader API is local-only")
        supplied = (body.current_token if body else None) or parse_bearer_token(authorization)
        if not token_store.configured or not token_store.verify(supplied):
            raise HTTPException(
                status_code=401,
                detail="Current Reader API token is required to rotate",
                headers={"WWW-Authenticate": "Bearer"},
            )
        token = token_store.rotate()
        return {"token": token, "status": token_store.status()}

    @router.get("/health", dependencies=[Depends(auth)])
    def reader_health() -> dict[str, Any]:
        return {
            "ok": True,
            "service": "irodori-studio-reader",
            "api_version": "v1",
            "local_only": True,
            "model": engine.status(),
            "auth": token_store.status(),
        }

    @router.get("/speakers", dependencies=[Depends(auth)])
    def reader_speakers() -> list[dict[str, Any]]:
        try:
            profiles = voice_profile_store.list(enabled_only=True)
        except TypeError:
            profiles = [item for item in voice_profile_store.list() if item.get("enabled", True)]
        return [_public_profile(profile) for profile in profiles]

    @router.get("/jobs", dependencies=[Depends(auth)])
    def reader_jobs(limit: int = 50) -> list[dict[str, Any]]:
        return manager.list(limit)

    @router.post("/jobs", status_code=202, dependencies=[Depends(auth)])
    def create_reader_job(request: ReaderJobCreateRequest) -> dict[str, Any]:
        status = engine.status()
        if status.get("loaded") is False:
            # A Drama3 profile can cold-start the shared service from the same
            # resident Studio FIFO.  Irodori keeps the historical explicit-load
            # requirement because its checkpoint/device selection is not
            # inferable from a Reader line.
            drama_profile = True
            for line in request.normalized_lines():
                profile_id = line.resolved_profile_id or request.profile_id or request.speaker
                if not profile_id:
                    drama_profile = False
                    break
                try:
                    profile = voice_profile_store.get(profile_id)
                except (KeyError, LookupError):
                    drama_profile = False
                    break
                if profile_engine(profile) != "drama3":
                    drama_profile = False
                    break
            if not drama_profile:
                raise HTTPException(status_code=409, detail="モデルを先にロードしてください")
        try:
            return manager.create(request)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, ValidationError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.get("/jobs/{job_id}", dependencies=[Depends(auth)])
    @router.get("/jobs/{job_id}/status", dependencies=[Depends(auth)])
    def reader_job_status(job_id: str) -> dict[str, Any]:
        try:
            return manager.get(job_id)
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=404, detail="Reader job not found") from exc

    @router.post("/jobs/{job_id}/cancel", dependencies=[Depends(auth)])
    def cancel_reader_job(job_id: str) -> dict[str, Any]:
        try:
            return manager.cancel(job_id)
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=404, detail="Reader job not found") from exc

    @router.get(
        "/jobs/{job_id}/lines/{line_id}/audio",
        dependencies=[Depends(auth)],
    )
    @router.get("/jobs/{job_id}/line-audio/{line_id}", dependencies=[Depends(auth)])
    def reader_line_audio(job_id: str, line_id: str) -> Response:
        try:
            path = manager.line_path(job_id, line_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Reader line not found") from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Reader audio not found") from exc
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return StreamingResponse(
            iter((path.read_bytes(),)),
            media_type="audio/wav",
            headers={"Content-Disposition": f'inline; filename="{path.name}"'},
        )

    @router.get("/jobs/{job_id}/lines/{line_ref}", dependencies=[Depends(auth)])
    def reader_line_audio_by_ref(job_id: str, line_ref: str) -> Response:
        try:
            path = manager.line_path_by_ref(job_id, line_ref)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Reader line not found") from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Reader audio not found") from exc
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return StreamingResponse(
            iter((path.read_bytes(),)),
            media_type="audio/wav",
            headers={"Content-Disposition": f'inline; filename="{path.name}"'},
        )

    @router.get("/line-audio/{job_id}/{line_id}", dependencies=[Depends(auth)])
    def reader_line_audio_short(job_id: str, line_id: str) -> Response:
        return reader_line_audio(job_id, line_id)

    @router.post("/jobs/{job_id}/concat", dependencies=[Depends(auth)])
    def concat_reader_job(job_id: str, request: ReaderConcatRequest) -> Response:
        try:
            content, filename = manager.concat_path_data(
                job_id,
                line_ids=request.line_ids,
                gap_ms=request.silenceMs if request.silenceMs is not None else request.gap_ms,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Reader line or job not found") from exc
        except (FileNotFoundError, RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return Response(
            content=content,
            media_type="audio/wav",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    # Expose the manager for server diagnostics and deterministic unit tests;
    # this is not part of the HTTP contract.
    router.reader_job_manager = manager  # type: ignore[attr-defined]
    return router


__all__ = [
    "READER_API_PREFIX",
    "ReaderCORSMiddleware",
    "ReaderJobManager",
    "ReaderTokenStore",
    "create_reader_router",
    "parse_bearer_token",
    "reader_auth_dependency",
]
