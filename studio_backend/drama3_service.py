"""Local client and lifecycle manager for the shared Drama3 service.

Drama3 is deliberately kept outside the Studio Python process.  The service owns
the C++/GPU worker and its model cache; Studio only performs loopback HTTP calls
and persists the resulting WAV files.  This module uses :mod:`http.client` from
the standard library so selecting Drama3 never imports the Irodori runtime.
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import subprocess
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

DRAMA3_MODEL_IDS = ("drama3-small", "drama3-q4_k", "drama3-q5_k")
DRAMA3_MODEL_NAMES = {
    "drama3-small": "Drama3 Small",
    "drama3-q4_k": "Drama3 Q4_K",
    "drama3-q5_k": "Drama3 Q5_K",
}
DEFAULT_DRAMA3_SERVICE_URL = "http://127.0.0.1:18767"
DRAMA3_RUNTIME_ENV = "IRODORI_DRAMA3_RUNTIME"
DRAMA3_SERVICE_ENV = "IRODORI_DRAMA3_SERVICE"
DRAMA3_URL_ENV = "IRODORI_DRAMA3_URL"
DRAMA3_AUTOSTART_ENV = "IRODORI_DRAMA3_AUTOSTART"
DRAMA3_REQUEST_ID_HEADER = "X-Request-ID"
DRAMA3_REQUEST_ID_ALIAS_HEADER = "X-Drama3-Request-Id"


class Drama3ServiceError(RuntimeError):
    """Raised when the local Drama3 service cannot satisfy a request."""

    def __init__(self, message: str, *, status: int | None = None, body: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.body = body


def _as_bool(value: Any, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    return str(value).strip().lower() not in {"0", "false", "no", "off", "disabled"}


def _path_or_none(value: Any) -> Path | None:
    if value is None:
        return None
    text = str(value).strip()
    return Path(text).expanduser() if text else None


def _validate_loopback_url(raw_url: str) -> str:
    """Accept only the fixed local HTTP service boundary."""

    parsed = urlsplit(raw_url)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}:
        raise ValueError("Drama3 service URL must be local http://127.0.0.1 or http://localhost")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Drama3 service URL cannot contain credentials, query, or fragment")
    if parsed.path not in {"", "/"}:
        raise ValueError("Drama3 service URL cannot include a path")
    return raw_url.rstrip("/") or DEFAULT_DRAMA3_SERVICE_URL


@dataclass(frozen=True)
class Drama3ServiceConfig:
    """Resolved process-local configuration for the shared service."""

    service_url: str = DEFAULT_DRAMA3_SERVICE_URL
    runtime_dir: Path | None = None
    service_path: Path | None = None
    autostart: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "service_url", _validate_loopback_url(self.service_url))

    @property
    def runtime_manifest(self) -> Path | None:
        return self.runtime_dir / "runtime.json" if self.runtime_dir else None

    @property
    def configured(self) -> bool:
        return bool(self.runtime_dir or self.service_path)


def discover_drama3_config(
    studio_root: Path | None = None,
    saved: Mapping[str, Any] | None = None,
) -> Drama3ServiceConfig:
    """Resolve environment overrides, then saved Studio configuration.

    No machine-specific default runtime path is embedded.  A runtime directory
    may be supplied by the local ``.studio/config.json`` or
    ``IRODORI_DRAMA3_RUNTIME``.  ``start-service.ps1`` is inferred only below a
    configured runtime directory.
    """

    config = dict(saved or {})
    if studio_root is not None and not saved:
        try:
            from studio_backend.studio_config import load_config

            config = load_config(studio_root)
        except Exception:
            config = {}

    runtime_raw = os.environ.get(DRAMA3_RUNTIME_ENV)
    if runtime_raw is None:
        runtime_raw = config.get("drama3RuntimePath")
    runtime_dir = _path_or_none(runtime_raw)

    service_raw = os.environ.get(DRAMA3_SERVICE_ENV)
    if service_raw is None:
        service_raw = config.get("drama3ServicePath")
    service_path = _path_or_none(service_raw)
    if service_path is None and runtime_dir is not None:
        candidate = runtime_dir / "start-service.ps1"
        if candidate.is_file():
            service_path = candidate

    url = os.environ.get(DRAMA3_URL_ENV)
    if url is None:
        url = str(config.get("drama3ServiceUrl") or DEFAULT_DRAMA3_SERVICE_URL)
    url = _validate_loopback_url(url)

    autostart_raw = os.environ.get(DRAMA3_AUTOSTART_ENV)
    if autostart_raw is None:
        autostart_raw = config.get("drama3Autostart")
    return Drama3ServiceConfig(
        service_url=url,
        runtime_dir=runtime_dir,
        service_path=service_path,
        autostart=_as_bool(autostart_raw, True),
    )


def _json_error_body(body: bytes) -> str:
    text = body.decode("utf-8", errors="replace")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return text[:500]
    if isinstance(payload, dict):
        for key in ("detail", "error", "message"):
            if payload.get(key):
                return str(payload[key])
    return text[:500]


class Drama3ServiceClient:
    """Small synchronous HTTP client for one resident Drama3 service.

    ``request_id`` is sent both as a JSON field for the service worker and as a
    header for logs/proxies.  Active connections are tracked so a Studio cancel
    can close a blocked response before issuing the service cancellation route.
    """

    def __init__(
        self,
        base_url: str = DEFAULT_DRAMA3_SERVICE_URL,
        *,
        timeout: float = 1.5,
        cancel_paths: tuple[str, ...] = (
            "/v1/audio/speech/{request_id}/cancel",
            "/v1/drama3/cancel",
        ),
    ) -> None:
        parsed = urlsplit(_validate_loopback_url(base_url))
        self.base_url = parsed.geturl().rstrip("/")
        self._parts = parsed
        self.timeout = max(0.1, float(timeout))
        self.cancel_paths = cancel_paths
        self._active_lock = threading.RLock()
        self._active: dict[str, http.client.HTTPConnection] = {}

    def _connection(self, timeout: float | None = None) -> http.client.HTTPConnection:
        klass: type[http.client.HTTPConnection]
        if self._parts.scheme == "https":
            klass = http.client.HTTPSConnection  # type: ignore[assignment]
        else:
            klass = http.client.HTTPConnection
        return klass(
            self._parts.hostname or "127.0.0.1",
            self._parts.port,
            timeout=self.timeout if timeout is None else max(0.1, timeout),
        )

    def _path(self, path: str) -> str:
        prefix = self._parts.path.rstrip("/")
        if not path.startswith("/"):
            path = "/" + path
        return f"{prefix}{path}" or "/"

    def _request(
        self,
        method: str,
        path: str,
        *,
        payload: Mapping[str, Any] | None = None,
        request_id: str | None = None,
        stream: bool = False,
        timeout: float | None = None,
    ) -> tuple[int, Mapping[str, str], bytes]:
        body = (
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if payload is not None
            else None
        )
        headers = {"Accept": "application/json, audio/wav"}
        if body is not None:
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(body))
        if request_id:
            headers[DRAMA3_REQUEST_ID_HEADER] = request_id
            headers[DRAMA3_REQUEST_ID_ALIAS_HEADER] = request_id

        connection = self._connection(timeout)
        if request_id:
            with self._active_lock:
                self._active[request_id] = connection
        try:
            connection.request(method, self._path(path), body=body, headers=headers)
            response = connection.getresponse()
            chunks: list[bytes] = []
            if stream:
                while True:
                    chunk = response.read(64 * 1024)
                    if not chunk:
                        break
                    chunks.append(chunk)
            else:
                chunks.append(response.read())
            return response.status, {str(k).lower(): str(v) for k, v in response.getheaders()}, b"".join(chunks)
        except (TimeoutError, OSError, http.client.HTTPException) as exc:
            raise Drama3ServiceError(f"Drama3 service request failed: {exc}") from exc
        finally:
            if request_id:
                with self._active_lock:
                    self._active.pop(request_id, None)
            connection.close()

    @staticmethod
    def _require_success(status: int, body: bytes, *, operation: str) -> None:
        if status < 200 or status >= 300:
            detail = _json_error_body(body)
            raise Drama3ServiceError(
                f"Drama3 {operation} failed ({status}): {detail or 'service error'}",
                status=status,
                body=detail,
            )

    @staticmethod
    def _decode_json(body: bytes, *, operation: str) -> dict[str, Any]:
        try:
            value = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise Drama3ServiceError(f"Drama3 {operation} returned invalid JSON") from exc
        if not isinstance(value, dict):
            raise Drama3ServiceError(f"Drama3 {operation} returned a non-object response")
        return value

    def health(self, *, timeout: float = 0.75) -> dict[str, Any]:
        try:
            status, _, body = self._request("GET", "/health", timeout=timeout)
            self._require_success(status, body, operation="health")
            value = self._decode_json(body, operation="health") if body else {}
            identity = str(value.get("service") or value.get("name") or "").strip().lower()
            if identity not in {"drama3", "drama3-service"}:
                raise Drama3ServiceError("Drama3 health response has an unexpected service identity")
            state_ok = str(value.get("status") or "").strip().lower() in {
                "ok", "ready", "healthy", "running"
            }
            value["ok"] = bool(value.get("ok", value.get("ready", state_ok)))
            value["ready"] = bool(value.get("ready", value.get("ok", state_ok)))
            return value
        except Drama3ServiceError:
            return {"ok": False, "ready": False}

    def models(self, *, timeout: float = 2.0) -> list[dict[str, Any]]:
        status, _, body = self._request("GET", "/v1/models", timeout=timeout)
        self._require_success(status, body, operation="model listing")
        try:
            value = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise Drama3ServiceError("Drama3 model listing returned invalid JSON") from exc
        raw_items: Any = value.get("data", []) if isinstance(value, dict) else value
        if isinstance(value, dict) and "models" in value:
            raw_items = value["models"]
        if not isinstance(raw_items, list):
            raise Drama3ServiceError("Drama3 model listing returned an invalid data array")
        result: list[dict[str, Any]] = []
        for item in raw_items:
            if isinstance(item, str):
                result.append({"id": item})
            elif isinstance(item, dict) and item.get("id"):
                result.append(dict(item))
        return result

    def synthesize(
        self,
        *,
        model: str,
        text: str,
        voice: str = "none",
        reference_wavs: list[dict[str, str]] | None = None,
        seed: int | None = None,
        temperature: float | None = None,
        top_k: int | None = None,
        top_p: float | None = None,
        request_id: str | None = None,
        cancel_event: threading.Event | None = None,
    ) -> bytes:
        if model not in DRAMA3_MODEL_IDS:
            raise ValueError(f"Unsupported Drama3 model: {model}")
        if temperature is not None and temperature <= 0:
            raise ValueError("Drama3 temperature must be positive")
        if top_k is not None and not 1 <= top_k <= 4097:
            raise ValueError("Drama3 top_k must be between 1 and 4097")
        if top_p is not None and not 0 < top_p <= 1:
            raise ValueError("Drama3 top_p must be between 0 and 1")
        if voice != "none":
            voice_path = Path(voice).expanduser()
            if not voice_path.is_absolute() or not voice_path.name.lower().endswith(".voice.gguf"):
                raise ValueError("Drama3 voice must be 'none' or an absolute .voice.gguf path")
        if voice != "none" and reference_wavs:
            raise ValueError("Drama3 voice and reference_wavs cannot be used together")
        request_payload: dict[str, Any] = {
            "model": model,
            "input": text,
            "voice": voice,
            "reference_wavs": list(reference_wavs or []),
            "seed": seed,
            "temperature": temperature,
            "top_k": top_k,
            "top_p": top_p,
            "response_format": "wav",
        }
        # Omit optional values rather than sending a second set of defaults that
        # could differ from the resident service's sampler defaults.
        request_payload = {key: value for key, value in request_payload.items() if value is not None}
        if request_id:
            request_payload["request_id"] = request_id
        if cancel_event is not None and cancel_event.is_set():
            raise Drama3ServiceError("Drama3 synthesis was cancelled")
        monitor_stop = threading.Event()
        monitor = None
        if cancel_event is not None and request_id:
            def watch_cancel() -> None:
                while not monitor_stop.wait(0.05):
                    if cancel_event.is_set():
                        self.cancel(request_id)

            monitor = threading.Thread(target=watch_cancel, daemon=True, name="drama3-client-cancel")
            monitor.start()
        try:
            status, headers, body = self._request(
                "POST",
                "/v1/audio/speech",
                payload=request_payload,
                request_id=request_id,
                stream=True,
                timeout=900.0,
            )
        finally:
            monitor_stop.set()
            if monitor is not None:
                monitor.join(timeout=0.2)
        if cancel_event is not None and cancel_event.is_set():
            raise Drama3ServiceError("Drama3 synthesis was cancelled")
        self._require_success(status, body, operation="speech")
        content_type = headers.get("content-type", "")
        if body and not body.startswith(b"RIFF") and "audio" not in content_type:
            raise Drama3ServiceError("Drama3 speech response was not WAV audio")
        return body

    def load(self, model: str) -> dict[str, Any]:
        """Load one model in the resident service and wait for readiness."""

        if model not in DRAMA3_MODEL_IDS:
            raise ValueError(f"Unsupported Drama3 model: {model}")
        status, _, body = self._request(
            "POST", "/v1/drama3/load", payload={"model": model}, timeout=900.0
        )
        self._require_success(status, body, operation="load")
        return self._decode_json(body, operation="load") if body else {"ok": True, "model": model}

    def cancel(self, request_id: str) -> bool:
        """Close the active response and ask the service worker to stop."""

        with self._active_lock:
            active = self._active.get(request_id)
            if active is not None:
                sock = getattr(active, "sock", None)
                if sock is not None:
                    try:
                        sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                active.close()
        for template in self.cancel_paths:
            path = template.format(request_id=quote(request_id, safe=""))
            try:
                status, _, body = self._request(
                    "POST", path, payload={"request_id": request_id}, request_id=None
                )
            except Drama3ServiceError:
                continue
            if 200 <= status < 300:
                return True
            # A missing first candidate is expected when a service exposes only
            # the generic route; try the fallback without surfacing the 404.
            if status not in {404, 405}:
                return False
        return False

    def unload(self) -> dict[str, Any]:
        status, _, body = self._request("POST", "/v1/drama3/unload", payload={})
        self._require_success(status, body, operation="unload")
        return self._decode_json(body, operation="unload") if body else {"ok": True}


class Drama3ServiceManager:
    """Discover and optionally launch one shared local Drama3 service."""

    _launch_lock = threading.RLock()
    _processes: dict[tuple[str, str], subprocess.Popen[Any]] = {}

    def __init__(
        self,
        *,
        studio_root: Path | None = None,
        config: Drama3ServiceConfig | None = None,
        client: Drama3ServiceClient | None = None,
    ) -> None:
        self.studio_root = studio_root
        self.config = config or discover_drama3_config(studio_root)
        self.client = client or Drama3ServiceClient(self.config.service_url)
        self._last_error: str | None = None

    def configure(self, config: Drama3ServiceConfig) -> None:
        with self._launch_lock:
            self.config = config
            if self.client.base_url != config.service_url:
                self.client = Drama3ServiceClient(config.service_url)
            self._last_error = None

    def _service_key(self) -> tuple[str, str]:
        return (self.config.service_url, str(self.config.service_path or ""))

    def _manifest(self) -> tuple[dict[str, Any] | None, str | None]:
        path = self.config.runtime_manifest
        if path is None:
            return None, "Drama3 runtime directory is not configured"
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None, f"Drama3 runtime manifest not found: {path}"
        except (OSError, json.JSONDecodeError) as exc:
            return None, f"Drama3 runtime manifest is unreadable: {exc}"
        if not isinstance(value, dict) or value.get(
            "version", value.get("schema_version", value.get("schemaVersion"))
        ) != 1:
            return None, "Drama3 runtime manifest must use schema version 1"
        models = value.get("models")
        if not isinstance(models, dict):
            return None, "Drama3 runtime manifest models must be an object"
        return value, None

    def model_catalog(self, *, service_models: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
        manifest, manifest_error = self._manifest()
        listed = {str(item.get("id")): item for item in (service_models or []) if item.get("id")}
        manifest_models = manifest.get("models", {}) if manifest else {}
        catalog: list[dict[str, Any]] = []
        for model_id in DRAMA3_MODEL_IDS:
            entry = None
            if isinstance(manifest_models, dict):
                for candidate in (
                    model_id,
                    "small" if model_id == "drama3-small" else model_id.removeprefix("drama3-"),
                    model_id.replace("-", "_"),
                ):
                    if candidate in manifest_models:
                        entry = manifest_models[candidate]
                        break
            service_entry = listed.get(model_id)
            service_status = (
                str(service_entry.get("status") or "").strip().lower()
                if isinstance(service_entry, dict)
                else ""
            )
            service_error = (
                str(service_entry.get("error"))
                if isinstance(service_entry, dict) and service_entry.get("error")
                else None
            )
            error: str | None = service_error or (manifest_error if service_entry is None else None)
            service_availability_known = isinstance(service_entry, dict) and "available" in service_entry
            if service_availability_known:
                service_available = bool(service_entry.get("available"))
            else:
                service_available = service_status in {"available", "installed", "ready"}
            available = False if service_availability_known and not service_available else (
                isinstance(entry, dict) or service_available
            )
            installed = bool(
                isinstance(service_entry, dict)
                and (service_entry.get("installed") is True or service_status == "installed")
            )
            if entry is not None and not isinstance(entry, dict):
                error = "Drama3 runtime model entry must be an object"
                available = False
            if isinstance(entry, dict):
                argv = entry.get("argv")
                if not isinstance(argv, list) or not argv or not all(isinstance(item, str) for item in argv):
                    error = "Drama3 runtime model argv must be a non-empty string array"
                    available = False
                device = entry.get("device")
                if device not in {"CUDA0", "Vulkan0", "CPU"}:
                    error = "Drama3 runtime model device is invalid"
                    available = False
                path_style = entry.get("path_style", entry.get("pathStyle"))
                if path_style not in {"windows", "wsl"}:
                    error = "Drama3 runtime model path_style is invalid"
                    available = False
                env = entry.get("env", {})
                if not isinstance(env, dict) or not all(
                    isinstance(key, str) and isinstance(value, str)
                    for key, value in env.items()
                ):
                    error = "Drama3 runtime model env must be a string object"
                    available = False
            if service_availability_known and not service_available:
                status = "error"
                error = error or "Drama3 model file is not installed"
            elif service_status == "error":
                status = "error"
                error = error or "Drama3 service reported a model error"
            elif error:
                status = "error"
            elif installed:
                status = "installed"
            elif available:
                status = "available"
            else:
                status = "error"
            catalog.append(
                {
                    "id": model_id,
                    "name": DRAMA3_MODEL_NAMES[model_id],
                    "source": model_id,
                    "engine": "drama3",
                    "status": status,
                    "installed": status == "installed",
                    "available": status in {"installed", "available"},
                    "supported": status in {"installed", "available"},
                    "compatibility_message": error,
                    "error": error,
                    "device": entry.get("device") if isinstance(entry, dict) else (service_entry or {}).get("device"),
                    "path_style": entry.get("path_style", entry.get("pathStyle")) if isinstance(entry, dict) else None,
                }
            )
        for model_id, item in listed.items():
            if model_id in DRAMA3_MODEL_IDS:
                continue
            catalog.append(
                {
                    "id": model_id,
                    "name": DRAMA3_MODEL_NAMES.get(model_id, model_id),
                    "source": model_id,
                    "engine": "drama3",
                    "status": "installed",
                    "installed": True,
                    "available": True,
                    "supported": True,
                    "compatibility_message": None,
                    "error": None,
                    **{key: value for key, value in item.items() if key != "id"},
                }
            )
        return catalog

    def status(self, *, probe: bool = True) -> dict[str, Any]:
        health: dict[str, Any] = {"ok": False, "ready": False}
        service_models: list[dict[str, Any]] = []
        error = self._last_error
        if probe:
            health = self.client.health()
            if health.get("ok") or health.get("ready"):
                try:
                    service_models = self.client.models()
                    error = None
                    self._last_error = None
                except Drama3ServiceError as exc:
                    error = str(exc)
            elif not error:
                error = "Drama3 service is not reachable"
        return {
            "engine": "drama3",
            "service_url": self.config.service_url,
            "runtime_dir": str(self.config.runtime_dir) if self.config.runtime_dir else None,
            "service_path": str(self.config.service_path) if self.config.service_path else None,
            "configured": self.config.configured,
            "autostart": self.config.autostart,
            "running": bool(health.get("ok")),
            "healthy": bool(health.get("ok")),
            "ready": bool(health.get("ready")),
            "health": health,
            "models": self.model_catalog(service_models=service_models),
            "error": error,
        }

    def ensure_running(self, *, timeout: float = 15.0) -> dict[str, Any]:
        status = self.status()
        if status["healthy"]:
            return status
        if not self.config.autostart:
            raise Drama3ServiceError("Drama3 service is not healthy and autostart is disabled")
        if self.config.service_path is None or not self.config.service_path.is_file():
            raise Drama3ServiceError(
                "Drama3 service is not healthy and no configured start-service.ps1 was found"
            )
        self._launch()
        deadline = time.monotonic() + max(0.2, timeout)
        while time.monotonic() < deadline:
            status = self.status()
            if status["healthy"]:
                return status
            time.sleep(0.1)
        raise Drama3ServiceError("Drama3 service did not become healthy before the startup timeout")

    def _launch(self) -> None:
        path = self.config.service_path
        if path is None:
            raise Drama3ServiceError("Drama3 service path is not configured")
        key = self._service_key()
        with self._launch_lock:
            existing = self._processes.get(key)
            if existing is not None and existing.poll() is None:
                try:
                    return_code = existing.wait(timeout=90.0)
                except subprocess.TimeoutExpired as exc:
                    self._processes.pop(key, None)
                    raise Drama3ServiceError("Drama3 service start broker timed out") from exc
                finally:
                    self._processes.pop(key, None)
                if return_code not in (0, None):
                    raise Drama3ServiceError(
                        f"Drama3 service start broker exited with code {return_code}"
                    )
                return
            if existing is not None and existing.poll() is not None:
                self._processes.pop(key, None)

            owned_temp = None
            if self.studio_root is not None:
                owned_temp = self.studio_root / ".runtime" / "drama3-backend"
                owned_temp.mkdir(parents=True, exist_ok=True)
            env = os.environ.copy()
            if self.config.runtime_dir:
                env.setdefault(DRAMA3_RUNTIME_ENV, str(self.config.runtime_dir))
            env.setdefault(DRAMA3_URL_ENV, self.config.service_url)
            if owned_temp is not None:
                env["TEMP"] = str(owned_temp)
                env["TMP"] = str(owned_temp)
                env["TMPDIR"] = str(owned_temp)
            powershell = "powershell.exe" if os.name == "nt" else "pwsh"
            command = [powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(path)]
            kwargs: dict[str, Any] = {
                "cwd": str(self.config.runtime_dir or path.parent),
                "env": env,
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
                "text": False,
            }
            if os.name == "nt":
                kwargs["creationflags"] = (
                    getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                )
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = 0
                kwargs["startupinfo"] = startupinfo
            try:
                process = subprocess.Popen(command, **kwargs)
                self._processes[key] = process
                # start-service.ps1 is a short-lived broker: it either waits
                # until the identity check succeeds or exits with a useful
                # failure.  Wait for that intermediary before reporting a
                # healthy service so Studio's native process-tree cleanup never
                # sees an active broker that owns the resident service.
                try:
                    return_code = process.wait(timeout=90.0)
                except subprocess.TimeoutExpired as exc:
                    self._last_error = "Drama3 service start broker timed out"
                    raise Drama3ServiceError(self._last_error) from exc
                if return_code not in (0, None):
                    self._last_error = f"Drama3 service start broker exited with code {return_code}"
                    raise Drama3ServiceError(self._last_error)
            except OSError as exc:
                self._last_error = f"Could not start Drama3 service: {exc}"
                raise Drama3ServiceError(self._last_error) from exc
            finally:
                self._processes.pop(key, None)


# Friendly aliases used by integrations that call this a client/manager rather
# than a service-specific class.
Drama3Client = Drama3ServiceClient
Drama3Manager = Drama3ServiceManager
