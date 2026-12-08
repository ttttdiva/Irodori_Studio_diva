from __future__ import annotations

import threading
import webbrowser
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from studio_backend.backend_manager import (
    BackendManager,
    apply_external_backend_path,
    environment_tools,
)
from studio_backend.caption_presets import create_caption_presets_router
from studio_backend.diagnostics import build_capabilities
from studio_backend.drama3_service import Drama3ServiceManager, discover_drama3_config
from studio_backend.hf_cache import apply_hugging_face_environment
from studio_backend.llm_providers import create_llm_router
from studio_backend.models import (
    BackendInstallRequest,
    BackendUpdateRequest,
    ExternalBackendPathRequest,
    StudioConfigUpdateRequest,
)
from studio_backend.runtime_paths import is_irodori_root
from studio_backend.studio_config import (
    DEFAULT_HF_REPO,
    load_config,
    save_config,
)
from studio_backend.voice_profiles import VoiceProfileStore, migrate_voice_profile_store


def create_bootstrap_app(studio_root: Path) -> FastAPI:
    """Minimal API for first-run setup before an Irodori-TTS runtime is available."""

    apply_hugging_face_environment(studio_root)
    client_dir = studio_root / "dist" / "client"
    workspace = studio_root / "workspace"
    voice_dir = workspace / "voices"
    voicevox_dir = workspace / "voicevox"
    voice_dir.mkdir(parents=True, exist_ok=True)
    migrate_voice_profile_store(voicevox_dir / "profiles.json", voice_dir / "profiles.json")

    backend_manager = BackendManager(studio_root, bootstrap_only=True)
    drama3_manager = Drama3ServiceManager(
        studio_root=studio_root,
        config=discover_drama3_config(studio_root),
    )
    voice_profile_store = VoiceProfileStore(voice_dir / "profiles.json")
    model_status: dict[str, Any] = {"loaded": False, "setup_required": True}

    app = FastAPI(title="Irodori Studio Setup API", version="0.5.0")
    app.include_router(create_llm_router(workspace))
    app.include_router(create_caption_presets_router(voice_profile_store, voice_dir / "caption-presets.json"))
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

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "ok": True,
            "service": "irodori-studio",
            "ready": True,
            "setup_required": True,
            "irodori_root": None,
            "model": model_status,
        }

    @app.get("/api/bootstrap")
    def bootstrap() -> dict[str, Any]:
        config = load_config(studio_root)
        return {
            "setup_required": True,
            "default_checkpoint": DEFAULT_HF_REPO,
            "default_hf_repo": DEFAULT_HF_REPO,
            "studio_config": config,
            "backend": backend_manager.status(),
            "devices": ["cuda", "cpu"],
            "precisions": {"cuda": ["bf16", "fp32"], "cpu": ["fp32"]},
            "default_device": "cpu",
            "assets": {
                "checkpoints": [],
                "speaker_embeddings": [],
                "reference_audio": [],
                "lora_adapters": [],
            },
            "model": model_status,
            "voice_profiles": voice_profile_store.list(),
            "drama3": drama3_manager.status(),
            "recording_datasets": [],
            "audio_import_jobs": [],
            "training_jobs": [],
            "trained_models": [],
            "training_paths": {},
            "training_requirements": {},
            "voicevox_api": {"enabled": False, "ready": True, "host": "127.0.0.1", "port": 50021},
            "irodori_root": None,
        }

    @app.get("/api/studio/config")
    def get_studio_config() -> dict[str, Any]:
        return load_config(studio_root)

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
        config = load_config(studio_root)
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
            config = save_config(studio_root, updates)
            drama3_manager.configure(discover_drama3_config(studio_root, saved=config))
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
            return apply_external_backend_path(studio_root, request.path)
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
        tools = environment_tools()
        backend_status_payload = backend_manager.status()
        return {
            "environment": tools,
            "backend": {
                "state": "missing",
                **backend_status_payload,
                "active_root": None,
                "active_root_valid": False,
            },
            "python": {
                "venv_python": None,
                "pytorch": None,
                "cuda_available": False,
                "gpu_name": None,
            },
            "model": {
                "state": "not_loaded",
                "selection": load_config(studio_root).get("modelSelection") or {},
                "checkpoint_label": DEFAULT_HF_REPO,
                "status": model_status,
            },
            "capabilities": build_capabilities(model_status),
        }

    @app.get("/api/model/status")
    def model_status_route() -> dict[str, Any]:
        return model_status

    if client_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=client_dir / "assets"), name="assets")
        index_path = client_dir / "index.html"

        @app.get("/{full_path:path}")
        def spa(full_path: str) -> FileResponse:
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404)
            return FileResponse(index_path)

    return app


def run_bootstrap_server(
    studio_root: Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
    access_log: bool = False,
) -> None:
    app = create_bootstrap_app(studio_root)
    url = f"http://{host}:{port}/"
    if open_browser and host in {"127.0.0.1", "localhost"}:
        threading.Timer(1.25, lambda: webbrowser.open(url)).start()
    print("[studio] Setup mode — install Irodori-TTS backend from Settings, then restart Studio.")
    print(f"[studio] {url}")
    uvicorn.run(app, host=host, port=port, log_level="info", access_log=access_log)
