"""Loopback HTTP service for the upstream speech.cpp Drama 3 worker.

The service deliberately has no third-party runtime dependency.  The external
speech.cpp executable is described by a small, versioned JSON manifest and is
started with ``shell=False``.  A single worker remains resident and requests
are serialized through a FIFO queue so that two HTTP clients cannot allocate
two Drama models at once.

The worker protocol implemented here is speech.cpp 0.11.2's JSONL protocol;
see ``docs/worker.md`` in the upstream source.  stdout is treated as protocol
only and stderr is written to the service-owned log directory.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import contextlib
import dataclasses
import errno
import hashlib
import ipaddress
import json
import logging
import math
import os
import queue
import re
import secrets
import select
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
import wave
from collections.abc import Iterable, Mapping, Sequence
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 18767
WORKER_VERSION = "0.11.2"
WORKER_PROTOCOL = 4
SAMPLE_RATE = 44_100
MAX_BODY_BYTES = 4 * 1024 * 1024
MAX_INPUT_CHARS = 1_000_000
MAX_REFERENCES = 32
MODEL_IDS = ("drama3-small", "drama3-q4_k", "drama3-q5_k")
MODEL_FILENAMES = {
    "drama3-small": "Drama-35B-A3B-Japanese-v3-small-IQ3_XXS.gguf",
    "drama3-q4_k": "Drama-35B-A3B-Japanese-v3-Q4_K.gguf",
    "drama3-q5_k": "Drama-35B-A3B-Japanese-v3-Q5_K.gguf",
}
MODEL_ALIASES = {
    "small": "drama3-small",
    "drama3-small": "drama3-small",
    "q4_k": "drama3-q4_k",
    "drama3-q4_k": "drama3-q4_k",
    "q5_k": "drama3-q5_k",
    "drama3-q5_k": "drama3-q5_k",
}
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_WINDOWS_ABSOLUTE_RE = re.compile(r"^[A-Za-z]:[\\/]")
_UNC_RE = re.compile(r"^(?:\\\\|//)[^\\/]+[\\/][^\\/]+")


class Drama3Error(Exception):
    """An expected service or worker failure with an HTTP-facing code."""

    status = HTTPStatus.INTERNAL_SERVER_ERROR
    code = "internal_error"
    error_type = "server_error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code


class BadRequest(Drama3Error):
    status = HTTPStatus.BAD_REQUEST
    code = "invalid_request"
    error_type = "invalid_request_error"


class UnsafeRequest(Drama3Error):
    status = HTTPStatus.FORBIDDEN
    code = "unsafe_request"
    error_type = "permission_error"


class ModelUnavailable(Drama3Error):
    status = HTTPStatus.SERVICE_UNAVAILABLE
    code = "model_unavailable"
    error_type = "server_error"


class ServiceBusy(Drama3Error):
    status = HTTPStatus.CONFLICT
    code = "busy"
    error_type = "server_error"


class WorkerError(Drama3Error):
    status = HTTPStatus.BAD_GATEWAY
    code = "worker_error"
    error_type = "upstream_error"


class WorkerCancelled(Drama3Error):
    # 499 is used by several local HTTP services for a client-cancelled
    # request.  It is not in stdlib's HTTPStatus, so keep the integer here.
    status = 499
    code = "cancelled"
    error_type = "client_error"


class WorkerDied(WorkerError):
    code = "worker_died"


class WorkerProtocolError(WorkerError):
    code = "worker_protocol"


class WorkerRequestError(WorkerError):
    def __init__(self, message: str, *, worker_code: str | None = None) -> None:
        super().__init__(message, code=worker_code or "worker_request")


class WorkerCancelTimeout(WorkerCancelled):
    code = "cancel_timeout"


class ExternalProcessError(WorkerError):
    code = "voice_build_failed"


def canonical_model_id(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise BadRequest("model must be one of the Drama 3 model ids")
    try:
        return MODEL_ALIASES[value.strip()]
    except KeyError as exc:
        raise BadRequest(f"unsupported model: {value!r}") from exc


def _is_absolute_path(value: str) -> bool:
    # Keep Windows drive paths valid on POSIX test hosts, but reject Windows
    # root-relative ``\\foo`` paths with no drive.
    return Path(value).is_absolute() or bool(_WINDOWS_ABSOLUTE_RE.match(value)) or bool(_UNC_RE.match(value))


def _path_for_runtime(path: Path | str, path_style: str) -> str:
    raw = str(path)
    if path_style == "windows":
        return raw
    if path_style != "wsl":
        raise ValueError(f"unknown path style: {path_style}")
    # Do not change an already-WSL path.  Windows paths are represented under
    # /mnt/<drive>/, which is the stable mapping used by wsl.exe.
    if _WINDOWS_ABSOLUTE_RE.match(raw):
        drive = raw[0].lower()
        rest = raw[2:].replace("\\", "/").lstrip("/")
        return f"/mnt/{drive}/{rest}"
    if _UNC_RE.match(raw):
        raise ValueError("UNC paths are not supported by the WSL runtime adapter")
    return raw.replace("\\", "/")


def _looks_like_windows_path(value: str) -> bool:
    return bool(_WINDOWS_ABSOLUTE_RE.match(value) or _UNC_RE.match(value))


def _transform_manifest_value(value: str, path_style: str) -> str:
    if path_style == "wsl":
        if _looks_like_windows_path(value):
            return _path_for_runtime(value, path_style)
        if ";" in value:
            parts = value.split(";")
            if any(_looks_like_windows_path(part) for part in parts):
                return ":".join(
                    _path_for_runtime(part, path_style) if _looks_like_windows_path(part) else part
                    for part in parts
                )
    return value


def _validate_regular_file(
    value: Any, *, label: str, suffixes: Iterable[str]
) -> Path:
    if not isinstance(value, str) or "\x00" in value or not _is_absolute_path(value):
        raise BadRequest(f"{label} must be an absolute path")
    path = Path(value)
    try:
        resolved = path.resolve(strict=True)
        info = resolved.stat()
    except (OSError, ValueError) as exc:
        raise BadRequest(f"{label} does not exist") from exc
    if not stat.S_ISREG(info.st_mode):
        raise BadRequest(f"{label} must be a regular file")
    lower = resolved.name.lower()
    allowed = tuple(s.lower() for s in suffixes)
    if not lower.endswith(allowed):
        raise BadRequest(f"{label} must end with {', '.join(allowed)}")
    return resolved


def _safe_request_id(value: Any) -> str:
    if not isinstance(value, str) or not _REQUEST_ID_RE.fullmatch(value):
        raise BadRequest("request id must contain only ASCII letters, digits, _, ., :, or -")
    return value


def _hash_file(
    path: Path,
    digest: hashlib._Hash | None = None,
    cancel_event: threading.Event | None = None,
) -> str:
    hasher = digest or hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise WorkerCancelled("request cancelled while hashing a reference")
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def _bounded_hash_file(
    path: Path,
    *,
    span: int = 1024 * 1024,
    cancel_event: threading.Event | None = None,
) -> str:
    """Hash a bounded model identity window without reading multi-GiB weights."""

    info = path.stat()
    hasher = hashlib.sha256()
    hasher.update(str(info.st_size).encode("ascii"))
    with path.open("rb") as handle:
        if cancel_event is not None and cancel_event.is_set():
            raise WorkerCancelled("request cancelled while hashing model identity")
        first = handle.read(span)
        hasher.update(first)
        if info.st_size > span:
            handle.seek(max(0, info.st_size - span))
            if cancel_event is not None and cancel_event.is_set():
                raise WorkerCancelled("request cancelled while hashing model identity")
            hasher.update(handle.read(span))
    return hasher.hexdigest()


@dataclasses.dataclass(frozen=True)
class RuntimeModel:
    argv: tuple[str, ...]
    device: str
    path_style: str
    env: Mapping[str, str]


@dataclasses.dataclass(frozen=True)
class RuntimeManifest:
    version: int
    models: Mapping[str, RuntimeModel]
    path: Path | None = None

    @classmethod
    def load(cls, path: Path | str) -> RuntimeManifest:
        manifest_path = Path(path).expanduser().resolve()
        try:
            # Windows PowerShell 5's ``Set-Content -Encoding UTF8`` emits a
            # BOM; accepting utf-8-sig keeps the version-1 manifest portable
            # without weakening its JSON schema validation.
            with manifest_path.open("r", encoding="utf-8-sig") as handle:
                raw = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            raise ModelUnavailable(f"cannot read runtime manifest: {manifest_path}") from exc
        if not isinstance(raw, dict) or raw.get("version") != 1:
            raise ModelUnavailable("runtime manifest must have version 1")
        raw_models = raw.get("models")
        if not isinstance(raw_models, dict) or not raw_models:
            raise ModelUnavailable("runtime manifest has no models")
        models: dict[str, RuntimeModel] = {}
        for model_id, spec in raw_models.items():
            if not isinstance(model_id, str) or not isinstance(spec, dict):
                raise ModelUnavailable("runtime manifest contains an invalid model entry")
            raw_argv = spec.get("argv")
            if not isinstance(raw_argv, list) or not raw_argv or not all(
                isinstance(value, str) and value and "\x00" not in value for value in raw_argv
            ):
                raise ModelUnavailable(f"runtime manifest argv is invalid for {model_id}")
            device = spec.get("device")
            if device not in {"CUDA0", "Vulkan0", "CPU"}:
                raise ModelUnavailable(f"runtime manifest device is invalid for {model_id}")
            path_style = spec.get("path_style")
            if path_style not in {"windows", "wsl"}:
                raise ModelUnavailable(f"runtime manifest path_style is invalid for {model_id}")
            raw_env = spec.get("env", {})
            if not isinstance(raw_env, dict) or not all(
                isinstance(key, str)
                and isinstance(value, str)
                and "\x00" not in key
                and "\x00" not in value
                for key, value in raw_env.items()
            ):
                raise ModelUnavailable(f"runtime manifest env is invalid for {model_id}")
            models[model_id] = RuntimeModel(
                argv=tuple(raw_argv),
                device=device,
                path_style=path_style,
                env=dict(raw_env),
            )
        return cls(version=1, models=models, path=manifest_path)

    def for_model(self, model_id: str) -> RuntimeModel:
        # Runtime builders may use the short keys; accept them while the HTTP
        # surface stays on the canonical IDs.
        candidates = [model_id]
        if model_id == "drama3-small":
            candidates.extend(["small", "drama3_small"])
        elif model_id == "drama3-q4_k":
            candidates.extend(["q4_k", "drama3_q4_k"])
        elif model_id == "drama3-q5_k":
            candidates.extend(["q5_k", "drama3_q5_k"])
        for candidate in candidates:
            if candidate in self.models:
                return self.models[candidate]
        raise ModelUnavailable(f"runtime manifest has no entry for {model_id}")


@dataclasses.dataclass(frozen=True)
class ServiceConfig:
    runtime_manifest: Path
    model_root: Path
    data_root: Path
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    worker_start_timeout: float = 600.0
    request_timeout: float = 900.0
    cancel_timeout: float = 3.0

    @classmethod
    def from_values(
        cls,
        *,
        runtime_manifest: Path | str,
        model_root: Path | str,
        data_root: Path | str | None = None,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        worker_start_timeout: float = 600.0,
        request_timeout: float = 900.0,
        cancel_timeout: float = 3.0,
    ) -> ServiceConfig:
        if host != DEFAULT_HOST:
            raise ValueError("Drama3Service is loopback-only and must bind 127.0.0.1")
        if not 0 <= int(port) <= 65535:
            raise ValueError("port must be between 0 and 65535")
        root = Path(data_root) if data_root is not None else Path(__file__).resolve().parent / ".runtime"
        return cls(
            runtime_manifest=Path(runtime_manifest).expanduser().resolve(),
            model_root=Path(model_root).expanduser().resolve(),
            data_root=root.expanduser().resolve(),
            host=DEFAULT_HOST,
            port=int(port),
            worker_start_timeout=float(worker_start_timeout),
            request_timeout=float(request_timeout),
            cancel_timeout=float(cancel_timeout),
        )


@dataclasses.dataclass
class SynthesisJob:
    request_id: str
    model_id: str
    text: str
    voice: str
    references: tuple[tuple[Path, str], ...]
    options: dict[str, Any]
    cancel_event: threading.Event = dataclasses.field(default_factory=threading.Event)
    done: threading.Event = dataclasses.field(default_factory=threading.Event)
    result: bytes | None = None
    sample_rate: int = SAMPLE_RATE
    error: BaseException | None = None
    worker_touched: bool = False


class _QueueEof:
    pass


_QUEUE_EOF = _QueueEof()


@dataclasses.dataclass(frozen=True)
class _ReaderError:
    error: BaseException


def _process_creation_kwargs() -> dict[str, Any]:
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return {"creationflags": flags}
    return {"start_new_session": True}


def _terminate_process_tree(process: subprocess.Popen[Any], timeout: float = 10.0) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=max(1.0, timeout),
                **_process_creation_kwargs(),
            )
        except (OSError, subprocess.TimeoutExpired):
            with contextlib.suppress(OSError):
                process.terminate()
    else:
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGTERM)
        except (OSError, ProcessLookupError):
            with contextlib.suppress(OSError):
                process.terminate()
    try:
        process.wait(timeout=max(0.1, timeout))
        return
    except subprocess.TimeoutExpired:
        pass
    with contextlib.suppress(OSError, ProcessLookupError):
        if os.name == "nt":
            process.kill()
        else:
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=max(0.1, timeout))


class WorkerProcess:
    """One speech.cpp worker and its strict JSONL reader."""

    def __init__(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str],
        log_path: Path,
        start_timeout: float,
        cancel_timeout: float,
        logger: logging.Logger,
        cancel_event: threading.Event | None = None,
    ) -> None:
        self.argv = list(argv)
        self.env = dict(env)
        self.log_path = log_path
        self.start_timeout = start_timeout
        self.cancel_timeout = cancel_timeout
        self.logger = logger
        self.cancel_event = cancel_event
        self.process: subprocess.Popen[bytes] | None = None
        self._log_handle: Any = None
        self._messages: queue.Queue[Any] = queue.Queue()
        self._stdin_lock = threading.Lock()
        self._reader: threading.Thread | None = None
        self.ready: dict[str, Any] | None = None
        self._start()

    def _start(self) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log_handle = self.log_path.open("ab")
        command_line = json.dumps(self.argv, ensure_ascii=False)
        self._log_handle.write((f"command={command_line}\n").encode("utf-8", "replace"))
        self._log_handle.flush()
        try:
            self.process = subprocess.Popen(
                self.argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=self._log_handle,
                env=self.env,
                shell=False,
                bufsize=0,
                **_process_creation_kwargs(),
            )
        except OSError as exc:
            self._close_log()
            raise WorkerError(f"could not start speech worker: {exc}", code="worker_start") from exc
        self._reader = threading.Thread(target=self._read_stdout, name="drama3-worker-reader", daemon=True)
        self._reader.start()
        try:
            self._wait_ready()
        except BaseException as exc:
            # A disconnect can cancel while the model is still cold-starting;
            # do not retain the normal 10-second teardown budget on that path.
            timeout = max(1.0, self.cancel_timeout) if isinstance(exc, WorkerCancelled) else 10.0
            self.stop(timeout=timeout)
            raise

    def _read_stdout(self) -> None:
        assert self.process is not None and self.process.stdout is not None
        try:
            for raw_line in iter(self.process.stdout.readline, b""):
                if not raw_line:
                    break
                try:
                    decoded = raw_line.decode("utf-8")
                    message = json.loads(decoded)
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    self._messages.put(_ReaderError(WorkerProtocolError(f"worker emitted invalid JSON: {exc}")))
                    continue
                if not isinstance(message, dict) or not isinstance(message.get("type"), str):
                    self._messages.put(
                        _ReaderError(WorkerProtocolError("worker emitted a non-object JSON line"))
                    )
                    continue
                self._messages.put(message)
        except BaseException as exc:  # pragma: no cover - defensive, process cleanup follows
            self._messages.put(_ReaderError(WorkerProtocolError(f"worker output reader failed: {exc}")))
        finally:
            self._messages.put(_QUEUE_EOF)

    def _wait_ready(self) -> None:
        deadline = time.monotonic() + max(0.1, self.start_timeout)
        while True:
            message = self._get_message(deadline, self.cancel_event)
            if isinstance(message, dict) and message.get("type") == "ready":
                protocol = message.get("protocol")
                version = message.get("version")
                if protocol != WORKER_PROTOCOL:
                    raise WorkerProtocolError(f"unsupported worker protocol: {protocol!r}")
                if version != WORKER_VERSION:
                    raise WorkerProtocolError(f"unsupported speech.cpp version: {version!r}")
                model = message.get("model")
                if not isinstance(model, dict):
                    raise WorkerProtocolError("worker ready message has no model object")
                sample_rate = model.get("sample_rate", SAMPLE_RATE)
                if sample_rate != SAMPLE_RATE:
                    raise WorkerProtocolError(
                        f"Drama 3 worker sample rate must be {SAMPLE_RATE}, got {sample_rate}"
                    )
                self.ready = message
                return
            if isinstance(message, dict) and message.get("type") == "fatal":
                error = message.get("error")
                detail = error.get("message") if isinstance(error, dict) else "worker fatal error"
                raise WorkerError(str(detail), code="worker_fatal")
            raise WorkerProtocolError("worker did not begin with a ready message")

    def _get_message(self, deadline: float, cancel_event: threading.Event | None = None) -> Any:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise WorkerError("timed out waiting for speech worker", code="worker_timeout")
            if cancel_event is not None and cancel_event.is_set():
                raise WorkerCancelled("request cancelled while loading the speech worker")
            try:
                message = self._messages.get(timeout=min(remaining, 0.1) if cancel_event else remaining)
            except queue.Empty as exc:
                if cancel_event is not None:
                    if cancel_event.is_set():
                        raise WorkerCancelled("request cancelled while loading the speech worker") from exc
                    continue
                raise WorkerError("timed out waiting for speech worker", code="worker_timeout") from exc
            if message is _QUEUE_EOF:
                code = self.process.returncode if self.process is not None else None
                raise WorkerDied(f"speech worker exited before replying (code {code})")
            if isinstance(message, _ReaderError):
                raise message.error
            return message

    def send(self, message: Mapping[str, Any]) -> None:
        if self.process is None or self.process.poll() is not None or self.process.stdin is None:
            raise WorkerDied("speech worker is not running")
        encoded = (json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        try:
            with self._stdin_lock:
                self.process.stdin.write(encoded)
                self.process.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise WorkerDied("speech worker stdin closed") from exc

    def request(self, message: Mapping[str, Any], cancel_event: threading.Event) -> tuple[bytes, dict[str, Any]]:
        request_id = message.get("id")
        if not isinstance(request_id, str):
            raise ValueError("worker request needs an id")
        if cancel_event.is_set():
            raise WorkerCancelled("request cancelled before it reached the worker")
        self.send(message)
        chunks: list[bytes] = []
        cancel_sent = False
        cancel_started = 0.0
        while True:
            if cancel_event.is_set() and not cancel_sent:
                self.send({"type": "cancel", "id": request_id})
                cancel_sent = True
                cancel_started = time.monotonic()
            timeout = 0.1
            if cancel_sent:
                timeout = min(timeout, max(0.01, self.cancel_timeout - (time.monotonic() - cancel_started)))
                if time.monotonic() - cancel_started >= self.cancel_timeout:
                    raise WorkerCancelTimeout("worker did not acknowledge cancellation")
            try:
                item = self._messages.get(timeout=timeout)
            except queue.Empty:
                continue
            if item is _QUEUE_EOF:
                code = self.process.returncode if self.process is not None else None
                raise WorkerDied(f"speech worker exited while synthesizing (code {code})")
            if isinstance(item, _ReaderError):
                raise item.error
            if not isinstance(item, dict):
                raise WorkerProtocolError("worker emitted an invalid message")
            item_id = item.get("id")
            if item_id != request_id:
                # The service sends one request at a time.  A worker message
                # for another id is a protocol defect, not something to skip.
                raise WorkerProtocolError(f"worker replied for unexpected id: {item_id!r}")
            message_type = item.get("type")
            if message_type == "chunk":
                encoded_pcm = item.get("pcm")
                if not isinstance(encoded_pcm, str):
                    raise WorkerProtocolError("worker chunk has no pcm")
                try:
                    pcm = base64.b64decode(encoded_pcm, validate=True)
                except (ValueError, binascii.Error) as exc:
                    raise WorkerProtocolError("worker chunk pcm is not valid base64") from exc
                if len(pcm) % 2:
                    raise WorkerProtocolError("worker chunk pcm is not 16-bit aligned")
                chunks.append(pcm)
                continue
            if message_type == "progress":
                continue
            if message_type == "cancelled":
                raise WorkerCancelled("speech request cancelled")
            if message_type == "error":
                error = item.get("error")
                if isinstance(error, dict):
                    detail = str(error.get("message") or "speech worker request failed")
                    code = error.get("code")
                else:
                    detail, code = "speech worker request failed", None
                raise WorkerRequestError(detail, worker_code=code if isinstance(code, str) else None)
            if message_type == "end":
                return b"".join(chunks), item
            raise WorkerProtocolError(f"unknown worker message type: {message_type!r}")

    def stop(self, *, timeout: float = 10.0) -> None:
        process = self.process
        if process is not None:
            _terminate_process_tree(process, timeout=timeout)
            with contextlib.suppress(OSError):
                if process.stdin is not None:
                    process.stdin.close()
            with contextlib.suppress(OSError):
                if process.stdout is not None:
                    process.stdout.close()
        self._close_log()

    def _close_log(self) -> None:
        if self._log_handle is not None:
            with contextlib.suppress(OSError):
                self._log_handle.flush()
                self._log_handle.close()
            self._log_handle = None


class VoiceCache:
    """Content-addressed Drama voice-file builder.

    A voice file contains encoded codec data and the transcripts, so its cache
    identity includes every reference's bytes and transcript plus the selected
    model.  Builds are written to a same-directory temporary file and renamed
    atomically only after speech.cpp exits successfully.
    """

    def __init__(self, service: Drama3Service) -> None:
        self.service = service
        self.root = service.config.data_root / "voices"
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _digest(
        self,
        model_id: str,
        references: Sequence[tuple[Path, str]],
        cancel_event: threading.Event | None = None,
    ) -> str:
        digest = hashlib.sha256()
        digest.update(model_id.encode("utf-8"))
        digest.update(b"\0")
        model_path = self.service.model_path(model_id)
        # Hashing a 20+ GiB model for every request would defeat the cache. A
        # bounded header/trailer digest catches same-size/same-mtime replacement
        # while keeping cache lookup bounded, and references themselves are
        # content-hashed below.
        digest.update(str(model_path).encode("utf-8"))
        digest.update(_bounded_hash_file(model_path, cancel_event=cancel_event).encode("ascii"))
        sidecar = model_path.with_name(model_path.name + ".json")
        if sidecar.is_file():
            digest.update(b"sidecar:")
            digest.update(_hash_file(sidecar, cancel_event=cancel_event).encode("ascii"))
        for path, transcript in references:
            digest.update(_hash_file(path, cancel_event=cancel_event).encode("ascii"))
            digest.update(b"\0")
            digest.update(transcript.encode("utf-8"))
            digest.update(b"\0")
        return digest.hexdigest()

    def _path(self, model_id: str, digest: str) -> Path:
        target_dir = self.root / model_id
        target_dir.mkdir(parents=True, exist_ok=True)
        return target_dir / f"{digest}.voice.gguf"

    def get_or_build(
        self,
        model_id: str,
        references: Sequence[tuple[Path, str]],
        cancel_event: threading.Event,
    ) -> Path:
        digest = self._digest(model_id, references, cancel_event)
        target = self._path(model_id, digest)
        if target.is_file() and target.stat().st_size > 0:
            return target
        # A single build lock prevents two clients from competing for the
        # codec/model memory.  Recheck the cache after waiting.
        with self._lock:
            if cancel_event.is_set():
                raise WorkerCancelled("request cancelled while preparing voice")
            # Inputs may have changed while another voice was building. Build
            # under the key for the current bytes/transcripts, never under a
            # stale pre-lock digest.
            digest = self._digest(model_id, references, cancel_event)
            target = self._path(model_id, digest)
            if target.is_file() and target.stat().st_size > 0:
                return target
            temporary = target.with_name(f".{target.stem}.{secrets.token_hex(8)}.voice.gguf")
            command = self.service._voice_command(model_id, references, temporary)
            source_hashes = [_hash_file(path, cancel_event=cancel_event) for path, _ in references]
            try:
                self.service._run_external(command, cancel_event, purpose="voice", model_id=model_id)
                if not temporary.is_file() or temporary.stat().st_size <= 0:
                    raise ExternalProcessError("speech voice did not produce a voice file")
                if any(
                    _hash_file(path, cancel_event=cancel_event) != expected
                    for (path, _), expected in zip(references, source_hashes, strict=True)
                ):
                    raise ExternalProcessError("a reference WAV changed while building its voice")
                if self._digest(model_id, references, cancel_event) != digest:
                    raise ExternalProcessError("model or reference inputs changed while building its voice")
                os.replace(temporary, target)
            except BaseException:
                with contextlib.suppress(OSError):
                    temporary.unlink()
                raise
        return target


class SynthesisManager:
    """FIFO queue and resident worker lifecycle."""

    def __init__(self, service: Drama3Service) -> None:
        self.service = service
        self._queue: queue.Queue[SynthesisJob | None] = queue.Queue()
        self._jobs: dict[str, SynthesisJob] = {}
        self._active: SynthesisJob | None = None
        self._worker: WorkerProcess | None = None
        self._worker_model: str | None = None
        self._worker_voices: dict[str, str] = {}
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._stopping = threading.Event()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stopping.clear()
        self._thread = threading.Thread(target=self._run, name="drama3-synthesis-queue", daemon=True)
        self._thread.start()

    def shutdown(self) -> None:
        self._stopping.set()
        with self._lock:
            active = self._active
            for job in list(self._jobs.values()):
                job.cancel_event.set()
                if job is not active:
                    job.error = WorkerCancelled("service is shutting down")
                    job.done.set()
                    self._jobs.pop(job.request_id, None)
        self._queue.put(None)
        thread = self._thread
        if thread is not None:
            thread.join(timeout=10.0)
        with self._lock:
            worker = self._worker
            self._worker = None
            self._worker_model = None
            self._worker_voices.clear()
        if worker is not None:
            worker.stop()

    def health(self) -> dict[str, Any]:
        # Never take the lifecycle lock here: worker startup may block for
        # minutes while speech.cpp loads a model, and health must remain a
        # responsive diagnostics endpoint during that time.
        worker = self._worker
        worker_ready = worker is not None and worker.ready is not None
        return {
            "ok": True,
            "status": "ok",
            "service": "drama3",
            "ready": worker_ready,
            "model": self._worker_model if worker_ready else None,
            "queue_depth": self._queue.qsize() + (1 if self._active is not None else 0),
        }

    def submit(self, job: SynthesisJob) -> None:
        with self._lock:
            if job.request_id in self._jobs:
                raise BadRequest("duplicate request id")
            self._jobs[job.request_id] = job
            self._queue.put(job)

    def cancel(self, request_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(request_id)
            if job is None or job.done.is_set():
                return False
            job.cancel_event.set()
            return True

    def load(self, model_id: str) -> dict[str, Any]:
        with self._lock:
            if self._active is not None or not self._queue.empty():
                raise ServiceBusy("cannot switch the resident model while synthesis is queued")
            # The queue thread is the only caller that normally touches the
            # worker, so this operation is guarded by the same lifecycle lock
            # and only starts a resident worker when explicitly requested.
            self._ensure_worker(model_id)
            return {"ok": True, "model": model_id, "ready": True}

    def unload(self) -> dict[str, Any]:
        with self._lock:
            if self._active is not None or not self._queue.empty():
                raise ServiceBusy("cannot unload the resident model while synthesis is queued")
        self._discard_worker()
        return {"ok": True, "unloaded": True, "model": None, "ready": False}

    def _run(self) -> None:
        while not self._stopping.is_set():
            try:
                job = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if job is None:
                break
            if self._stopping.is_set():
                job.error = WorkerCancelled("service is shutting down")
                job.done.set()
                self._queue.task_done()
                break
            # Publish the active job before taking the lifecycle lock.  A
            # simultaneous explicit load then cannot observe an empty queue
            # while this job is between queue.get() and the lock acquisition.
            self._active = job
            try:
                if job.cancel_event.is_set():
                    raise WorkerCancelled("request cancelled before synthesis")
                result, sample_rate = self._execute(job)
                job.result = result
                job.sample_rate = sample_rate
            except BaseException as exc:  # the HTTP waiter receives the typed error
                job.error = exc
                # A protocol-level ``cancelled`` acknowledgement leaves the
                # resident worker synchronized and reusable.  Force teardown
                # only when cancellation timed out, the worker died, or the
                # protocol itself failed; ordinary request errors likewise do
                # not throw away a healthy loaded model.
                discard = isinstance(exc, (WorkerCancelTimeout, WorkerDied, WorkerProtocolError))
                discard = discard or (isinstance(exc, WorkerError) and not isinstance(exc, WorkerRequestError))
                if discard and job.worker_touched:
                    self._discard_worker()
            finally:
                job.done.set()
                with self._lock:
                    self._active = None
                    self._jobs.pop(job.request_id, None)
                self._queue.task_done()

    def _execute(self, job: SynthesisJob) -> tuple[bytes, int]:
        model_id = job.model_id
        self.service.runtime_manifest.for_model(model_id)
        self.service.model_path(model_id)
        voice_path: Path | None = None
        if job.references:
            voice_path = self.service.voice_cache.get_or_build(model_id, job.references, job.cancel_event)
        elif job.voice != "none":
            voice_path = Path(job.voice)
        if job.cancel_event.is_set():
            raise WorkerCancelled("request cancelled while preparing synthesis")
        worker = self._ensure_worker(model_id, job.cancel_event)
        job.worker_touched = True
        voice_name = "none"
        if voice_path is not None:
            voice_name = self._ensure_voice(worker, voice_path, job.cancel_event)
        request = {
            "type": "synthesize",
            "id": job.request_id,
            "text": job.text,
            "voice": voice_name,
        }
        request.update(job.options)
        pcm, end = worker.request(request, job.cancel_event)
        if job.cancel_event.is_set():
            raise WorkerCancelled("speech request cancelled")
        sample_rate = SAMPLE_RATE
        if worker.ready:
            model = worker.ready.get("model")
            if isinstance(model, dict) and isinstance(model.get("sample_rate"), int):
                sample_rate = model["sample_rate"]
        if sample_rate != SAMPLE_RATE:
            raise WorkerProtocolError(f"worker returned unsupported sample rate: {sample_rate}")
        # The worker's end metadata is useful for diagnostics, but the service
        # relies on the actual PCM chunks as the output source of truth.
        _ = end
        return pcm, sample_rate

    def _ensure_worker(
        self, model_id: str, cancel_event: threading.Event | None = None
    ) -> WorkerProcess:
        with self._lock:
            if self._worker is not None and self._worker_model == model_id:
                if self._worker.process is not None and self._worker.process.poll() is None:
                    return self._worker
                self._worker.stop()
                self._worker = None
                self._worker_model = None
                self._worker_voices.clear()
            if self._worker is not None:
                # Model switching is the one normal operation that releases the
                # resident process before allocating another model.
                self._worker.stop()
                self._worker = None
                self._worker_model = None
                self._worker_voices.clear()
            runtime = self.service.runtime_manifest.for_model(model_id)
            model_path = self.service.model_path(model_id)
            if model_id in {"drama3-q4_k", "drama3-q5_k"} and runtime.device == "CUDA0":
                raise ModelUnavailable(f"{model_id} supports Vulkan0 or CPU only")
            command = self.service._worker_command(model_id, runtime, model_path)
            env = self.service._runtime_environment(runtime)
            log_path = self.service._new_log_path(model_id, "worker")
            worker = WorkerProcess(
                command,
                env=env,
                log_path=log_path,
                start_timeout=self.service.config.worker_start_timeout,
                cancel_timeout=self.service.config.cancel_timeout,
                logger=self.service.logger,
                cancel_event=cancel_event,
            )
            self._worker = worker
            self._worker_model = model_id
            self._worker_voices.clear()
            return worker

    def _discard_worker(self) -> None:
        with self._lock:
            worker = self._worker
            self._worker = None
            self._worker_model = None
            self._worker_voices.clear()
        if worker is not None:
            worker.stop(timeout=max(1.0, self.service.config.cancel_timeout))

    def _ensure_voice(
        self, worker: WorkerProcess, voice_path: Path, cancel_event: threading.Event
    ) -> str:
        digest = _hash_file(voice_path, cancel_event=cancel_event)
        name = f"voice_{digest[:24]}"
        if name in self._worker_voices:
            return name
        if cancel_event.is_set():
            raise WorkerCancelled("request cancelled before adding voice")
        request_id = f"voice-{secrets.token_hex(10)}"
        worker.request(
            {"type": "add_voice", "id": request_id, "name": name, "path": self.service.runtime_path(voice_path, self._worker_model)},
            cancel_event,
        )
        self._worker_voices[name] = str(voice_path)
        return name


class _SingletonLock:
    """Cross-platform, process-held lock file for the standalone service."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.handle: Any = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open("a+b")
        try:
            if os.name == "nt":
                import msvcrt

                self.handle.seek(0)
                self.handle.write(b"0")
                self.handle.flush()
                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.release()
            if getattr(exc, "errno", None) in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                raise ServiceBusy("another Drama 3 service is already running") from exc
            raise

    def release(self) -> None:
        if self.handle is None:
            return
        with contextlib.suppress(OSError, IOError):
            if os.name == "nt":
                import msvcrt

                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
        with contextlib.suppress(OSError):
            self.handle.close()
        self.handle = None

    def __enter__(self) -> _SingletonLock:
        self.acquire()
        return self

    def __exit__(self, *_: Any) -> None:
        self.release()


class Drama3Service:
    """The local HTTP service and its resident worker manager."""

    def __init__(self, config: ServiceConfig | None = None, **config_values: Any) -> None:
        if config is None:
            config = ServiceConfig.from_values(**config_values)
        if config.host != DEFAULT_HOST:
            raise ValueError("Drama3Service is loopback-only")
        self.config = config
        self.runtime_manifest = RuntimeManifest.load(config.runtime_manifest)
        self.config.data_root.mkdir(parents=True, exist_ok=True)
        (self.config.data_root / "logs").mkdir(parents=True, exist_ok=True)
        (self.config.data_root / "tmp").mkdir(parents=True, exist_ok=True)
        (self.config.data_root / "voices").mkdir(parents=True, exist_ok=True)
        self.logger = logging.getLogger(f"drama3.service.{id(self)}")
        self.logger.setLevel(logging.INFO)
        self.logger.propagate = False
        if not self.logger.handlers:
            handler = logging.FileHandler(self.config.data_root / "logs" / "service.log", encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
            self.logger.addHandler(handler)
        self.voice_cache = VoiceCache(self)
        self.manager = SynthesisManager(self)
        self._http_server: _Drama3HTTPServer | None = None
        self._server_thread: threading.Thread | None = None
        self._singleton_lock: _SingletonLock | None = None
        self._stop = threading.Event()
        self._log_counter = 0
        self._log_lock = threading.Lock()

    @property
    def address(self) -> tuple[str, int]:
        if self._http_server is not None:
            host, port = self._http_server.server_address[:2]
            return str(host), int(port)
        return self.config.host, self.config.port

    def model_path(self, model_id: str) -> Path:
        canonical = canonical_model_id(model_id)
        path = (self.config.model_root / MODEL_FILENAMES[canonical]).resolve()
        try:
            info = path.stat()
        except OSError as exc:
            raise ModelUnavailable(f"model file is missing: {path.name}") from exc
        if not stat.S_ISREG(info.st_mode) or path.suffix.lower() != ".gguf":
            raise ModelUnavailable(f"model file is not a regular GGUF file: {path.name}")
        sidecar = path.with_name(path.name + ".json")
        try:
            sidecar_info = sidecar.stat()
        except OSError as exc:
            raise ModelUnavailable(f"model sidecar is missing: {sidecar.name}") from exc
        if not stat.S_ISREG(sidecar_info.st_mode):
            raise ModelUnavailable(f"model sidecar is not a regular file: {sidecar.name}")
        return path

    def runtime_path(self, path: Path, model_id: str | None) -> str:
        if model_id is None:
            raise ModelUnavailable("worker model is not selected")
        runtime = self.runtime_manifest.for_model(model_id)
        return _path_for_runtime(path, runtime.path_style)

    def _runtime_environment(self, runtime: RuntimeModel) -> dict[str, str]:
        env = os.environ.copy()
        for key, value in runtime.env.items():
            env[key] = _transform_manifest_value(value, runtime.path_style)
        env["SPEECH_NO_UPDATE_CHECK"] = "1"
        env["NO_COLOR"] = "1"
        owned_tmp = str(self.config.data_root / "tmp")
        if runtime.path_style == "wsl":
            owned_tmp = _path_for_runtime(owned_tmp, runtime.path_style)
        env["TEMP"] = owned_tmp
        env["TMP"] = owned_tmp
        env["TMPDIR"] = owned_tmp
        return env

    def _command_prefix(self, runtime: RuntimeModel) -> list[str]:
        prefix: list[str] = []
        for index, item in enumerate(runtime.argv):
            # argv[0] is the launcher itself (often wsl.exe), never a model or
            # reference path.  Other argv entries can carry local paths.
            prefix.append(item if index == 0 else _transform_manifest_value(item, runtime.path_style))
        if runtime.path_style == "wsl" and Path(prefix[0]).name.lower() in {"wsl", "wsl.exe"}:
            # wsl.exe does not promise that arbitrary Windows environment
            # variables are visible inside the selected distro.  Inject the
            # manifest values and service-owned temp paths as argv assignments
            # to ``env``; this avoids a shell and works with --exec/-- forms.
            runtime_env = self._runtime_environment(runtime)
            keys = list(runtime.env)
            keys.extend(key for key in ("SPEECH_NO_UPDATE_CHECK", "NO_COLOR", "TEMP", "TMP", "TMPDIR") if key not in keys)
            assignments = [
                f"{key}={_transform_manifest_value(runtime_env[key], runtime.path_style)}"
                for key in keys
                if key in runtime_env and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key)
            ]
            marker = max((index for index, item in enumerate(prefix) if item in {"--", "--exec", "-e"}), default=-1)
            if marker >= 0:
                prefix[marker + 1 : marker + 1] = ["env", *assignments]
            elif len(prefix) > 1:
                # Some launchers omit --exec and put the Linux executable as
                # the final prefix token (``wsl.exe -d Ubuntu speech``).
                prefix[-1:-1] = ["env", *assignments]
            else:
                prefix.extend(["--", "env", *assignments])
        return prefix

    def _worker_command(self, model_id: str, runtime: RuntimeModel, model_path: Path) -> list[str]:
        command = self._command_prefix(runtime)
        command.extend(["worker", _path_for_runtime(model_path, runtime.path_style), "--device", runtime.device])
        if model_id == "drama3-small" and runtime.device == "CUDA0":
            command.append("--experts-on-cpu=false")
        return command

    def _voice_command(
        self,
        model_id: str,
        references: Sequence[tuple[Path, str]],
        temporary: Path,
    ) -> list[str]:
        runtime = self.runtime_manifest.for_model(model_id)
        command = self._command_prefix(runtime)
        command.extend(["voice", _path_for_runtime(self.model_path(model_id), runtime.path_style)])
        for path, transcript in references:
            command.extend(
                [
                    _path_for_runtime(path, runtime.path_style),
                    "--transcript",
                    transcript,
                ]
            )
        # Voice extraction defaults to the speech.cpp CPU codec encoder. Do
        # not allocate a second copy of a resident CUDA model while preparing
        # a voice; the runtime's device flag is for the resident worker only.
        command.append(_path_for_runtime(temporary, runtime.path_style))
        return command

    def _new_log_path(self, model_id: str, purpose: str) -> Path:
        with self._log_lock:
            self._log_counter += 1
            counter = self._log_counter
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", model_id)
        return self.config.data_root / "logs" / f"{purpose}-{safe}-{int(time.time())}-{counter}.log"

    def _run_external(
        self,
        command: Sequence[str],
        cancel_event: threading.Event,
        *,
        purpose: str,
        model_id: str,
        timeout: float = 600.0,
    ) -> None:
        runtime = self.runtime_manifest.for_model(model_id)
        # The runtime is selected by the same model id used to construct the
        # command. Voice builds never need a second resident worker.
        env = self._runtime_environment(runtime)
        log_path = self._new_log_path(model_id, purpose)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("ab") as log_handle:
            log_handle.write((json.dumps(list(command), ensure_ascii=False) + "\n").encode("utf-8"))
            log_handle.flush()
            try:
                process = subprocess.Popen(
                    list(command),
                    stdin=subprocess.DEVNULL,
                    stdout=log_handle,
                    stderr=subprocess.STDOUT,
                    env=env,
                    shell=False,
                    bufsize=0,
                    **_process_creation_kwargs(),
                )
            except OSError as exc:
                raise ExternalProcessError(f"could not start speech voice: {exc}") from exc
            started = time.monotonic()
            while True:
                result = process.poll()
                if result is not None:
                    if result != 0:
                        raise ExternalProcessError(f"speech voice exited with code {result}")
                    return
                if cancel_event.is_set():
                    _terminate_process_tree(process)
                    raise WorkerCancelled("request cancelled while preparing voice")
                if time.monotonic() - started > timeout:
                    _terminate_process_tree(process)
                    raise ExternalProcessError("speech voice timed out")
                time.sleep(0.05)

    def _models_payload(self) -> dict[str, Any]:
        data: list[dict[str, Any]] = []
        for model_id in MODEL_IDS:
            error: str | None = None
            try:
                runtime = self.runtime_manifest.for_model(model_id)
                if model_id in {"drama3-q4_k", "drama3-q5_k"} and runtime.device == "CUDA0":
                    raise ModelUnavailable(f"{model_id} supports Vulkan0 or CPU only")
                self.model_path(model_id)
                available = True
                device = runtime.device
            except Drama3Error as exc:
                available, device, error = False, None, str(exc)
            data.append(
                {
                    "id": model_id,
                    "object": "model",
                    "owned_by": "irodori-studio",
                    "available": available,
                    "installed": available,
                    "status": "installed" if available else "missing",
                    "error": error,
                    "device": device,
                }
            )
        return {"object": "list", "data": data}

    def _validate_audio_request(self, raw: Any, request_id: str) -> SynthesisJob:
        if not isinstance(raw, dict):
            raise BadRequest("request body must be a JSON object")
        model_id = canonical_model_id(raw.get("model"))
        text = raw.get("input")
        if not isinstance(text, str) or not text.strip():
            raise BadRequest("input must be a non-empty string")
        if len(text) > MAX_INPUT_CHARS:
            raise BadRequest("input is too long")
        voice = raw.get("voice", "none")
        if voice != "none":
            voice_path = _validate_regular_file(
                voice, label="voice", suffixes=(".voice.gguf",)
            )
            voice = str(voice_path)
        refs_raw = raw.get("reference_wavs", [])
        if not isinstance(refs_raw, list) or len(refs_raw) > MAX_REFERENCES:
            raise BadRequest(f"reference_wavs must be a list of at most {MAX_REFERENCES} items")
        references: list[tuple[Path, str]] = []
        for index, item in enumerate(refs_raw):
            if not isinstance(item, dict):
                raise BadRequest(f"reference_wavs[{index}] must be an object")
            reference_path = _validate_regular_file(
                item.get("path"), label=f"reference_wavs[{index}].path", suffixes=(".wav",)
            )
            transcript = item.get("transcript")
            if not isinstance(transcript, str) or not transcript.strip():
                raise BadRequest(f"reference_wavs[{index}].transcript is mandatory")
            references.append((reference_path, transcript))
        if references and voice != "none":
            raise BadRequest("voice and reference_wavs cannot be used together")
        options: dict[str, Any] = {}
        if "seed" in raw:
            seed = raw["seed"]
            if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= 2**53 - 1:
                raise BadRequest("seed must be an integer between 0 and 2^53-1")
            options["seed"] = seed
        if "temperature" in raw:
            temperature = raw["temperature"]
            if isinstance(temperature, bool) or not isinstance(temperature, (int, float)):
                raise BadRequest("temperature must be a positive number")
            temperature = float(temperature)
            if not math.isfinite(temperature) or temperature <= 0:
                raise BadRequest("temperature must be a positive number")
            options["temperature"] = temperature
        if "top_k" in raw:
            top_k = raw["top_k"]
            if isinstance(top_k, bool) or not isinstance(top_k, int) or not 1 <= top_k <= 4097:
                raise BadRequest("top_k must be an integer from 1 to 4097")
            options["top_k"] = top_k
        if "top_p" in raw:
            top_p = raw["top_p"]
            if isinstance(top_p, bool) or not isinstance(top_p, (int, float)):
                raise BadRequest("top_p must be between 0 and 1")
            top_p = float(top_p)
            if not math.isfinite(top_p) or not 0 < top_p <= 1:
                raise BadRequest("top_p must be between 0 and 1")
            options["top_p"] = top_p
        response_format = raw.get("response_format", "wav")
        if response_format not in {"wav", "pcm"}:
            raise BadRequest("response_format must be wav or pcm")
        # Resolve model/runtime availability before queuing so malformed
        # deployments fail fast without starting a worker.
        runtime = self.runtime_manifest.for_model(model_id)
        if model_id in {"drama3-q4_k", "drama3-q5_k"} and runtime.device == "CUDA0":
            raise ModelUnavailable(f"{model_id} supports Vulkan0 or CPU only")
        self.model_path(model_id)
        return SynthesisJob(
            request_id=request_id,
            model_id=model_id,
            text=text,
            voice=voice,
            references=tuple(references),
            options=options,
        )

    def _encode_wav(self, pcm: bytes) -> bytes:
        output = BytesIO()
        with wave.open(output, "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(SAMPLE_RATE)
            handle.writeframes(pcm)
        return output.getvalue()

    def _origin_allowed(self, origin: str | None) -> bool:
        if not origin:
            return True
        parsed = urlsplit(origin)
        if parsed.scheme not in {"http", "https"} or parsed.hostname not in {"127.0.0.1", "localhost"}:
            return False
        # No CORS is emitted.  A browser caller can still use a loopback
        # origin, while an arbitrary web page cannot turn this into a proxy.
        return True

    def start_background(self) -> tuple[str, int]:
        if self._http_server is not None:
            return self.address
        self._stop.clear()
        singleton = _SingletonLock(self.config.data_root / "service.lock")
        singleton.acquire()
        self._singleton_lock = singleton
        self.manager.start()
        try:
            server = _Drama3HTTPServer((DEFAULT_HOST, self.config.port), _Drama3Handler, self)
            self._http_server = server
            self._server_thread = threading.Thread(target=server.serve_forever, name="drama3-http", daemon=True)
            self._server_thread.start()
            return self.address
        except BaseException:
            self.manager.shutdown()
            singleton.release()
            self._singleton_lock = None
            raise

    def stop(self) -> None:
        self._stop.set()
        server = self._http_server
        self._http_server = None
        if server is not None:
            server.shutdown()
            server.server_close()
        thread = self._server_thread
        if thread is not None:
            thread.join(timeout=5.0)
        self._server_thread = None
        self.manager.shutdown()
        if self._singleton_lock is not None:
            self._singleton_lock.release()
            self._singleton_lock = None
        for handler in list(self.logger.handlers):
            handler.flush()
            handler.close()
            self.logger.removeHandler(handler)

    def serve_forever(self) -> None:
        lock = _SingletonLock(self.config.data_root / "service.lock")
        with lock:
            self.manager.start()
            server = _Drama3HTTPServer((DEFAULT_HOST, self.config.port), _Drama3Handler, self)
            self._http_server = server
            self.logger.info("service listening at http://%s:%s", DEFAULT_HOST, server.server_address[1])
            try:
                server.serve_forever(poll_interval=0.2)
            finally:
                server.server_close()
                self._http_server = None
                self.manager.shutdown()


class _Drama3HTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], handler_class: type[BaseHTTPRequestHandler], service: Drama3Service):
        self.service = service
        super().__init__(server_address, handler_class)

    def get_request(self) -> tuple[socket.socket, Any]:
        request, client_address = super().get_request()
        request.settimeout(max(1.0, self.service.config.request_timeout))
        return request, client_address


class _Drama3Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Drama3Service/1"
    sys_version = ""

    @property
    def service(self) -> Drama3Service:
        return self.server.service  # type: ignore[attr-defined]

    def log_message(self, format: str, *args: Any) -> None:
        self.service.logger.info("%s - %s", self.client_address[0], format % args)

    def _request_is_safe(self) -> bool:
        try:
            address = ipaddress.ip_address(self.client_address[0])
        except ValueError:
            self._send_error(HTTPStatus.FORBIDDEN, "unsafe_request", "loopback clients only")
            return False
        if not address.is_loopback:
            self._send_error(HTTPStatus.FORBIDDEN, "unsafe_request", "loopback clients only")
            return False
        host_header = self.headers.get("Host", "")
        host_name = host_header.rsplit(":", 1)[0].strip("[]").lower()
        if host_name not in {"127.0.0.1", "localhost"}:
            self._send_error(HTTPStatus.FORBIDDEN, "unsafe_host", "host must be loopback")
            return False
        origin = self.headers.get("Origin")
        if not self.service._origin_allowed(origin):
            self._send_error(HTTPStatus.FORBIDDEN, "unsafe_origin", "origin is not loopback")
            return False
        return True

    def _send_error(self, status: int | HTTPStatus, code: str, message: str) -> None:
        body = json.dumps(
            {"error": {"message": message, "type": "invalid_request_error", "code": code}},
            ensure_ascii=False,
        ).encode("utf-8")
        self.send_response(int(status))
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        with contextlib.suppress(BrokenPipeError, ConnectionResetError, OSError):
            self.wfile.write(body)
        self.close_connection = True

    def _send_json(self, body_object: Mapping[str, Any], status: int | HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(body_object, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(int(status))
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        with contextlib.suppress(BrokenPipeError, ConnectionResetError, OSError):
            self.wfile.write(body)
        self.close_connection = True

    def _send_audio(
        self, data: bytes, response_format: str, sample_rate: int, request_id: str | None = None
    ) -> None:
        content_type = "audio/wav" if response_format == "wav" else "audio/pcm"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Sample-Rate", str(sample_rate))
        if request_id is not None:
            self.send_header("X-Request-ID", request_id)
            self.send_header("X-Drama3-Request-Id", request_id)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, OSError):
            raise
        finally:
            self.close_connection = True

    def _read_json(self) -> Any:
        value = self.headers.get("Content-Length")
        if value is None:
            raise BadRequest("Content-Length is required")
        try:
            length = int(value)
        except ValueError as exc:
            raise BadRequest("Content-Length is invalid") from exc
        if length < 0 or length > MAX_BODY_BYTES:
            raise BadRequest(f"request body exceeds {MAX_BODY_BYTES} bytes")
        try:
            payload = self.rfile.read(length)
        except (OSError, TimeoutError) as exc:
            raise BadRequest("request body could not be read") from exc
        if len(payload) != length:
            raise BadRequest("request body was truncated")
        try:
            return json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BadRequest("request body must be UTF-8 JSON") from exc

    def _request_id(self, body: Any) -> str:
        values: list[str] = []
        for header in ("X-Request-ID", "X-Drama3-Request-Id"):
            value = self.headers.get(header)
            if value:
                values.append(_safe_request_id(value))
        if isinstance(body, dict) and body.get("request_id") is not None:
            values.append(_safe_request_id(body.get("request_id")))
        if values and any(value != values[0] for value in values[1:]):
            raise BadRequest("request_id and request headers disagree")
        return values[0] if values else f"req-{secrets.token_hex(12)}"

    def do_GET(self) -> None:  # noqa: N802
        if not self._request_is_safe():
            return
        path = urlsplit(self.path).path
        if path == "/health":
            self._send_json(self.service.manager.health())
            return
        if path == "/v1/models":
            self._send_json(self.service._models_payload())
            return
        self._send_error(HTTPStatus.NOT_FOUND, "not_found", "route not found")

    def do_POST(self) -> None:  # noqa: N802
        if not self._request_is_safe():
            return
        path = urlsplit(self.path).path
        try:
            body = self._read_json()
            if path == "/v1/audio/speech":
                self._handle_speech(body)
            elif path in {"/v1/load", "/v1/drama3/load"}:
                self._handle_load(body)
            elif path in {"/v1/cancel", "/v1/drama3/cancel"}:
                self._handle_cancel(body, canonical=path == "/v1/drama3/cancel")
            elif path == "/v1/drama3/unload":
                self._handle_unload(body)
            else:
                self._send_error(HTTPStatus.NOT_FOUND, "not_found", "route not found")
        except Drama3Error as exc:
            self._send_error(exc.status, exc.code, str(exc))
        except (BrokenPipeError, ConnectionResetError, OSError):
            # The disconnect monitor already marked an in-flight job where
            # possible; there is no response left to send.
            self.close_connection = True
        except Exception:
            self.service.logger.exception("unhandled HTTP request failure")
            self._send_error(HTTPStatus.INTERNAL_SERVER_ERROR, "internal_error", "internal service error")

    def _handle_load(self, body: Any) -> None:
        if not isinstance(body, dict):
            raise BadRequest("request body must be a JSON object")
        model_id = canonical_model_id(body.get("model"))
        self._send_json(self.service.manager.load(model_id))

    def _handle_cancel(self, body: Any, *, canonical: bool = False) -> None:
        if not isinstance(body, dict):
            raise BadRequest("request body must be a JSON object")
        if canonical:
            value = body.get("request_id")
        else:
            # Keep the original short alias, but accept the canonical body
            # member too so clients can retry a route without rewriting data.
            value = body.get("id", body.get("request_id"))
        request_id = _safe_request_id(value)
        if not self.service.manager.cancel(request_id):
            self._send_error(HTTPStatus.NOT_FOUND, "not_found", "request id is not active")
            return
        self._send_json({"ok": True, "request_id": request_id, "cancelled": True}, HTTPStatus.ACCEPTED)

    def _handle_unload(self, body: Any) -> None:
        if body not in ({}, None):
            raise BadRequest("unload request body must be an empty JSON object")
        self._send_json(self.service.manager.unload())

    def _handle_speech(self, body: Any) -> None:
        request_id = self._request_id(body)
        job = self.service._validate_audio_request(body, request_id)
        disconnect = threading.Event()
        monitor_stop = threading.Event()
        monitor = threading.Thread(
            target=self._monitor_disconnect,
            args=(disconnect, monitor_stop),
            name=f"drama3-disconnect-{request_id}",
            daemon=True,
        )
        self.service.manager.submit(job)
        monitor.start()
        try:
            deadline = time.monotonic() + max(1.0, self.service.config.request_timeout)
            while not job.done.wait(timeout=0.1):
                if disconnect.is_set():
                    job.cancel_event.set()
                if time.monotonic() >= deadline:
                    job.cancel_event.set()
                    raise WorkerError("synthesis request timed out", code="request_timeout")
            if job.error is not None:
                raise job.error
            assert job.result is not None
            response_format = body.get("response_format", "wav") if isinstance(body, dict) else "wav"
            payload = self.service._encode_wav(job.result) if response_format == "wav" else job.result
            if disconnect.is_set():
                return
            self._send_audio(payload, response_format, job.sample_rate, job.request_id)
        finally:
            monitor_stop.set()
            monitor.join(timeout=0.5)

    def _monitor_disconnect(self, disconnected: threading.Event, stop: threading.Event) -> None:
        connection = self.connection
        while not stop.wait(0.1):
            try:
                readable, _, _ = select.select([connection], [], [], 0)
            except (OSError, ValueError):
                disconnected.set()
                return
            if not readable:
                continue
            try:
                flags = getattr(socket, "MSG_PEEK", 0)
                data = connection.recv(1, flags)
            except (BlockingIOError, TimeoutError):
                continue
            except (ConnectionResetError, OSError):
                disconnected.set()
                return
            if data == b"":
                disconnected.set()
                return

    def do_OPTIONS(self) -> None:  # noqa: N802
        if not self._request_is_safe():
            return
        self._send_error(HTTPStatus.METHOD_NOT_ALLOWED, "method_not_allowed", "CORS is not enabled")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Loopback Drama 3 speech.cpp service")
    parser.add_argument("--runtime-manifest", required=True, type=Path)
    parser.add_argument("--model-root", required=True, type=Path)
    parser.add_argument("--data-root", type=Path, default=Path(__file__).resolve().parent / ".runtime")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--worker-start-timeout", type=float, default=600.0)
    parser.add_argument("--request-timeout", type=float, default=900.0)
    parser.add_argument("--cancel-timeout", type=float, default=3.0)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        config = ServiceConfig.from_values(
            runtime_manifest=args.runtime_manifest,
            model_root=args.model_root,
            data_root=args.data_root,
            host=args.host,
            port=args.port,
            worker_start_timeout=args.worker_start_timeout,
            request_timeout=args.request_timeout,
            cancel_timeout=args.cancel_timeout,
        )
        service = Drama3Service(config)
        service.serve_forever()
    except KeyboardInterrupt:
        return 0
    except (Drama3Error, ValueError) as exc:
        print(f"drama3: {exc}", file=sys.stderr)
        return 2
    return 0


__all__ = [
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "MODEL_IDS",
    "Drama3Service",
    "RuntimeManifest",
    "ServiceConfig",
    "canonical_model_id",
    "main",
]
