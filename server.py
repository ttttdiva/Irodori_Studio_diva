#!/usr/bin/env python3
# ruff: noqa: E402
from __future__ import annotations

import argparse
import base64
import binascii
import json
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

STUDIO_ROOT = Path(__file__).resolve().parent
if str(STUDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDIO_ROOT))

from studio_backend.hf_cache import apply_hugging_face_environment

apply_hugging_face_environment(STUDIO_ROOT)

from studio_backend.runtime_paths import is_irodori_root, resolve_irodori_root

BOOTSTRAP_ONLY = "--bootstrap-only" in sys.argv
if BOOTSTRAP_ONLY:
    if "--workbench-prewarm-anime" in sys.argv:
        raise SystemExit("[studio] Workbench Anime prewarm requires a configured backend")
    from studio_backend.bootstrap_app import run_bootstrap_server

    _bootstrap_parser = argparse.ArgumentParser(add_help=False)
    _bootstrap_parser.add_argument("--port", type=int, default=8765)
    _bootstrap_parser.add_argument("--host", default="127.0.0.1")
    _bootstrap_parser.add_argument("--no-open", action="store_true")
    _bootstrap_parser.add_argument("--access-log", action="store_true")
    _bootstrap_args, _ = _bootstrap_parser.parse_known_args()
    run_bootstrap_server(
        STUDIO_ROOT,
        host=_bootstrap_args.host,
        port=_bootstrap_args.port,
        open_browser=not _bootstrap_args.no_open,
        access_log=_bootstrap_args.access_log,
    )
    raise SystemExit(0)

_bootstrap_parser = argparse.ArgumentParser(add_help=False)
_bootstrap_parser.add_argument("--irodori-root")
_bootstrap_args, _ = _bootstrap_parser.parse_known_args()
try:
    IRODORI_ROOT = resolve_irodori_root(STUDIO_ROOT, _bootstrap_args.irodori_root)
except RuntimeError as exc:
    raise SystemExit(str(exc)) from exc
if str(IRODORI_ROOT) not in sys.path:
    sys.path.insert(0, str(IRODORI_ROOT))

import torch
import uvicorn
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from irodori_tts.inference_runtime import (
    default_runtime_device,
    list_available_runtime_devices,
    list_available_runtime_precisions,
)

from studio_backend.audio_import_jobs import AudioImportJobManager
from studio_backend.backend_manager import (
    BackendManager,
    apply_external_backend_path,
)
from studio_backend.diagnostics import collect_diagnostics
from studio_backend.drama3_service import Drama3ServiceManager, discover_drama3_config
from studio_backend.engine import ManagedModelLoadError, ModelOwnershipConflict, StudioEngine
from studio_backend.exporter import create_production_zip
from studio_backend.generated_audio import delete_generated_audio_files
from studio_backend.model_catalog import build_model_catalog, standard_checkpoint
from studio_backend.llm_providers import create_llm_router
from studio_backend.caption_presets import create_caption_presets_router
from studio_backend.irodori_tags import (
    TagModelRequest, TagAnnotationRequest, configured_base as tag_llm_base,
    list_models as list_tag_llm_models, annotate as annotate_irodori_tags,
)
from studio_backend.models import (
    AnnotationDetectRequest,
    AudioImportJobCreateRequest,
    AudioReleaseRequest,
    BackendInstallRequest,
    BackendUpdateRequest,
    DialogRequest,
    ExternalBackendPathRequest,
    JobResumeRequest,
    ModelLoadRequest,
    ModelUnloadRequest,
    ProductionExportRequest,
    ProfileSynthesisRequest,
    ProjectRenameRequest,
    ProjectSaveRequest,
    ReaderTokenRotateRequest,
    RecordingDatasetCreateRequest,
    RecordingDatasetRenameRequest,
    RecordingReviewRequest,
    StudioConfigUpdateRequest,
    SynthesisPayload,
    SynthesisPlanRequest,
    TrainedModelRenameRequest,
    TrainingJobCreateRequest,
    VoiceProfileRequest,
    VoiceThumbnailSourceRequest,
)
from studio_backend.profile_synthesis import build_profile_synthesis_payload, profile_engine
from studio_backend.project_store import ProjectStore, project_audio_files
from studio_backend.reader_api import (
    READER_API_PREFIX,
    ReaderCORSMiddleware,
    ReaderTokenStore,
    create_reader_router,
    parse_bearer_token,
)
from studio_backend.reading_annotations import apply_readings, detect_annotations
from studio_backend.recording_datasets import RecordingDatasetStore
from studio_backend.studio_config import (
    DEFAULT_HF_REPO,
    inference_selection_has_saved_preference,
    load_config,
    merge_inference_into_selection,
    merge_inference_with_defaults,
    resolve_checkpoint_from_selection,
    save_config,
)
from studio_backend.text_segmentation import split_synthesis_text
from studio_backend.training_jobs import TrainingJobManager
from studio_backend.voice_profiles import VoiceProfileStore, migrate_voice_profile_store
from studio_backend.voicevox_api import create_voicevox_app

WORKSPACE = STUDIO_ROOT / "workspace"
AUDIO_DIR = WORKSPACE / "audio"
EXPORT_DIR = WORKSPACE / "exports"
PROJECT_DIR = WORKSPACE / "projects"
RECORDING_DIR = WORKSPACE / "recordings"
MODEL_DIR = WORKSPACE / "models"
TRAINING_DIR = WORKSPACE / "training"
VOICEVOX_DIR = WORKSPACE / "voicevox"
VOICE_DIR = WORKSPACE / "voices"
for directory in (
    AUDIO_DIR,
    EXPORT_DIR,
    PROJECT_DIR,
    RECORDING_DIR,
    MODEL_DIR,
    TRAINING_DIR,
    VOICEVOX_DIR,
    VOICE_DIR,
):
    directory.mkdir(parents=True, exist_ok=True)

migrate_voice_profile_store(VOICEVOX_DIR / "profiles.json", VOICE_DIR / "profiles.json")

backend_manager = BackendManager(STUDIO_ROOT)
drama3_manager = Drama3ServiceManager(
    studio_root=STUDIO_ROOT,
    config=discover_drama3_config(STUDIO_ROOT),
)
engine = StudioEngine(audio_dir=AUDIO_DIR, drama3_manager=drama3_manager)
project_store = ProjectStore(PROJECT_DIR)
recording_dataset_store = RecordingDatasetStore(RECORDING_DIR)
audio_import_job_manager = AudioImportJobManager(
    workspace=WORKSPACE,
    recording_store=recording_dataset_store,
)
voice_profile_store = VoiceProfileStore(VOICE_DIR / "profiles.json")
reader_token_store = ReaderTokenStore(WORKSPACE / "reader-api.json")
voicevox_runtime: dict[str, Any] = {
    "enabled": True,
    "ready": False,
    "host": "127.0.0.1",
    "port": 50021,
}
gpu_job_launch_lock = threading.RLock()
project_audio_lock = threading.RLock()
model_notice_lock = threading.RLock()
model_runtime_notice: str | None = None
app = FastAPI(title="Irodori Studio Local API", version="0.5.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:4173",
        "http://127.0.0.1:4173",
        "http://terminal.local:4173",
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["*"],
)
# Unlike the broad Studio UI CORS policy above, this middleware is path-scoped
# to ``/reader-api/v1`` and permits only exact origins configured through
# IRODORI_READER_EXTENSION_ORIGINS (or the persisted Reader config).
app.add_middleware(
    ReaderCORSMiddleware,
    origin_provider=lambda: reader_token_store.allowed_origins,
)


def release_generated_audio(audio_files: set[str] | list[str]) -> dict[str, int]:
    """Delete unreferenced Studio-generated WAV files and their metadata sidecars."""
    with project_audio_lock:
        retained = project_store.referenced_audio_files()
        return delete_generated_audio_files(AUDIO_DIR, audio_files, retained=retained)


def _default_checkpoint() -> str:
    config = load_config(STUDIO_ROOT)
    try:
        return resolve_checkpoint_from_selection(config.get("modelSelection") or {})
    except ValueError:
        pass
    preferred = IRODORI_ROOT / "models" / "Irodori-TTS-v4.1-Small" / "model.safetensors"
    if preferred.is_file():
        return str(preferred.absolute())
    candidates = sorted((IRODORI_ROOT / "models").glob("**/model.safetensors"))
    if candidates:
        return str(candidates[0].absolute())
    return standard_checkpoint(IRODORI_ROOT)


def _cuda_capability() -> tuple[int, int] | None:
    if not torch.cuda.is_available():
        return None
    try:
        return tuple(torch.cuda.get_device_capability())
    except (AssertionError, RuntimeError):
        return None


def _model_catalog() -> list[dict[str, Any]]:
    irodori_catalog = build_model_catalog(IRODORI_ROOT, cuda_capability=_cuda_capability())
    try:
        drama_status = drama3_manager.status()
        drama_catalog = drama_status.get("models") or []
    except Exception as exc:
        drama_catalog = [
            {
                "id": model_id,
                "name": model_id,
                "source": model_id,
                "engine": "drama3",
                "status": "error",
                "installed": False,
                "available": False,
                "supported": False,
                "compatibility_message": str(exc),
                "error": str(exc),
            }
            for model_id in ("drama3-small", "drama3-q4_k", "drama3-q5_k")
        ]
    return [*irodori_catalog, *drama_catalog]


def _default_inference_settings() -> dict[str, Any]:
    return _hardware_inference_settings(checkpoint=_default_checkpoint())


def _hardware_inference_settings(*, checkpoint: str) -> dict[str, Any]:
    device = default_runtime_device()
    precisions = list_available_runtime_precisions(device)
    precision = "bf16" if "bf16" in precisions else "fp32"
    return ModelLoadRequest(
        checkpoint=checkpoint,
        model_device=device,
        model_precision=precision,
        codec_device=device,
        codec_precision=precision,
    ).model_dump()


def _preferred_inference_settings() -> dict[str, Any]:
    baseline_checkpoint = standard_checkpoint(IRODORI_ROOT)
    defaults = _hardware_inference_settings(checkpoint=baseline_checkpoint)
    config = load_config(STUDIO_ROOT)
    settings = merge_inference_with_defaults(
        defaults,
        config.get("modelSelection") or {},
    )
    try:
        return ModelLoadRequest.model_validate(settings).model_dump()
    except ValueError:
        return defaults


def _persist_inference_settings(request: ModelLoadRequest) -> None:
    config = load_config(STUDIO_ROOT)
    model_selection = merge_inference_into_selection(
        config.get("modelSelection") or {},
        request.model_dump(),
    )
    save_config(STUDIO_ROOT, {"modelSelection": model_selection})


def _set_model_notice(message: str | None) -> None:
    global model_runtime_notice
    with model_notice_lock:
        model_runtime_notice = message


def _model_status() -> dict[str, Any]:
    status = engine.status()
    manager = globals().get("drama3_manager")
    if "drama3" not in status and manager is not None:
        try:
            status["drama3"] = manager.status()
        except Exception as exc:
            status["drama3"] = {"healthy": False, "error": str(exc)}
    with model_notice_lock:
        status["notice"] = model_runtime_notice
    return status


def _validate_cpu_health_only_args(
    *, cpu_health_only: bool, autoload_model: bool, voicevox_api: bool
) -> None:
    if cpu_health_only and (autoload_model or voicevox_api):
        raise ValueError(
            "--cpu-health-only requires --no-autoload-model and --no-voicevox-api"
        )


def _validate_workbench_prewarm_args(
    *, enabled: bool, host: str, no_open: bool, autoload_model: bool, voicevox_api: bool
) -> None:
    if enabled and (host not in {"127.0.0.1", "::1", "localhost"} or not no_open or autoload_model or voicevox_api):
        raise ValueError(
            "--workbench-prewarm-anime requires loopback, --no-open, "
            "--no-autoload-model and --no-voicevox-api"
        )


def _workbench_prewarm_anime() -> None:
    try:
        from transformers import AutoConfig, AutoModel  # noqa: F401
        from transformers.initialization import no_init_weights  # noqa: F401
    except Exception:
        raise SystemExit("[studio] Workbench Anime prewarm failed") from None


def _asset_scan() -> dict[str, list[str]]:
    models_root = IRODORI_ROOT / "models"
    outputs_root = IRODORI_ROOT / "outputs"
    checkpoints: list[str] = []
    speakers: list[str] = []
    references: list[str] = []
    loras: list[str] = []
    if models_root.exists():
        checkpoints = [str(path.absolute()) for path in models_root.glob("**/model.safetensors")]
        checkpoints.extend(str(path.absolute()) for path in models_root.glob("**/checkpoint_*.pt"))
    if outputs_root.exists():
        for path in outputs_root.glob("**/*.safetensors"):
            lowered = path.name.lower()
            if "speaker" in lowered:
                speakers.append(str(path.resolve()))
            elif path.name == "model.safetensors" or path.name.startswith("checkpoint_"):
                checkpoints.append(str(path.absolute()))
        for extension in ("*.wav", "*.flac", "*.mp3", "*.m4a", "*.ogg"):
            references.extend(str(path.resolve()) for path in outputs_root.glob(f"**/{extension}"))
        loras = [str(path.parent.resolve()) for path in outputs_root.glob("**/adapter_config.json")]
    studio_speakers = MODEL_DIR / "speaker-embeddings"
    studio_loras = MODEL_DIR / "lora"
    if studio_speakers.exists():
        speakers.extend(str(path.resolve()) for path in studio_speakers.glob("**/*.speaker.safetensors"))
    if studio_loras.exists():
        loras.extend(str(path.parent.resolve()) for path in studio_loras.glob("**/adapter_config.json"))
    return {
        "checkpoints": sorted(set(checkpoints)),
        "speaker_embeddings": sorted(set(speakers)),
        "reference_audio": sorted(set(references))[:500],
        "lora_adapters": sorted(set(loras)),
    }


training_job_manager = TrainingJobManager(
    workspace=WORKSPACE,
    irodori_root=IRODORI_ROOT,
    recording_store=recording_dataset_store,
    default_checkpoint=standard_checkpoint(IRODORI_ROOT),
)

reader_router = create_reader_router(
    engine=engine,
    voice_profile_store=voice_profile_store,
    audio_dir=AUDIO_DIR,
    token_store=reader_token_store,
)
app.include_router(reader_router)
app.include_router(create_llm_router(WORKSPACE))
app.include_router(create_caption_presets_router(voice_profile_store, VOICE_DIR / "caption-presets.json"))


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "service": "irodori-studio",
        "workbench_bridge": True,
        "ready": bool(voicevox_runtime.get("ready")),
        "irodori_root": str(IRODORI_ROOT),
        "model": _model_status(),
    }


@app.get("/api/bootstrap")
def bootstrap() -> dict[str, Any]:
    devices = list_available_runtime_devices()
    default_device = default_runtime_device()
    config = load_config(STUDIO_ROOT)
    return {
        "default_checkpoint": _default_checkpoint(),
        "default_hf_repo": DEFAULT_HF_REPO,
        "studio_config": config,
        "backend": backend_manager.status(),
        "devices": devices,
        "precisions": {device: list_available_runtime_precisions(device) for device in devices},
        "default_device": default_device,
        "model_catalog": _model_catalog(),
        "assets": _asset_scan(),
        "model": _model_status(),
        "voice_profiles": voice_profile_store.list(),
        "drama3": drama3_manager.status(),
        "recording_datasets": recording_dataset_store.list(),
        "audio_import_jobs": audio_import_job_manager.list(),
        "training_jobs": training_job_manager.list(),
        "trained_models": training_job_manager.models(),
        "training_paths": training_job_manager.paths(),
        "training_requirements": training_job_manager.requirements(),
        "voicevox_api": dict(voicevox_runtime),
        "reader_api": {
            "prefix": READER_API_PREFIX,
            **reader_token_store.status(),
        },
        "irodori_root": str(IRODORI_ROOT),
    }


@app.post("/api/assets/refresh")
def refresh_assets() -> dict[str, list[str]]:
    return _asset_scan()


@app.get("/api/irodori-v5/tags/config")
def tag_config() -> dict[str, str]:
    return {"base_url": tag_llm_base()}


@app.post("/api/irodori-v5/tags/models")
def tag_models(request: TagModelRequest) -> dict[str, Any]:
    try:
        return {"models": list_tag_llm_models(request)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/irodori-v5/tags/annotate")
def tag_annotate(request: TagAnnotationRequest) -> dict[str, Any]:
    try:
        return annotate_irodori_tags(request)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/voice-profiles")
def list_voice_profiles() -> list[dict[str, Any]]:
    return voice_profile_store.list()


@app.post("/api/voice-profiles")
def save_voice_profile(request: VoiceProfileRequest) -> dict[str, Any]:
    try:
        return voice_profile_store.upsert(request)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Voice profile not found") from exc
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/voice-profiles/{profile_id}/thumbnail")
def get_voice_thumbnail(profile_id: str) -> FileResponse:
    try:
        path = voice_profile_store.thumbnail_file(profile_id)
    except (KeyError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail="サムネイルが見つかりません") from exc
    media_types = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
    return FileResponse(path, media_type=media_types[path.suffix.lower()], headers={
        "Cache-Control": "private, max-age=86400",
        "X-Content-Type-Options": "nosniff",
    })


@app.post("/api/voice-profiles/{profile_id}/thumbnail")
def save_voice_thumbnail(profile_id: str, body: VoiceThumbnailSourceRequest) -> dict[str, Any]:
    try:
        return voice_profile_store.set_thumbnail(profile_id, body.source_path)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="ボイスが見つかりません") from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/voice-profiles/{profile_id}/thumbnail")
def delete_voice_thumbnail(profile_id: str) -> dict[str, Any]:
    try:
        return voice_profile_store.clear_thumbnail(profile_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="ボイスが見つかりません") from exc


@app.delete("/api/voice-profiles/{profile_id}")
def delete_voice_profile(profile_id: str) -> dict[str, bool]:
    try:
        voice_profile_store.delete(profile_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Voice profile not found") from exc
    return {"deleted": True}


@app.get("/api/models")
def list_models() -> list[dict[str, Any]]:
    return _model_catalog()


@app.post("/api/model/load")
def load_model(request: ModelLoadRequest) -> dict[str, Any]:
    try:
        status = engine.load_model(request)
        if not request.operation_id:
            _persist_inference_settings(request)
            _set_model_notice(None)
        return {**status, "notice": None}
    except ModelOwnershipConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ManagedModelLoadError as exc:
        raise HTTPException(status_code=400, detail=exc.diagnostic) from exc
    except Exception as exc:
        detail = "Model load failed" if request.operation_id else str(exc)
        raise HTTPException(status_code=400, detail=detail) from exc


@app.post("/api/model/unload")
def unload_model(request: ModelUnloadRequest | None = None) -> dict[str, Any]:
    try:
        return engine.unload_model(request.operation_id if request else None)
    except Exception as exc:
        detail = "Model release failed" if request and request.operation_id and not isinstance(exc, ModelOwnershipConflict) else str(exc)
        raise HTTPException(status_code=409, detail=detail) from exc


@app.get("/api/model/status")
def model_status() -> dict[str, Any]:
    return _model_status()


@app.post("/api/synthesis/plan")
def plan_synthesis(request: SynthesisPlanRequest) -> dict[str, Any]:
    segments = split_synthesis_text(apply_readings(request.text, request.readings))
    return {"segments": segments, "segment_count": len(segments)}


@app.post("/api/annotations/detect")
def detect_reading_annotations(request: AnnotationDetectRequest) -> dict[str, Any]:
    """Detect reading candidates without mutating the displayed source text."""

    return {
        "text": request.text,
        "annotations": detect_annotations(
            request.text,
            extra_homographs=request.extra_homographs,
            reading_dict=request.reading_dict,
        ),
    }


@app.post("/api/reader-auth/provision")
def provision_reader_auth(
    request: Request,
    body: ReaderTokenRotateRequest | None = None,
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    """Provision/rotate Reader credentials from the first-party Studio UI.

    The external Reader router never provisions an unauthenticated secret. A
    same-origin, loopback-only Studio request is required here to prevent a
    random webpage from racing first-run setup and locking the extension out.
    """

    client_host = (request.client.host if request.client else "").lower()
    if client_host not in {"127.0.0.1", "::1", "localhost", "testclient", "testserver"}:
        raise HTTPException(status_code=403, detail="Reader provisioning is local-only")
    origin = request.headers.get("origin")
    allowed_origins = {
        "http://localhost:4173",
        "http://127.0.0.1:4173",
        "http://terminal.local:4173",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://terminal.local:5173",
        "http://localhost:8765",
        "http://127.0.0.1:8765",
    }
    # Production SPA requests are same-origin even when Studio is launched on
    # a custom loopback port. Keep the explicit dev origins above, but derive
    # the current local server origin rather than hard-coding 8765.
    allowed_origins.add(f"{request.url.scheme}://{request.url.netloc}")
    if origin not in allowed_origins:
        raise HTTPException(status_code=403, detail="Reader provisioning requires the Studio origin")
    supplied = (body.current_token if body else None) or parse_bearer_token(authorization)
    if reader_token_store.configured and not reader_token_store.verify(supplied):
        raise HTTPException(
            status_code=401,
            detail="Current Reader API token is required to rotate",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = reader_token_store.rotate()
    return {"token": token, "status": reader_token_store.status()}


@app.post("/api/voice-profiles/{profile_id}/synthesis", status_code=202)
def synthesize_voice_profile(
    profile_id: str, request: ProfileSynthesisRequest
) -> dict[str, Any]:
    try:
        profile = voice_profile_store.get(profile_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="ボイスが見つかりません") from exc
    status = engine.status()
    profile_is_drama = profile_engine(profile) == "drama3"
    if not status.get("loaded") and not profile_is_drama:
        raise HTTPException(status_code=409, detail="モデルを先にロードしてください")
    synthesis_text = request.synthesis_text or (
        apply_readings(request.text, request.readings) if request.readings else None
    )
    payload = build_profile_synthesis_payload(
        profile,
        request.text,
        line_id=request.line_id or (f"profile-{request.job_id}" if request.job_id else None),
        caption=request.caption,
        voice_caption=request.voice_caption,
        style_caption=request.style_caption,
        cfg_scale_tag=request.cfg_scale_tag,
        cfg_scale_style=request.cfg_scale_style,
        synthesis_text=synthesis_text,
        speed=request.speed,
        num_steps=request.num_steps,
        seed=request.seed,
    )
    payload.operation_id = request.operation_id
    payload.job_id = request.job_id
    try:
        return engine.create_job(payload)
    except ModelOwnershipConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc



@app.get("/api/studio/config")
def get_studio_config() -> dict[str, Any]:
    return load_config(STUDIO_ROOT)


@app.post("/api/studio/config")
def update_studio_config(request: StudioConfigUpdateRequest) -> dict[str, Any]:
    updates: dict[str, Any] = {}
    if request.backend_mode is not None:
        updates["backendMode"] = request.backend_mode
    if request.torch_backend is not None:
        updates["torchBackend"] = request.torch_backend
    if request.hugging_face_home_path is not None:
        updates["huggingFaceHomePath"] = request.hugging_face_home_path
    if request.drama3_runtime_path is not None:
        updates["drama3RuntimePath"] = request.drama3_runtime_path
    if request.drama3_service_path is not None:
        updates["drama3ServicePath"] = request.drama3_service_path
    if request.drama3_service_url is not None:
        updates["drama3ServiceUrl"] = request.drama3_service_url
    if request.drama3_autostart is not None:
        updates["drama3Autostart"] = request.drama3_autostart

    config = load_config(STUDIO_ROOT)
    model_selection = dict(config.get("modelSelection") or {})
    model_changed = False
    if request.model_engine is not None:
        model_selection["engine"] = request.model_engine
        model_changed = True
        if request.model_engine == "drama3":
            model = str(request.model_repo_id or request.model_checkpoint_path or model_selection.get("model") or "drama3-small").strip()
            model_selection["model"] = model
            model_selection["dramaModel"] = model
            for key in ("source", "repoId", "checkpointPath", "resolvedCheckpoint"):
                model_selection.pop(key, None)
    if request.model_source is not None and request.model_engine != "drama3":
        model_selection["source"] = request.model_source
        model_changed = True
    if request.model_repo_id is not None and request.model_engine != "drama3":
        model_selection["repoId"] = request.model_repo_id
        model_selection["resolvedCheckpoint"] = None
        model_selection.pop("checkpointPath", None)
        model_changed = True
    if request.model_checkpoint_path is not None and request.model_engine != "drama3":
        model_selection["checkpointPath"] = request.model_checkpoint_path
        model_selection["source"] = "local"
        model_selection.pop("repoId", None)
        model_changed = True
    if model_changed:
        updates["modelSelection"] = model_selection
    if updates:
        config = save_config(STUDIO_ROOT, updates)
        drama3_manager.configure(discover_drama3_config(STUDIO_ROOT, saved=config))
    return config


@app.get("/api/backend/status")
def backend_status() -> dict[str, Any]:
    return {**backend_manager.status(), "drama3": drama3_manager.status()}


@app.get("/api/drama3/status")
@app.get("/api/backend/drama3/status")
def drama3_status() -> dict[str, Any]:
    return drama3_manager.status()


@app.post("/api/backend/validate-external-path")
def validate_external_backend_path(request: ExternalBackendPathRequest) -> dict[str, Any]:
    path = Path(request.path).expanduser()
    valid = is_irodori_root(path)
    return {
        "valid": valid,
        "path": str(path.resolve()) if path.exists() else request.path,
    }


@app.post("/api/backend/apply-external-path")
def apply_external_backend_path_route(request: ExternalBackendPathRequest) -> dict[str, Any]:
    try:
        return apply_external_backend_path(STUDIO_ROOT, request.path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/backend/install")
def backend_install(request: BackendInstallRequest) -> dict[str, Any]:
    try:
        return backend_manager.install(torch_backend=request.torch_backend)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/backend/repair")
def backend_repair() -> dict[str, Any]:
    try:
        return backend_manager.repair()
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/backend/check-updates")
def backend_check_updates() -> dict[str, Any]:
    try:
        return backend_manager.check_for_updates()
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/backend/update")
def backend_update(request: BackendUpdateRequest) -> dict[str, Any]:
    try:
        return backend_manager.update(target_revision=request.target_revision)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/diagnostics")
def diagnostics() -> dict[str, Any]:
    return collect_diagnostics(
        studio_root=STUDIO_ROOT,
        irodori_root=IRODORI_ROOT,
        model_status=engine.status(),
    )


@app.post("/api/synthesis", status_code=202)
def synthesize(payload: SynthesisPayload) -> dict[str, Any]:
    if payload.operation_id and (not payload.no_ref or payload.ref_wavs or payload.ref_embed or payload.lora_adapter or payload.engine != "irodori"):
        raise HTTPException(status_code=400, detail="Operation requires profile-less Irodori synthesis")
    if payload.engine != "drama3" and not engine.status().get("loaded"):
        raise HTTPException(status_code=409, detail="モデルを先にロードしてください")
    if payload.readings and not payload.synthesis_text:
        payload.synthesis_text = apply_readings(payload.text, payload.readings)
    try:
        return engine.create_job(payload)
    except ModelOwnershipConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/jobs")
def list_jobs(limit: int = 50) -> list[dict[str, Any]]:
    return engine.list_jobs(max(1, min(limit, 200)))


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    try:
        return engine.get_job(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Job not found") from exc


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> dict[str, Any]:
    try:
        return engine.cancel_job(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Job not found") from exc


@app.post("/api/jobs/cancel-all")
def cancel_all_jobs() -> list[dict[str, Any]]:
    return engine.cancel_all()


@app.get("/api/audio/{audio_file}")
def get_audio(audio_file: str) -> FileResponse:
    path = (AUDIO_DIR / Path(audio_file).name).resolve()
    if path.parent != AUDIO_DIR.resolve() or not path.is_file():
        raise HTTPException(status_code=404, detail="Audio not found")
    return FileResponse(path, media_type="audio/wav", filename=path.name)


@app.post("/api/audio/release")
def release_audio(request: AudioReleaseRequest) -> dict[str, int]:
    return release_generated_audio(request.audio_files)


@app.get("/api/projects")
def list_projects() -> list[dict[str, Any]]:
    return project_store.list()


@app.post("/api/projects/create")
def create_project(request: ProjectSaveRequest) -> dict[str, Any]:
    try:
        with project_audio_lock:
            return project_store.create(request.name, request.project)
    except FileExistsError as exc:
        raise HTTPException(
            status_code=409, detail="同じ名前のプロジェクトがすでにあります"
        ) from exc


@app.get("/api/projects/{project_name}")
def load_project(project_name: str) -> dict[str, Any]:
    try:
        return project_store.load(project_name)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="プロジェクトが見つかりません") from exc
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=500, detail="プロジェクトを開けませんでした") from exc


@app.post("/api/projects/save")
def save_project(request: ProjectSaveRequest) -> dict[str, Any]:
    with project_audio_lock:
        try:
            previous = project_store.load(request.name)
        except KeyError:
            previous = None
        result = project_store.save(request.name, request.project)
        if previous is not None:
            released = release_generated_audio(
                project_audio_files(previous) - project_audio_files(request.project)
            )
            result.update(released)
        return result


@app.post("/api/projects/{project_name}/rename")
def rename_project(project_name: str, request: ProjectRenameRequest) -> dict[str, Any]:
    try:
        with project_audio_lock:
            return project_store.rename(project_name, request.name)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="プロジェクトが見つかりません") from exc
    except FileExistsError as exc:
        raise HTTPException(
            status_code=409, detail="同じ名前のプロジェクトがすでにあります"
        ) from exc


@app.delete("/api/projects/{project_name}")
def delete_project(project_name: str) -> dict[str, Any]:
    with project_audio_lock:
        try:
            deleted_project = project_store.delete(project_name)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="プロジェクトが見つかりません") from exc
        released = release_generated_audio(project_audio_files(deleted_project))
        return {"deleted": True, **released}


@app.get("/api/recording-datasets")
def list_recording_datasets() -> list[dict[str, Any]]:
    return recording_dataset_store.list()


@app.post("/api/recording-datasets")
def create_recording_dataset(
    request: RecordingDatasetCreateRequest,
) -> dict[str, Any]:
    try:
        return recording_dataset_store.create(request.name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/recording-datasets/{dataset_id}")
def load_recording_dataset(dataset_id: str, corpus_only: bool = False) -> dict[str, Any]:
    try:
        return recording_dataset_store.load(dataset_id, corpus_only=corpus_only)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="録音データセットが見つかりません") from exc
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=500, detail="録音データセットを開けませんでした") from exc


@app.post("/api/recording-datasets/{dataset_id}/rename")
def rename_recording_dataset(
    dataset_id: str, request: RecordingDatasetRenameRequest
) -> dict[str, Any]:
    try:
        return recording_dataset_store.rename(dataset_id, request.name)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="録音データセットが見つかりません") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/recording-datasets/{dataset_id}/recordings/{prompt_id}")
async def save_dataset_recording(
    dataset_id: str,
    prompt_id: str,
    request: Request,
    recording_metadata: str = Header(alias="X-Irodori-Recording-Metadata"),
) -> dict[str, Any]:
    try:
        wav_bytes = await request.body()
        if len(wav_bytes) > 256 * 1024 * 1024:
            raise ValueError("録音ファイルが大きすぎます")
        metadata = json.loads(base64.b64decode(recording_metadata).decode("utf-8"))
        return recording_dataset_store.save_recording(
            dataset_id, prompt_id, wav_bytes, metadata
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="録音データセットが見つかりません") from exc
    except (binascii.Error, UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/recording-datasets/{dataset_id}/audio/{prompt_id}")
def get_dataset_recording_audio(dataset_id: str, prompt_id: str) -> FileResponse:
    try:
        path = recording_dataset_store.audio_path(dataset_id, prompt_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="録音音声が見つかりません") from exc
    return FileResponse(path, media_type="audio/wav", filename=path.name)


@app.post("/api/recording-datasets/{dataset_id}/recordings/{prompt_id}/review")
def review_dataset_recording(
    dataset_id: str,
    prompt_id: str,
    request: RecordingReviewRequest,
) -> dict[str, Any]:
    try:
        return recording_dataset_store.update_recording_review(
            dataset_id,
            prompt_id,
            text=request.text,
            accepted=request.accepted,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="録音音声が見つかりません") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/recording-datasets/{dataset_id}")
def delete_recording_dataset(dataset_id: str) -> dict[str, bool]:
    try:
        if audio_import_job_manager.active_for_dataset(dataset_id):
            raise ValueError("前処理中の録音データセットは削除できません")
        recording_dataset_store.delete(dataset_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="録音データセットが見つかりません") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"deleted": True}


@app.get("/api/audio-import-jobs")
def list_audio_import_jobs() -> list[dict[str, Any]]:
    return audio_import_job_manager.list()


@app.post("/api/audio-import-jobs", status_code=202)
def create_audio_import_job(request: AudioImportJobCreateRequest) -> dict[str, Any]:
    try:
        with gpu_job_launch_lock:
            if any(
                job.get("status") in {"queued", "preparing", "training", "cancelling"}
                for job in training_job_manager.list()
            ):
                raise ValueError("学習の実行中は音声の前処理を開始できません")
            if engine.status().get("loaded"):
                engine.unload_model()
            return audio_import_job_manager.create(request)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="録音データセットが見つかりません") from exc
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/audio-import-jobs/{job_id}")
def load_audio_import_job(job_id: str) -> dict[str, Any]:
    try:
        return audio_import_job_manager.load(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="音声前処理ジョブが見つかりません") from exc


@app.post("/api/audio-import-jobs/{job_id}/cancel")
def cancel_audio_import_job(job_id: str) -> dict[str, Any]:
    try:
        return audio_import_job_manager.cancel(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="音声前処理ジョブが見つかりません") from exc


@app.post("/api/audio-import-jobs/{job_id}/resume", status_code=202)
def resume_audio_import_job(job_id: str) -> dict[str, Any]:
    try:
        with gpu_job_launch_lock:
            if training_job_manager.has_active_job():
                raise ValueError("学習が完了または停止してから音声の前処理を再開してください")
            if engine.status().get("loaded"):
                engine.unload_model()
            return audio_import_job_manager.resume(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="音声前処理ジョブが見つかりません") from exc
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.delete("/api/audio-import-jobs/{job_id}")
def delete_audio_import_job(job_id: str) -> dict[str, bool]:
    try:
        audio_import_job_manager.delete(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="音声前処理ジョブが見つかりません") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"deleted": True}


@app.get("/api/training-jobs")
def list_training_jobs() -> list[dict[str, Any]]:
    return training_job_manager.list()


@app.get("/api/trained-models")
def list_trained_models() -> list[dict[str, Any]]:
    return training_job_manager.models()


@app.post("/api/trained-models/{model_id}/rename")
def rename_trained_model(
    model_id: str, request: TrainedModelRenameRequest
) -> dict[str, Any]:
    try:
        return training_job_manager.rename_model(model_id, request.name)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="学習済みモデルが見つかりません") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.delete("/api/trained-models/{model_id}")
def delete_trained_model(model_id: str) -> dict[str, bool]:
    try:
        model = training_job_manager.model(model_id)
        model_roots = [
            Path(str(raw)).expanduser().resolve()
            for raw in (model.get("output_path"), model.get("asset_path"))
            if raw
        ]
        for profile in voice_profile_store.list():
            referenced = [profile.get("ref_embed"), profile.get("lora_adapter")]
            if any(
                raw
                and any(
                    Path(str(raw)).expanduser().resolve() == root
                    or root in Path(str(raw)).expanduser().resolve().parents
                    or Path(str(raw)).expanduser().resolve()
                    in root.parents
                    for root in model_roots
                )
                for raw in referenced
            ):
                raise ValueError(
                    f"ボイス「{profile['name']}」で使用中です。先にボイス設定を変更してください"
                )
        training_job_manager.delete_model(model_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="学習済みモデルが見つかりません") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"deleted": True}


@app.post("/api/training-jobs", status_code=202)
def create_training_job(request: TrainingJobCreateRequest) -> dict[str, Any]:
    try:
        with gpu_job_launch_lock:
            if audio_import_job_manager.has_active_job():
                raise ValueError("音声の前処理が完了してから学習を開始してください")
            dataset = recording_dataset_store.load(request.dataset_id)
            if int(dataset.get("accepted") or 0) <= 0:
                raise ValueError("採用済みの録音がないため学習を開始できません")
            training_job_manager.validate_checkpoint(request.checkpoint, request.method)
            if engine.status().get("loaded"):
                engine.unload_model()
            return training_job_manager.create(request)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="録音データセットが見つかりません") from exc
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/training-jobs/{job_id}")
def load_training_job(job_id: str) -> dict[str, Any]:
    try:
        return training_job_manager.load(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="学習ジョブが見つかりません") from exc


@app.post("/api/training-jobs/{job_id}/cancel")
def cancel_training_job(job_id: str) -> dict[str, Any]:
    try:
        return training_job_manager.cancel(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="学習ジョブが見つかりません") from exc


@app.post("/api/training-jobs/{job_id}/resume", status_code=202)
def resume_training_job(
    job_id: str, request: JobResumeRequest
) -> dict[str, Any]:
    try:
        with gpu_job_launch_lock:
            if audio_import_job_manager.has_active_job():
                raise ValueError("音声の前処理が完了してから学習を再開してください")
            job = training_job_manager.load(job_id)
            training_job_manager.validate_checkpoint(job.get("checkpoint"), job["method"])
            if engine.status().get("loaded"):
                engine.unload_model()
            return training_job_manager.resume(
                job_id, overwrite_existing=request.overwrite_existing
            )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="学習ジョブが見つかりません") from exc
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.delete("/api/training-jobs/{job_id}")
def delete_training_job(job_id: str) -> dict[str, bool]:
    try:
        training_job_manager.delete(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="学習ジョブが見つかりません") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"deleted": True}


@app.post("/api/export")
def export_project(request: ProductionExportRequest) -> FileResponse:
    try:
        zip_path = create_production_zip(
            request,
            audio_dir=AUDIO_DIR,
            export_dir=EXPORT_DIR,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return FileResponse(zip_path, media_type="application/zip", filename=zip_path.name)


@app.post("/api/dialog")
def open_dialog(request: DialogRequest) -> dict[str, list[str]]:
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        paths: tuple[str, ...] | str
        if request.kind == "lora":
            paths = filedialog.askdirectory(title="LoRAアダプターを選択")
        else:
            filetypes = {
                "checkpoint": [("Irodori checkpoint", "*.safetensors *.pt")],
                "speaker": [("Speaker embedding", "*.safetensors")],
                "reference": [("Audio", "*.wav *.flac *.mp3 *.m4a *.ogg")],
                "voice": [("Drama3 voice", "*.voice.gguf")],
                "image": [("画像 (PNG, JPEG, WebP)", "*.png *.jpg *.jpeg *.webp")],
            }[request.kind]
            if request.multiple:
                paths = filedialog.askopenfilenames(title="ファイルを選択", filetypes=filetypes)
            else:
                paths = filedialog.askopenfilename(title="ファイルを選択", filetypes=filetypes)
        root.destroy()
    except Exception as exc:
        raise HTTPException(status_code=501, detail=f"File dialog unavailable: {exc}") from exc
    if isinstance(paths, str):
        values = [paths] if paths else []
    else:
        values = list(paths)
    return {"paths": values}


CLIENT_DIR = STUDIO_ROOT / "dist" / "client"
if CLIENT_DIR.is_dir():
    app.mount("/", StaticFiles(directory=CLIENT_DIR, html=True), name="studio")


def _port_is_available(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((host, port))
        except OSError:
            return False
    return True


def _port_is_listening(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.25)
        try:
            probe.connect((host, port))
        except OSError:
            return False
    return True


def _watch_voicevox_startup(
    server: uvicorn.Server,
    server_thread: threading.Thread,
    host: str,
    port: int,
) -> None:
    while server_thread.is_alive():
        if bool(getattr(server, "started", False)) and _port_is_listening(host, port):
            voicevox_runtime["ready"] = True
            return
        time.sleep(0.05)
    voicevox_runtime["ready"] = False


def _autoload_default_model() -> None:
    config = load_config(STUDIO_ROOT)
    model_selection = config.get("modelSelection") or {}
    baseline_checkpoint = standard_checkpoint(IRODORI_ROOT)
    settings = _preferred_inference_settings()
    had_saved_preference = inference_selection_has_saved_preference(
        model_selection,
        baseline_checkpoint=baseline_checkpoint,
    )
    try:
        request = ModelLoadRequest.model_validate(settings)
        print(
            f"[studio] loading {request.checkpoint} on "
            f"{request.model_device}/{request.model_precision}"
        )
        engine.load_model(request)
        _set_model_notice(None)
        print("[studio] model ready")
    except Exception as exc:
        if not had_saved_preference:
            print(f"[studio] automatic model load failed: {exc}", file=sys.stderr)
            return
        try:
            fallback = ModelLoadRequest.model_validate(
                _hardware_inference_settings(checkpoint=baseline_checkpoint)
            )
            print(
                f"[studio] preferred model unavailable ({exc}); "
                f"falling back to {fallback.checkpoint} on "
                f"{fallback.model_device}/{fallback.model_precision}",
                file=sys.stderr,
            )
            engine.load_model(fallback)
            _set_model_notice(
                "前回のモデルを読み込めなかったため、標準モデルで起動しました。"
                "モデル設定を確認してください。"
            )
            print("[studio] fallback model ready")
        except Exception as fallback_exc:
            print(
                f"[studio] automatic model load failed: {fallback_exc}", file=sys.stderr
            )


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the local Irodori Studio API and SPA.")
    parser.add_argument("--irodori-root", default=str(IRODORI_ROOT))
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--voicevox-api", action=argparse.BooleanOptionalAction, default=True
    )
    parser.add_argument("--voicevox-host", default="127.0.0.1")
    parser.add_argument("--voicevox-port", type=int, default=50021)
    parser.add_argument(
        "--autoload-model", action=argparse.BooleanOptionalAction, default=True
    )
    parser.add_argument(
        "--cpu-health-only",
        action="store_true",
        help=(
            "Skip CUDA status probes for CPU-only readiness checks; requires "
            "--no-autoload-model and --no-voicevox-api."
        ),
    )
    parser.add_argument(
        "--access-log",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Show Uvicorn HTTP access logs (disabled by default).",
    )
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--workbench-prewarm-anime", action="store_true")
    args = parser.parse_args()
    try:
        _validate_cpu_health_only_args(
            cpu_health_only=args.cpu_health_only,
            autoload_model=args.autoload_model,
            voicevox_api=args.voicevox_api,
        )
        _validate_workbench_prewarm_args(
            enabled=args.workbench_prewarm_anime, host=args.host, no_open=args.no_open,
            autoload_model=args.autoload_model, voicevox_api=args.voicevox_api,
        )
    except ValueError as exc:
        parser.error(str(exc))
    if args.workbench_prewarm_anime:
        _workbench_prewarm_anime()
    engine.cpu_health_only = args.cpu_health_only
    voicevox_runtime.update(
        enabled=args.voicevox_api,
        ready=not args.voicevox_api,
        host=args.voicevox_host,
        port=args.voicevox_port,
    )
    if not CLIENT_DIR.is_dir():
        print("[studio] dist/client is missing. Run `npm run build` in irodori-studio.")
    url = f"http://{args.host}:{args.port}/"
    if args.voicevox_api:
        if not _port_is_available(args.voicevox_host, args.voicevox_port):
            raise SystemExit(
                f"VOICEVOX compatibility port is already in use: "
                f"{args.voicevox_host}:{args.voicevox_port}"
            )
        compatibility_app = create_voicevox_app(
            engine=engine, profile_store=voice_profile_store, port=args.voicevox_port
        )
        compatibility_server = uvicorn.Server(
            uvicorn.Config(
                compatibility_app,
                host=args.voicevox_host,
                port=args.voicevox_port,
                log_level="info",
                access_log=args.access_log,
            )
        )
        compatibility_thread = threading.Thread(
            target=compatibility_server.run,
            daemon=True,
            name="irodori-voicevox-api",
        )
        compatibility_thread.start()
        threading.Thread(
            target=_watch_voicevox_startup,
            args=(compatibility_server, compatibility_thread, args.voicevox_host, args.voicevox_port),
            daemon=True,
            name="irodori-voicevox-ready",
        ).start()
        print(
            f"[voicevox-api] http://{args.voicevox_host}:{args.voicevox_port}/ "
            f"({len(voice_profile_store.list(enabled_only=True))} published styles)"
        )
    if args.autoload_model:
        threading.Thread(target=_autoload_default_model, daemon=True).start()
    if not args.no_open and args.host in {"127.0.0.1", "localhost"}:
        threading.Timer(1.25, lambda: webbrowser.open(url)).start()
    print(f"[studio] {url}")
    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        log_level="info",
        access_log=args.access_log,
    )


if __name__ == "__main__":
    main()
