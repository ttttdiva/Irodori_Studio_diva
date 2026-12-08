from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from studio_backend.app_paths import managed_backend_root
from studio_backend.managed_runtime import (
    BackendPythonSelection,
    ManagedRuntimeActivationSnapshot,
    begin_managed_runtime_transition,
    managed_runtime_transition_lock,
    restore_managed_runtime_activation,
    rollback_managed_candidate,
    select_backend_python,
    select_managed_python,
)
from studio_backend.runtime_paths import is_irodori_root
from studio_backend.studio_config import (
    MANAGED_PENDING_CONFIG_KEYS,
    BackendMode,
    cancel_managed_pending_operations,
    config_path,
    delete_config_keys,
    load_config,
    save_config,
)
from studio_backend.time_utils import utc_now
from studio_backend.torch_profiles import supported_torch_backends, validate_torch_backend_profile

BACKEND_REPO_URL = "https://github.com/Aratako/Irodori-TTS.git"
BACKEND_REPO_ID = "Aratako/Irodori-TTS"
# Lower bounds, not pins: `uv sync --upgrade-package` keeps the project's own constraints and
# does not ask for a fixed old version. No monotonic-version guarantee is made (upstream upper
# bounds or distribution availability may change). Keep in sync with start-studio.ps1.
MANAGED_UV_SECURITY_FLOORS = ("certifi>=2026.10.19", "Brotli>=1.2.1")
_backend_operation_lock = threading.RLock()
_BACKEND_OPERATION_CONFIG_KEYS = (
    "backendMode",
    "irodoriTtsPath",
    "torchBackend",
    "installedBackendRevision",
    "availableBackendRevision",
    "backendRecoveryMode",
)


@dataclass
class ToolStatus:
    name: str
    available: bool
    path: str | None = None
    version: str | None = None
    detail: str | None = None


@dataclass(frozen=True)
class _ManagedOperationSnapshot:
    revision: str | None
    previous_profile: str
    operation_profile: str
    config_values: dict[str, Any]
    activation: ManagedRuntimeActivationSnapshot


class ManagedBackendOperationError(RuntimeError):
    def __init__(self, message: str, *, rollback_succeeded: bool) -> None:
        super().__init__(message)
        self.rollback_succeeded = rollback_succeeded


def _find_executable(name: str) -> str | None:
    return shutil.which(name)


def _run(
    command: list[str],
    *,
    cwd: Path | None = None,
    timeout: float = 3600.0,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=str(cwd) if cwd else None,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=env,
    )


def probe_tool(name: str) -> ToolStatus:
    path = _find_executable(name)
    if not path:
        return ToolStatus(name=name, available=False, detail=f"{name} が見つかりません")
    version: str | None = None
    try:
        if name == "git":
            version = _run([path, "--version"], timeout=30.0).stdout.strip().splitlines()[0]
        elif name == "uv":
            version = _run([path, "--version"], timeout=30.0).stdout.strip()
        elif name == "python":
            version = _run([path, "--version"], timeout=30.0).stdout.strip()
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as exc:
        return ToolStatus(name=name, available=True, path=path, detail=str(exc))
    return ToolStatus(name=name, available=True, path=path, version=version)


def environment_tools() -> dict[str, dict[str, Any]]:
    tools = {tool.name: tool for tool in (probe_tool("git"), probe_tool("uv"), probe_tool("python"))}
    return {
        key: {
            "available": item.available,
            "path": item.path,
            "version": item.version,
            "detail": item.detail,
        }
        for key, item in tools.items()
    }


def _git_revision(backend_root: Path) -> str | None:
    git = _find_executable("git")
    if not git or not (backend_root / ".git").exists():
        return None
    try:
        return _run([git, "rev-parse", "HEAD"], cwd=backend_root, timeout=30.0).stdout.strip()
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        return None


def _git_fetch_latest_revision(backend_root: Path) -> str | None:
    git = _find_executable("git")
    if not git or not (backend_root / ".git").exists():
        return None
    try:
        _run([git, "fetch", "origin", "main"], cwd=backend_root, timeout=300.0)
        return _run(
            [git, "rev-parse", "origin/main"],
            cwd=backend_root,
            timeout=30.0,
        ).stdout.strip()
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        return None


def _is_git_sha(value: str) -> bool:
    candidate = value.strip().lower()
    return len(candidate) >= 7 and all(character in "0123456789abcdef" for character in candidate)


def _resolve_update_revision(managed_root: Path, explicit: str | None) -> str:
    if explicit and str(explicit).strip():
        revision = str(explicit).strip()
        if not _is_git_sha(revision):
            raise ValueError(f"Update は Git SHA のみ指定できます: {revision}")
        return revision
    latest = _git_fetch_latest_revision(managed_root)
    if not latest or not _is_git_sha(latest):
        raise RuntimeError("最新バックエンド revision (SHA) を取得できませんでした。")
    return latest


def _rollback_managed_git_checkout(managed_root: Path, revision: str) -> bool:
    git = _find_executable("git")
    if not git or not revision or not (managed_root / ".git").exists():
        return False
    try:
        _run([git, "checkout", revision], cwd=managed_root, timeout=120.0)
        return _git_revision(managed_root) == revision
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError, RuntimeError):
        return False


def _managed_uv_sync_command(uv: str, backend_profile: str, managed_root: Path | None = None) -> list[str]:
    command = [uv, "sync"]
    if managed_root is not None:
        command += ["--project", str(managed_root.resolve())]
    command += ["--extra", backend_profile]
    for requirement in MANAGED_UV_SECURITY_FLOORS:
        command += ["--upgrade-package", requirement]
    return command


def _managed_legacy_venv_path(managed_root: Path) -> Path:
    """Resolve `.venv` and reject symlink/junction escapes outside the checkout."""

    checkout = managed_root.resolve(strict=True)
    environment = managed_root / ".venv"
    try:
        resolved = environment.resolve(strict=False)
        resolved.relative_to(checkout)
    except (OSError, ValueError) as exc:
        raise RuntimeError(
            f"Managed legacy .venv resolves outside the checkout; refusing uv sync: {environment}"
        ) from exc
    return resolved


def _run_managed_uv_sync(uv: str, managed_root: Path, backend_profile: str) -> None:
    """Pin uv's write target to the checkout's legacy .venv for every sync."""

    legacy_environment = _managed_legacy_venv_path(managed_root)
    environment = os.environ.copy()
    environment["UV_PROJECT_ENVIRONMENT"] = str(legacy_environment)
    _run(
        _managed_uv_sync_command(uv, backend_profile, managed_root),
        cwd=managed_root,
        timeout=7200.0,
        env=environment,
    )


def _managed_venv_python(
    managed_root: Path,
    *,
    studio_root: Path | None = None,
    backend_profile: str = "cu128",
    backend_revision: str | None = None,
) -> Path:
    if studio_root is None:
        python = managed_root / ".venv" / "Scripts" / "python.exe"
        if sys.platform != "win32":
            python = managed_root / ".venv" / "bin" / "python"
        return python
    return select_managed_python(
        managed_root,
        profile=backend_profile,
        backend_revision=backend_revision,
    ).python


def _verify_managed_runtime_import(
    managed_root: Path,
    *,
    studio_root: Path | None = None,
    backend_profile: str = "cu128",
    backend_revision: str | None = None,
) -> bool:
    try:
        python = _managed_venv_python(
            managed_root,
            studio_root=studio_root,
            backend_profile=backend_profile,
            backend_revision=backend_revision,
        )
    except RuntimeError:
        return False
    if not python.is_file():
        return False
    try:
        _run(
            [str(python), "-c", "import irodori_tts.inference_runtime"],
            cwd=managed_root,
            timeout=120.0,
        )
        return True
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError, RuntimeError):
        return False


def _begin_managed_operation(
    studio_root: Path,
    managed_root: Path,
    profile: str,
) -> _ManagedOperationSnapshot:
    config = load_config(studio_root)
    if config.get("backendMode") != "managed":
        raise RuntimeError("Managed runtime transitions are unavailable in External mode.")
    revision = _git_revision(managed_root)
    activation = begin_managed_runtime_transition(
        managed_root,
        profile=str(config.get("torchBackend") or "cu128"),
        backend_revision=revision,
    )
    return _ManagedOperationSnapshot(
        revision=revision,
        previous_profile=str(config.get("torchBackend") or "cu128"),
        operation_profile=profile,
        config_values={key: config[key] for key in _BACKEND_OPERATION_CONFIG_KEYS if key in config},
        activation=activation,
    )


def _restore_managed_operation_config(
    studio_root: Path,
    snapshot: _ManagedOperationSnapshot,
    *,
    recovery_mode: bool,
) -> None:
    """Atomically merge the pre-operation backend settings and recovery state."""

    current = load_config(studio_root)
    for key in _BACKEND_OPERATION_CONFIG_KEYS:
        current.pop(key, None)
    current.update(snapshot.config_values)
    current["backendRecoveryMode"] = recovery_mode
    path = config_path(studio_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(current, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _sync_and_verify_managed_runtime(managed_root: Path, profile: str, revision: str) -> bool:
    if _git_revision(managed_root) != revision or profile not in {"cpu", "cu128", "xpu", "rocm"}:
        return False
    uv = _find_executable("uv")
    if not uv:
        return False
    try:
        _run_managed_uv_sync(uv, managed_root, profile)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError, RuntimeError):
        return False
    return is_irodori_root(managed_root) and _verify_managed_runtime_import(
        managed_root,
        studio_root=None,
        backend_profile=profile,
        backend_revision=revision,
    )


def _finish_managed_operation(
    snapshot: _ManagedOperationSnapshot,
    *,
    result_revision: str | None,
    result_profile: str,
) -> bool:
    if not snapshot.activation.marker_bytes:
        return False
    restored = restore_managed_runtime_activation(
        snapshot.activation,
        profile=result_profile,
        backend_revision=result_revision,
    )
    if not restored:
        raise RuntimeError("The prior active candidate failed post-operation validation and was not restored.")
    return True


def _rollback_failed_managed_operation(
    studio_root: Path,
    managed_root: Path,
    snapshot: _ManagedOperationSnapshot,
) -> bool:
    if not snapshot.revision:
        _restore_managed_operation_config(studio_root, snapshot, recovery_mode=True)
        return False
    checkout_ok = _rollback_managed_git_checkout(managed_root, snapshot.revision)
    runtime_ok = checkout_ok and _sync_and_verify_managed_runtime(
        managed_root,
        snapshot.previous_profile,
        snapshot.revision,
    )
    if not runtime_ok:
        _restore_managed_operation_config(studio_root, snapshot, recovery_mode=True)
        return False
    _restore_managed_operation_config(studio_root, snapshot, recovery_mode=False)
    restored = restore_managed_runtime_activation(
        snapshot.activation,
        profile=snapshot.previous_profile,
        backend_revision=snapshot.revision,
    )
    if snapshot.activation.marker_bytes and not restored:
        _restore_managed_operation_config(studio_root, snapshot, recovery_mode=True)
        return False
    return True


def _rollback_managed_environment_legacy_locked(
    studio_root: Path,
    managed_root: Path,
    revision: str,
    *,
    torch_backend: str | None = None,
) -> bool:
    config = load_config(studio_root)
    if config.get("backendMode") != "managed":
        return False
    try:
        _managed_legacy_venv_path(managed_root)
    except RuntimeError:
        return False
    backend_profile = torch_backend or str(config.get("torchBackend") or "cu128")
    try:
        snapshot = _begin_managed_operation(studio_root, managed_root, backend_profile)
    except RuntimeError:
        return False
    requested_ok = _rollback_managed_git_checkout(managed_root, revision) and _sync_and_verify_managed_runtime(
        managed_root,
        backend_profile,
        revision,
    )
    if requested_ok:
        save_config(
            studio_root,
            {
                "installedBackendRevision": revision,
                "backendRecoveryMode": False,
            },
        )
        try:
            _finish_managed_operation(
                snapshot,
                result_revision=revision,
                result_profile=backend_profile,
            )
        except RuntimeError:
            _restore_managed_operation_config(studio_root, snapshot, recovery_mode=True)
            return False
        return True

    rollback_ok = bool(snapshot.revision) and _rollback_managed_git_checkout(managed_root, snapshot.revision or "")
    if rollback_ok:
        rollback_ok = _sync_and_verify_managed_runtime(
            managed_root,
            snapshot.previous_profile,
            snapshot.revision or "",
        )
    if rollback_ok:
        _restore_managed_operation_config(studio_root, snapshot, recovery_mode=False)
        restored = restore_managed_runtime_activation(
            snapshot.activation,
            profile=snapshot.previous_profile,
            backend_revision=snapshot.revision,
        )
        if snapshot.activation.marker_bytes and not restored:
            _restore_managed_operation_config(studio_root, snapshot, recovery_mode=True)
            return False
    else:
        _restore_managed_operation_config(studio_root, snapshot, recovery_mode=True)
    return False


def _rollback_managed_environment(
    studio_root: Path,
    managed_root: Path,
    revision: str,
    *,
    torch_backend: str | None = None,
) -> bool:
    config = load_config(studio_root)
    if config.get("backendMode") != "managed":
        return False
    backend_profile = torch_backend or str(config.get("torchBackend") or "cu128")
    with _backend_operation_lock, managed_runtime_transition_lock(backend_mode="managed"):
        config = load_config(studio_root)
        if config.get("backendMode") != "managed":
            return False
        backend_profile = torch_backend or str(config.get("torchBackend") or "cu128")
        current_revision = _git_revision(managed_root)
        try:
            selection = select_managed_python(
                managed_root,
                profile=str(config.get("torchBackend") or "cu128"),
                backend_revision=current_revision,
            )
        except RuntimeError:
            return False
        if selection.candidate:
            if backend_profile != str(config.get("torchBackend") or "cu128") or revision != current_revision:
                return False
            try:
                rollback_managed_candidate(
                    managed_root,
                    profile=backend_profile,
                    backend_revision=current_revision or "",
                )
                return True
            except RuntimeError:
                return False
        return _rollback_managed_environment_legacy_locked(
            studio_root,
            managed_root,
            revision,
            torch_backend=backend_profile,
        )


def _record_last_backend_operation(
    studio_root: Path,
    *,
    state: Literal["succeeded", "failed"],
    operation: str,
    error: str | None = None,
    rollback_succeeded: bool | None = None,
) -> None:
    payload: dict[str, Any] = {
        "state": state,
        "operation": operation,
        "timestamp": utc_now(),
    }
    if error is not None:
        payload["error"] = error
    if rollback_succeeded is not None:
        payload["rollbackSucceeded"] = rollback_succeeded
    save_config(studio_root, {"lastBackendOperation": payload})
    delete_config_keys(studio_root, ["lastBackendOperationError"])


def _apply_pending_backend_operation_locked(studio_root: Path) -> dict[str, Any] | None:
    """Run a deferred managed-backend repair/update recorded while Studio was running."""

    config = load_config(studio_root)
    if config.get("backendMode") != "managed":
        return None

    in_progress = config.get("inProgressBackendOperation")
    if isinstance(in_progress, dict):
        cancel_managed_pending_operations(studio_root)
        _record_last_backend_operation(
            studio_root,
            state="failed",
            operation=str(in_progress.get("operation") or "unknown"),
            error="前回のバックエンド操作が中断されました。",
            rollback_succeeded=False,
        )
        save_config(studio_root, {"backendRecoveryMode": True})
        return {
            "failed": True,
            "message": "中断されたバックエンド操作をクリアしました。Setup モードから修復できます。",
            "timestamp": utc_now(),
        }

    pending = config.get("pendingBackendOperation")
    if not isinstance(pending, dict):
        return None
    operation = str(pending.get("operation") or "").strip()
    if operation not in {"update", "repair"}:
        cancel_managed_pending_operations(studio_root)
        return None

    manager = BackendManager(studio_root, bootstrap_only=True)
    pending_profile = str(pending.get("torchBackend") or config.get("torchBackend") or "cu128")
    pending_revision = str(pending.get("targetRevision") or "").strip() or None
    try:
        candidate_noop = manager._candidate_operation_noop(
            operation,
            profile=pending_profile,
            target_revision=(
                pending_revision
                or (str(config.get("availableBackendRevision") or "") or None if operation == "update" else None)
            ),
        )
    except RuntimeError as exc:
        delete_config_keys(studio_root, MANAGED_PENDING_CONFIG_KEYS)
        _record_last_backend_operation(
            studio_root,
            state="failed",
            operation=operation,
            error=str(exc),
            rollback_succeeded=True,
        )
        save_config(studio_root, {"backendRecoveryMode": False})
        return {
            "failed": True,
            "deferred": False,
            "pending": False,
            "rollback_succeeded": True,
            "operation": operation,
            "recovery_required": False,
            "message": "Active managed candidate cannot accept this operation. The pending operation was cleared without changing the backend or runtime.",
            "error": str(exc),
            "timestamp": utc_now(),
        }
    if candidate_noop is not None:
        delete_config_keys(studio_root, MANAGED_PENDING_CONFIG_KEYS)
        _record_last_backend_operation(studio_root, state="succeeded", operation=operation)
        save_config(studio_root, {"backendRecoveryMode": False})
        return {
            **candidate_noop,
            "deferred": False,
            "pending": False,
            "message": "The active candidate already matches this operation; no checkout or environment files were changed.",
        }

    in_progress_payload: dict[str, Any] = {
        **pending,
        "state": "in_progress",
        "startedAt": utc_now(),
    }
    save_config(studio_root, {"inProgressBackendOperation": in_progress_payload})
    delete_config_keys(studio_root, ["pendingBackendOperation"])

    previous_revision = _git_revision(manager.managed_root)
    rollback_revision = (
        str(pending.get("targetRevision") or "").strip()
        if operation == "repair"
        else previous_revision
    )
    if operation == "repair":
        installed = str(load_config(studio_root).get("installedBackendRevision") or "").strip()
        if installed:
            rollback_revision = installed
    if not rollback_revision:
        rollback_revision = previous_revision

    try:
        manager._require_managed_mode()
        if operation == "repair":
            result = manager.repair(inline=True)
        else:
            revision = str(pending.get("targetRevision") or "").strip()
            if revision:
                revision = _resolve_update_revision(manager.managed_root, revision)
            else:
                revision = _resolve_update_revision(manager.managed_root, None)
            result = manager.update(target_revision=revision, inline=True)
        delete_config_keys(studio_root, MANAGED_PENDING_CONFIG_KEYS)
        _record_last_backend_operation(studio_root, state="succeeded", operation=operation)
        save_config(studio_root, {"backendRecoveryMode": False})
        return result
    except Exception as exc:
        rollback_ok = exc.rollback_succeeded if isinstance(exc, ManagedBackendOperationError) else False
        if rollback_revision and not isinstance(exc, ManagedBackendOperationError):
            torch_backend = str(pending.get("torchBackend") or "").strip() or None
            rollback_ok = _rollback_managed_environment(
                studio_root,
                manager.managed_root,
                rollback_revision,
                torch_backend=torch_backend,
            )
        delete_config_keys(studio_root, MANAGED_PENDING_CONFIG_KEYS)
        _record_last_backend_operation(
            studio_root,
            state="failed",
            operation=operation,
            error=str(exc),
            rollback_succeeded=rollback_ok,
        )
        updates: dict[str, Any] = {}
        if not rollback_ok:
            updates["backendRecoveryMode"] = True
        save_config(studio_root, updates)
        return {
            "failed": True,
            "deferred": False,
            "pending": False,
            "operation": operation,
            "rollback_succeeded": rollback_ok,
            "recovery_required": not rollback_ok,
            "message": (
                "保留中のバックエンド操作に失敗しました。前回の環境で Studio を起動します。"
                f" ({exc})"
            ),
            "error": str(exc),
            "timestamp": utc_now(),
        }


def apply_pending_backend_operation(studio_root: Path) -> dict[str, Any] | None:
    config = load_config(studio_root)
    if config.get("backendMode") != "managed":
        return None
    with _backend_operation_lock, managed_runtime_transition_lock(backend_mode="managed"):
        if load_config(studio_root).get("backendMode") != "managed":
            return None
        return _apply_pending_backend_operation_locked(studio_root)


def apply_external_backend_path(studio_root: Path, path: str) -> dict[str, Any]:
    expanded = Path(path.strip()).expanduser()
    if not is_irodori_root(expanded):
        raise ValueError(f"Irodori-TTS として認識できません: {path}")
    resolved = str(expanded.resolve())
    # Serialize this explicit mode switch with Managed checkout operations even if
    # the current mode is External. The lock does not inspect or modify the marker
    # or the external checkout.
    with _backend_operation_lock, managed_runtime_transition_lock(backend_mode="managed"):
        save_config(studio_root, {"backendMode": "external", "irodoriTtsPath": resolved})
    return {
        "valid": True,
        "applied": True,
        "path": resolved,
        "message": "External backend パスを保存しました。Studio を再起動してください。",
        "timestamp": utc_now(),
    }


class BackendManager:
    def __init__(self, studio_root: Path, *, bootstrap_only: bool = False) -> None:
        self.studio_root = studio_root
        self.managed_root = managed_backend_root()
        self.bootstrap_only = bootstrap_only

    def _require_managed_mode(self) -> None:
        mode = load_config(self.studio_root).get("backendMode", "external")
        if mode != "managed":
            raise RuntimeError(
                "Managed backend の Install / Update / Repair は backendMode=managed のときのみ利用できます。"
            )

    def _repair_target_revision(self) -> str:
        config = load_config(self.studio_root)
        installed = str(config.get("installedBackendRevision") or "").strip()
        if installed:
            return installed
        current = _git_revision(self.managed_root)
        if current:
            return current
        return self._target_revision()

    def _defer_runtime_operation(
        self,
        operation: Literal["update", "repair"],
        *,
        target_revision: str | None = None,
        torch_backend: str | None = None,
    ) -> dict[str, Any]:
        config = load_config(self.studio_root)
        pending: dict[str, Any] = {
            "operation": operation,
            "targetRevision": target_revision,
            "torchBackend": torch_backend or config.get("torchBackend", "cu128"),
            "createdAt": utc_now(),
        }
        save_config(self.studio_root, {"pendingBackendOperation": pending})
        label = "更新" if operation == "update" else "修復"
        return {
            "deferred": True,
            "pending": True,
            "operation": operation,
            "message": (
                f"バックエンド{label}を予約しました。Studio を終了して再起動すると適用されます。"
            ),
            "timestamp": utc_now(),
        }

    def _should_defer_managed_operation(self) -> bool:
        return not self.bootstrap_only and load_config(self.studio_root).get("backendMode") == "managed"

    def _candidate_operation_noop(
        self,
        operation: str,
        *,
        profile: str,
        target_revision: str | None,
    ) -> dict[str, Any] | None:
        config = load_config(self.studio_root)
        configured_profile = str(config.get("torchBackend", "cu128"))
        current_revision = _git_revision(self.managed_root)
        selection = select_backend_python(
            "managed",
            self.managed_root,
            profile=configured_profile,
            backend_revision=current_revision,
        )
        if not selection.candidate:
            return None
        if profile != configured_profile:
            raise RuntimeError("The active managed candidate profile differs; roll it back before changing profiles.")
        if target_revision is None and operation in {"install", "repair"}:
            target_revision = str(config.get("installedBackendRevision") or current_revision or "") or None
        if not current_revision or target_revision != current_revision:
            raise RuntimeError(
                f"The active managed candidate cannot run {operation} for a different or unknown backend revision. "
                "Roll it back explicitly before changing the checkout."
            )
        return {
            "installed": True,
            "ready": True,
            "revision": current_revision,
            "runtime_id": selection.runtime_id,
            "runtime_candidate": True,
            "no_op": True,
            "operation": operation,
            "message": "Validated managed candidate is already active at this revision/profile; no files were changed.",
            "timestamp": utc_now(),
        }

    def _target_revision(self) -> str:
        config = load_config(self.studio_root)
        revision = str(config.get("testedBackendRevision") or "").strip()
        if revision:
            return revision
        latest = _git_fetch_latest_revision(self.managed_root)
        return latest or "main"

    def status(self) -> dict[str, Any]:
        config = load_config(self.studio_root)
        mode = config.get("backendMode", "external")
        installed = is_irodori_root(self.managed_root)
        external_path = str(config.get("irodoriTtsPath") or "").strip()
        external_valid = bool(external_path) and is_irodori_root(Path(external_path))
        current_revision = _git_revision(self.managed_root) if installed else None
        backend_profile = str(config.get("torchBackend", "cu128"))
        runtime_selection: BackendPythonSelection | None = None
        runtime_error: str | None = None
        runtime_root = self.managed_root if mode == "managed" else Path(external_path) if external_path else self.managed_root
        try:
            runtime_selection = select_backend_python(
                str(mode),
                runtime_root,
                profile=backend_profile,
                backend_revision=current_revision if mode == "managed" else None,
            )
        except RuntimeError as exc:
            runtime_error = str(exc)
        active_ready = bool(
            runtime_selection
            and runtime_selection.python.is_file()
            and ((mode == "managed" and installed) or (mode == "external" and external_valid))
        )
        return {
            "mode": mode,
            "managed_path": str(self.managed_root),
            "external_path": external_path,
            "external_path_valid": external_valid,
            "repository": BACKEND_REPO_ID,
            "installed": installed if mode == "managed" else external_valid,
            "ready": active_ready,
            "runtime_id": runtime_selection.runtime_id if runtime_selection else None,
            "runtime_python": str(runtime_selection.python) if runtime_selection else None,
            "runtime_candidate": runtime_selection.candidate if runtime_selection else False,
            "runtime_error": runtime_error,
            "current_revision": current_revision if mode == "managed" else None,
            "latest_revision": config.get("availableBackendRevision"),
            "installed_revision": config.get("installedBackendRevision"),
            "tested_revision": config.get("testedBackendRevision"),
            "torch_backend": config.get("torchBackend", "cu128"),
            "supported_torch_backends": supported_torch_backends(),
        }

    def check_for_updates(self) -> dict[str, Any]:
        self._require_managed_mode()
        with _backend_operation_lock, managed_runtime_transition_lock(backend_mode="managed"):
            self._require_managed_mode()
            if not (self.managed_root / ".git").exists():
                return {
                    "current_revision": None,
                    "latest_revision": None,
                }
            latest = _git_fetch_latest_revision(self.managed_root)
            if latest:
                save_config(self.studio_root, {"availableBackendRevision": latest})
            return {
                "current_revision": _git_revision(self.managed_root),
                "latest_revision": latest,
            }

    def configure(
        self,
        *,
        mode: BackendMode | None = None,
        external_path: str | None = None,
        torch_backend: str | None = None,
    ) -> dict[str, Any]:
        updates: dict[str, Any] = {}
        if mode is not None:
            updates["backendMode"] = mode
        if external_path is not None:
            updates["irodoriTtsPath"] = external_path.strip()
        if torch_backend is not None:
            updates["torchBackend"] = validate_torch_backend_profile(torch_backend)
        config = load_config(self.studio_root)
        current_mode = str(config.get("backendMode", "external"))
        target_mode = str(mode or current_mode)

        # Staying External bypasses the Managed marker/lock. An explicit switch to
        # Managed takes the lock before writing the mode so startup cannot race it.
        if current_mode == "external":
            if target_mode == "external":
                if updates:
                    save_config(self.studio_root, updates)
                return self.status()
            # Switching into Managed is serialized with pending startup work. The
            # marker is only consulted after the config has entered Managed mode.
            with _backend_operation_lock, managed_runtime_transition_lock(backend_mode="managed"):
                config = load_config(self.studio_root)
                if config.get("backendMode") == "external":
                    profile = str(updates.get("torchBackend") or config.get("torchBackend", "cu128"))
                    current_revision = _git_revision(self.managed_root)
                    select_backend_python(
                        "managed",
                        self.managed_root,
                        profile=profile,
                        backend_revision=current_revision,
                    )
                    if updates:
                        save_config(self.studio_root, updates)
                    return self.status()
            # Another process switched to Managed while this request waited. Recheck
            # the candidate under the normal Managed branch below before saving.

        with _backend_operation_lock, managed_runtime_transition_lock(backend_mode="managed"):
            config = load_config(self.studio_root)
            if config.get("backendMode") != "managed":
                if updates:
                    save_config(self.studio_root, updates)
                return self.status()
            if target_mode == "external":
                if updates:
                    save_config(self.studio_root, updates)
                return self.status()
            if torch_backend is not None:
                configured_profile = str(config.get("torchBackend", "cu128"))
                current_revision = _git_revision(self.managed_root)
                selection = select_backend_python(
                    "managed",
                    self.managed_root,
                    profile=configured_profile,
                    backend_revision=current_revision,
                )
                if selection.candidate and updates["torchBackend"] != configured_profile:
                    raise RuntimeError(
                        "The active managed candidate profile cannot be changed until the candidate is rolled back."
                    )
            if updates:
                save_config(self.studio_root, updates)
        return self.status()

    def install(self, *, torch_backend: str | None = None) -> dict[str, Any]:
        self._require_managed_mode()
        with _backend_operation_lock, managed_runtime_transition_lock(backend_mode="managed"):
            self._require_managed_mode()
            config = load_config(self.studio_root)
            configured_profile = str(config.get("torchBackend", "cu128"))
            requested_profile = str(torch_backend or configured_profile)
            noop = self._candidate_operation_noop(
                "install",
                profile=requested_profile,
                target_revision=str(config.get("testedBackendRevision") or "") or None,
            )
            if noop is not None:
                return noop
            return self._install_unlocked(torch_backend=torch_backend)

    def _install_unlocked(
        self,
        *,
        torch_backend: str | None = None,
        checkout_revision: str | None = None,
    ) -> dict[str, Any]:
        tools = environment_tools()
        if not tools["git"]["available"]:
            raise RuntimeError("Git が見つかりません。Git for Windows をインストールしてください。")
        if not tools["uv"]["available"]:
            raise RuntimeError("uv が見つかりません。https://docs.astral.sh/uv/ からインストールしてください。")

        config = load_config(self.studio_root)
        backend_profile = torch_backend or config.get("torchBackend", "cu128")
        if backend_profile not in supported_torch_backends():
            supported = ", ".join(supported_torch_backends())
            raise ValueError(
                f"この環境では torch backend '{backend_profile}' は利用できません。利用可能: {supported}"
            )
        if backend_profile not in {"cpu", "cu128", "xpu", "rocm"}:
            raise ValueError(f"未対応の torch backend: {backend_profile}")

        if (self.managed_root / ".git").exists():
            # Fail before fetching or checking out code if uv would write through a
            # junction/symlink into a candidate or any other path outside checkout.
            _managed_legacy_venv_path(self.managed_root)

        git = tools["git"]["path"]
        uv = tools["uv"]["path"]
        target_revision = (checkout_revision or self._target_revision()).strip()
        transition = _begin_managed_operation(self.studio_root, self.managed_root, str(backend_profile))
        try:
            self.managed_root.parent.mkdir(parents=True, exist_ok=True)
            if not (self.managed_root / ".git").exists():
                if self.managed_root.exists():
                    raise RuntimeError(f"管理先ディレクトリが空の Git リポジトリではありません: {self.managed_root}")
                _run([git, "clone", BACKEND_REPO_URL, str(self.managed_root)], timeout=1800.0)
            else:
                _run([git, "fetch", "origin"], cwd=self.managed_root, timeout=600.0)

            _run([git, "checkout", target_revision], cwd=self.managed_root, timeout=120.0)
            _run_managed_uv_sync(uv, self.managed_root, str(backend_profile))

            if not is_irodori_root(self.managed_root):
                raise RuntimeError("バックエンドの clone は完了しましたが、Irodori-TTS として認識できません。")

            python = self.managed_root / ".venv" / "Scripts" / "python.exe"
            if sys.platform != "win32":
                python = self.managed_root / ".venv" / "bin" / "python"
            if not python.is_file():
                raise RuntimeError("uv sync 後に Python 仮想環境が見つかりません。")

            try:
                _run(
                    [str(python), "-c", "import irodori_tts.inference_runtime"],
                    cwd=self.managed_root,
                    timeout=120.0,
                )
            except subprocess.CalledProcessError as exc:
                detail = (exc.stderr or exc.stdout or str(exc)).strip()
                raise RuntimeError(f"バックエンドの import 検証に失敗しました: {detail}") from exc

            resulting_revision = _git_revision(self.managed_root)
            if not resulting_revision:
                raise RuntimeError("Managed checkout の検証済み revision を確認できませんでした。")
            save_config(
                self.studio_root,
                {
                    "backendMode": "managed",
                    "irodoriTtsPath": str(self.managed_root),
                    "torchBackend": backend_profile,
                    "installedBackendRevision": resulting_revision,
                    "backendRecoveryMode": False,
                },
            )
            _finish_managed_operation(
                transition,
                result_revision=resulting_revision,
                result_profile=str(backend_profile),
            )
            return {
                "installed": True,
                "ready": True,
                "revision": resulting_revision,
                "message": "Irodori-TTS バックエンドをインストールしました。Studio を再起動してください。",
                "timestamp": utc_now(),
            }
        except Exception as exc:
            rollback_succeeded = _rollback_failed_managed_operation(
                self.studio_root,
                self.managed_root,
                transition,
            )
            detail = str(exc)
            if isinstance(exc, subprocess.CalledProcessError):
                detail = (exc.stderr or exc.stdout or str(exc)).strip()
            message = f"Managed backend の操作に失敗しました: {detail}"
            raise ManagedBackendOperationError(message, rollback_succeeded=rollback_succeeded) from exc

    def repair(self, *, inline: bool = False) -> dict[str, Any]:
        self._require_managed_mode()
        with _backend_operation_lock, managed_runtime_transition_lock(backend_mode="managed"):
            self._require_managed_mode()
            config = load_config(self.studio_root)
            noop = self._candidate_operation_noop(
                "repair",
                profile=str(config.get("torchBackend", "cu128")),
                target_revision=str(config.get("installedBackendRevision") or "") or None,
            )
            if noop is not None:
                return noop
            if not (self.managed_root / ".git").exists():
                return self._install_unlocked()
            torch_backend = config.get("torchBackend", "cu128")
            revision = self._repair_target_revision()
            if self._should_defer_managed_operation() and not inline:
                return self._defer_runtime_operation(
                    "repair",
                    target_revision=revision,
                    torch_backend=torch_backend,
                )
            return self._install_unlocked(
                torch_backend=torch_backend,
                checkout_revision=revision,
            )

    def update(self, *, target_revision: str | None = None, inline: bool = False) -> dict[str, Any]:
        self._require_managed_mode()
        with _backend_operation_lock, managed_runtime_transition_lock(backend_mode="managed"):
            self._require_managed_mode()
            config = load_config(self.studio_root)
            noop = self._candidate_operation_noop(
                "update",
                profile=str(config.get("torchBackend", "cu128")),
                target_revision=(
                    str(target_revision).strip()
                    if target_revision and str(target_revision).strip()
                    else str(config.get("availableBackendRevision") or "") or None
                ),
            )
            if noop is not None:
                return noop
            if not (self.managed_root / ".git").exists():
                raise RuntimeError("管理バックエンドが未インストールです。先に Install を実行してください。")
            torch_backend = config.get("torchBackend", "cu128")
            revision = _resolve_update_revision(self.managed_root, target_revision)
            if self._should_defer_managed_operation() and not inline:
                return self._defer_runtime_operation(
                    "update",
                    target_revision=revision,
                    torch_backend=torch_backend,
                )
            previous = _git_revision(self.managed_root)
            result = self._install_unlocked(
                torch_backend=config.get("torchBackend", "cu128"),
                checkout_revision=revision,
            )
            result["previous_revision"] = previous
            result["target_revision"] = revision
            if _git_revision(self.managed_root) == revision:
                save_config(
                    self.studio_root,
                    {
                        "installedBackendRevision": revision,
                        "availableBackendRevision": revision,
                    },
                )
            return result
