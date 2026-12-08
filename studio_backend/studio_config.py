from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from studio_backend.drama3_service import DEFAULT_DRAMA3_SERVICE_URL
from studio_backend.torch_profiles import validate_torch_backend_profile

DEFAULT_HF_REPO = "Aratako/Irodori-TTS-v4.1-Small"
BackendMode = Literal["managed", "external"]


def _default_model_selection() -> dict[str, Any]:
    return {
        "engine": "irodori",
        "source": "huggingface",
        "repoId": DEFAULT_HF_REPO,
        "resolvedCheckpoint": None,
        "revision": None,
        "modelDevice": None,
        "modelPrecision": None,
        "codecDevice": None,
        "codecPrecision": None,
    }


def default_config() -> dict[str, Any]:
    return {
        "schemaVersion": 2,
        "backendMode": "external",
        "irodoriTtsPath": "",
        "huggingFaceHomePath": "",
        "torchBackend": "cu128",
        "modelSelection": _default_model_selection(),
        "testedBackendRevision": "89f9d8fbd4d51ea019867ee1197725ede1df13c5",
        "drama3RuntimePath": "",
        "drama3ServicePath": "",
        "drama3ServiceUrl": DEFAULT_DRAMA3_SERVICE_URL,
        "drama3Autostart": True,
    }


def config_path(studio_root: Path) -> Path:
    return studio_root / ".studio" / "config.json"


def load_config(studio_root: Path) -> dict[str, Any]:
    path = config_path(studio_root)
    data = default_config()
    if not path.is_file():
        return data
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return data
    if not isinstance(stored, dict):
        return data

    if stored.get("checkpointPath") and not stored.get("modelSelection"):
        checkpoint = str(stored["checkpointPath"]).strip()
        if checkpoint and "/" in checkpoint and not checkpoint.endswith((".pt", ".safetensors")):
            data["modelSelection"] = {
                "source": "huggingface",
                "repoId": checkpoint,
                "resolvedCheckpoint": None,
                "revision": None,
            }
        elif checkpoint:
            data["modelSelection"] = {
                "source": "local",
                "checkpointPath": checkpoint,
            }

    for key, value in stored.items():
        if key == "checkpointPath":
            continue
        data[key] = value

    model_selection = data.get("modelSelection")
    if not isinstance(model_selection, dict):
        data["modelSelection"] = _default_model_selection()
    else:
        data["modelSelection"] = {
            **_default_model_selection(),
            **model_selection,
        }
        if data["modelSelection"].get("engine") == "drama3":
            for key in ("source", "repoId", "checkpointPath", "resolvedCheckpoint"):
                data["modelSelection"].pop(key, None)
    data.setdefault("schemaVersion", 2)
    data.setdefault("backendMode", "external")
    data.setdefault("torchBackend", "cu128")
    return data


def delete_config_keys(studio_root: Path, keys: list[str]) -> dict[str, Any]:
    current = load_config(studio_root)
    for key in keys:
        current.pop(key, None)
    path = config_path(studio_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    return current


MANAGED_PENDING_CONFIG_KEYS = ["pendingBackendOperation", "inProgressBackendOperation"]


def cancel_managed_pending_operations(studio_root: Path) -> None:
    delete_config_keys(studio_root, MANAGED_PENDING_CONFIG_KEYS)


def save_config(studio_root: Path, updates: dict[str, Any]) -> dict[str, Any]:
    current = load_config(studio_root)
    for key, value in updates.items():
        if value is None and key in current:
            continue
        if key == "torchBackend" and value is not None:
            current[key] = validate_torch_backend_profile(str(value))
            continue
        current[key] = value
    if updates.get("backendMode") == "external":
        for key in MANAGED_PENDING_CONFIG_KEYS:
            current.pop(key, None)
        current["backendRecoveryMode"] = False
    path = config_path(studio_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    return current


def model_load_settings_from_selection(
    model_selection: dict[str, Any],
    *,
    default_checkpoint: str,
    default_device: str,
    default_precision: str,
) -> dict[str, Any]:
    if str(model_selection.get("engine") or "irodori") == "drama3":
        model = str(model_selection.get("model") or model_selection.get("dramaModel") or "drama3-small").strip()
        return {"engine": "drama3", "model": model, "checkpoint": model}
    device = model_selection.get("modelDevice") or default_device
    precision = model_selection.get("modelPrecision") or default_precision
    codec_device = model_selection.get("codecDevice") or device
    codec_precision = model_selection.get("codecPrecision") or precision
    try:
        checkpoint = resolve_checkpoint_from_selection(model_selection)
    except ValueError:
        checkpoint = default_checkpoint
    return {
        "checkpoint": checkpoint,
        "model_device": device,
        "model_precision": precision,
        "codec_device": codec_device,
        "codec_precision": codec_precision,
    }


def persist_model_load_selection(
    model_selection: dict[str, Any],
    request: dict[str, Any],
    *,
    resolved_checkpoint: str | None = None,
) -> dict[str, Any]:
    checkpoint_raw = str(request.get("checkpoint") or "").strip()
    updated = dict(model_selection)
    if str(request.get("engine") or "irodori") == "drama3":
        model = str(request.get("model") or checkpoint_raw).strip()
        updated.update({"engine": "drama3", "model": model, "dramaModel": model})
        for key in ("repoId", "checkpointPath", "resolvedCheckpoint"):
            updated.pop(key, None)
        return updated
    updated["engine"] = "irodori"
    if checkpoint_raw.endswith((".pt", ".safetensors")) or (
        checkpoint_raw and "/" not in checkpoint_raw.replace("\\", "/")
    ):
        updated["source"] = "local"
        updated["checkpointPath"] = checkpoint_raw
        updated.pop("repoId", None)
    else:
        updated["source"] = "huggingface"
        updated["repoId"] = checkpoint_raw
        updated.pop("checkpointPath", None)
    if resolved_checkpoint:
        updated["resolvedCheckpoint"] = resolved_checkpoint
    updated["modelDevice"] = request.get("model_device")
    updated["modelPrecision"] = request.get("model_precision")
    updated["codecDevice"] = request.get("codec_device")
    updated["codecPrecision"] = request.get("codec_precision")
    return updated


def resolve_checkpoint_from_selection(model_selection: dict[str, Any]) -> str:
    source = model_selection.get("source")
    if source == "local":
        path = str(model_selection.get("checkpointPath") or "").strip()
        if not path:
            raise ValueError("ローカルチェックポイントパスが未設定です")
        return path
    repo_id = str(model_selection.get("repoId") or DEFAULT_HF_REPO).strip()
    if not repo_id:
        raise ValueError("Hugging Face リポジトリ ID が未設定です")
    return repo_id


def inference_settings_from_selection(model_selection: dict[str, Any]) -> dict[str, Any] | None:
    if str(model_selection.get("engine") or "irodori") == "drama3":
        model = str(model_selection.get("model") or model_selection.get("dramaModel") or "").strip()
        if not model:
            return None
        return {"engine": "drama3", "model": model, "checkpoint": model}
    try:
        checkpoint = resolve_checkpoint_from_selection(model_selection)
    except ValueError:
        return None
    settings: dict[str, Any] = {"checkpoint": checkpoint}
    field_map = {
        "modelDevice": "model_device",
        "modelPrecision": "model_precision",
        "codecDevice": "codec_device",
        "codecPrecision": "codec_precision",
    }
    for selection_key, request_key in field_map.items():
        value = model_selection.get(selection_key)
        if value is not None:
            settings[request_key] = value
    return settings


def merge_inference_with_defaults(
    default_settings: dict[str, Any],
    model_selection: dict[str, Any],
) -> dict[str, Any]:
    """Overlay saved modelSelection onto hardware-derived defaults.

    Partial saved state (checkpoint only, null runtime fields) must not let
    ModelLoadRequest schema defaults inject cuda/bf16 over CPU-safe defaults.
    """
    merged = dict(default_settings)
    saved = inference_settings_from_selection(model_selection)
    if saved:
        for key, value in saved.items():
            if value is not None:
                merged[key] = value
    return merged


def inference_selection_has_saved_preference(
    model_selection: dict[str, Any],
    *,
    baseline_checkpoint: str,
) -> bool:
    """Return whether modelSelection differs from the canonical baseline.

    ``baseline_checkpoint`` must not be derived from saved config (use
    ``standard_checkpoint(irodori_root)`` or equivalent).
    """
    saved = inference_settings_from_selection(model_selection)
    if saved is None:
        return False
    if saved.get("checkpoint") != baseline_checkpoint:
        return True
    return any(
        model_selection.get(key) is not None
        for key in ("modelDevice", "modelPrecision", "codecDevice", "codecPrecision")
    )


def merge_inference_into_selection(
    model_selection: dict[str, Any],
    load_request: dict[str, Any],
) -> dict[str, Any]:
    merged = {**_default_model_selection(), **model_selection}
    if str(load_request.get("engine") or "irodori") == "drama3":
        model = str(load_request.get("model") or load_request.get("checkpoint") or "").strip()
        merged.update({"engine": "drama3", "model": model, "dramaModel": model})
        for key in ("repoId", "checkpointPath", "resolvedCheckpoint"):
            merged.pop(key, None)
        return merged
    merged["engine"] = "irodori"
    checkpoint = str(load_request.get("checkpoint") or "").strip()
    if checkpoint.endswith((".pt", ".safetensors")):
        merged["source"] = "local"
        merged["checkpointPath"] = checkpoint
    elif checkpoint:
        merged["source"] = "huggingface"
        merged["repoId"] = checkpoint
        merged.pop("checkpointPath", None)
    merged["modelDevice"] = load_request.get("model_device")
    merged["modelPrecision"] = load_request.get("model_precision")
    merged["codecDevice"] = load_request.get("codec_device")
    merged["codecPrecision"] = load_request.get("codec_precision")
    return merged
