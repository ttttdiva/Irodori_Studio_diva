from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from studio_backend.backend_manager import BackendManager, environment_tools
from studio_backend.runtime_paths import is_irodori_root
from studio_backend.studio_config import load_config, resolve_checkpoint_from_selection


def build_capabilities(model_status: dict[str, Any]) -> dict[str, bool]:
    loaded = bool(model_status.get("loaded"))
    if not loaded:
        return {
            "caption": False,
            "speakerCondition": False,
            "durationPrediction": False,
            "referenceAudio": False,
            "multipleReferenceAudio": False,
            "speakerEmbedding": False,
            "lora": False,
            "emoji": True,
        }
    return {
        "caption": bool(model_status.get("use_caption_condition")),
        "speakerCondition": bool(model_status.get("use_speaker_condition")),
        "durationPrediction": bool(model_status.get("use_duration_predictor")),
        "referenceAudio": bool(model_status.get("supports_reference_audio")),
        "multipleReferenceAudio": bool(model_status.get("supports_multiple_reference_audio")),
        "speakerEmbedding": bool(model_status.get("use_speaker_condition")),
        "lora": bool(model_status.get("supports_lora")),
        "emoji": True,
    }


def collect_diagnostics(
    *,
    studio_root: Path,
    irodori_root: Path,
    model_status: dict[str, Any],
) -> dict[str, Any]:
    config = load_config(studio_root)
    backend_manager = BackendManager(studio_root)
    backend_status = backend_manager.status()
    tools = environment_tools()
    model_selection = config.get("modelSelection") or {}
    checkpoint_label = resolve_checkpoint_from_selection(model_selection) if model_selection else ""

    pytorch_version: str | None = None
    cuda_available = False
    gpu_name: str | None = None
    selected_python = backend_status.get("runtime_python")
    if isinstance(selected_python, str) and selected_python:
        venv_python: Path | None = Path(selected_python)
    elif backend_status.get("runtime_error"):
        venv_python = None
    else:
        venv_python = (
            irodori_root
            / ".venv"
            / ("Scripts" if sys.platform == "win32" else "bin")
            / ("python.exe" if sys.platform == "win32" else "python")
        )

    if venv_python is not None and venv_python.is_file():
        try:
            probe = subprocess.run(
                [
                    str(venv_python),
                    "-c",
                    "import json, torch; print(json.dumps({"
                    "'pytorch': torch.__version__, "
                    "'cuda': bool(torch.cuda.is_available()), "
                    "'gpu': torch.cuda.get_device_name(0) if torch.cuda.is_available() else None"
                    "}))",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60.0,
                check=True,
            )
            payload = json.loads(probe.stdout.strip().splitlines()[-1])
            pytorch_version = payload.get("pytorch")
            cuda_available = bool(payload.get("cuda"))
            gpu_name = payload.get("gpu")
        except Exception:
            pass

    backend_state = "ready"
    if config.get("backendMode") == "managed" and not backend_status.get("ready"):
        backend_state = "missing"
    elif not is_irodori_root(irodori_root):
        backend_state = "missing"
    elif not tools["uv"]["available"]:
        backend_state = "dependency_missing"

    model_state = "not_loaded"
    if model_status.get("load_error"):
        model_state = "load_error"
    elif model_status.get("loaded"):
        model_state = "loaded"
    elif model_status.get("loading"):
        model_state = "loading"

    return {
        "environment": {
            "git": tools["git"],
            "uv": tools["uv"],
            "python": tools["python"],
        },
        "backend": {
            "state": backend_state,
            **backend_status,
            "active_root": str(irodori_root),
            "active_root_valid": is_irodori_root(irodori_root),
        },
        "python": {
            "venv_python": str(venv_python) if venv_python is not None and venv_python.is_file() else None,
            "runtime_id": backend_status.get("runtime_id"),
            "runtime_candidate": bool(backend_status.get("runtime_candidate")),
            "runtime_error": backend_status.get("runtime_error"),
            "pytorch": pytorch_version,
            "cuda_available": cuda_available,
            "gpu_name": gpu_name,
        },
        "model": {
            "state": model_state,
            "selection": model_selection,
            "checkpoint_label": checkpoint_label,
            "status": model_status,
        },
        "capabilities": build_capabilities(model_status),
    }
