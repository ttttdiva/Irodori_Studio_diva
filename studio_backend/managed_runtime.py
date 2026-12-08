"""Fail-closed selection and staging policy for Studio-owned managed runtimes.

The legacy backend checkout `.venv` remains the default until an app-owned
candidate has been built, validated and explicitly activated by its marker.
External checkouts never consult that marker.
"""

from __future__ import annotations

import errno
import hashlib
import itertools
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from studio_backend.app_paths import studio_app_data_root

MANAGED_RUNTIME_ID = "cpython-3.11.17-pbs20261021"
MANAGED_PYTHON_VERSION = "3.11.17"
MANAGED_PYTHON_BUILD = "20261021"
MANAGED_PYTHON_BASE_NAME = "cpython-3.11.17-windows-x86_64-none"
MANAGED_PYTHON_EXE_SHA256 = "796c8c807826a84db23d12c280afa86012d7c12284d05b2382ccb7e41ed3cd31"
MANAGED_RUNTIME_TORCH_PROFILE = "cu128"
MANAGED_BACKEND_REVISION = "89f9d8fbd4d51ea019867ee1197725ede1df13c5"
MANAGED_CA_BUNDLE_SHA256 = "50f79f98dac192b20dbf73f35c56f0b0c557ab267ff5199d1117cc1180b70785"
MANAGED_CA_ROOT_COUNT = 120
MANAGED_BUILD_BACKEND_WHEEL_SHA256 = "70b18734b607bd1da571d097d236cfcfacaf01de45717d59e6e04b96877532e0"
MANAGED_REJECTED_CA_FINGERPRINTS = (
    "7dd78d5f4f13459a83dff9abbba62edbaf6f2d102bf257fd712f4d9f2746ed8d",
    "f2edaaff3d9b701fb4d14c9f285f8c0bad90fc3bcc1fa07d47f4718edaba34a5",
    "d7a7a0fb5d7e2731d771e9484ebcdef71d5f0c3e0a2948782bc83ee0ea699ef4",
    "86a1ecba089c4a8d3bbe2734c612ba341d813e043cf9e8a862cd5c57a36bbe6b",
)
MANAGED_RUNTIME_MANIFEST_PATH = Path(__file__).with_name("managed_runtime_artifacts.json")
MANAGED_ARTIFACT_MANIFEST_SHA256 = "e67a995f624f432890261fa249ef9ce2ef053e2cea42c8e33b896dc67e9caa27"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class ManagedRuntimePaths:
    runtime_root: Path
    base_directory: Path
    base_python: Path
    environment_directory: Path
    environment_python: Path
    manifest_path: Path
    active_marker_path: Path


@dataclass(frozen=True)
class BackendPythonSelection:
    mode: str
    runtime_id: str
    python: Path
    environment: Path
    candidate: bool
    manifest_sha256: str | None = None


@dataclass(frozen=True)
class ManagedRuntimeActivationSnapshot:
    """Exact activation marker bytes held while a Managed checkout is mutated."""

    marker_path: Path
    marker_bytes: bytes | None


@dataclass
class _TransitionLockState:
    thread_lock: threading.RLock
    owner_thread: int | None = None
    depth: int = 0
    stream: Any = None


_TRANSITION_LOCK_STATES: dict[str, _TransitionLockState] = {}
_TRANSITION_LOCK_STATES_GUARD = threading.Lock()


def _activation_marker_path(app_data_root: Path | None = None) -> Path:
    app_root = (app_data_root or studio_app_data_root()).expanduser().resolve()
    return app_root / "managed-runtimes" / "Irodori-TTS" / "active-runtime.json"


def _lock_os_file(stream: Any) -> None:
    if os.name == "nt":
        import msvcrt

        while True:
            stream.seek(0)
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
                return
            except OSError as exc:
                if exc.errno not in {errno.EACCES, errno.EDEADLK, errno.EAGAIN}:
                    raise
                time.sleep(0.05)
    else:
        import fcntl

        fcntl.flock(stream.fileno(), fcntl.LOCK_EX)


def _unlock_os_file(stream: Any) -> None:
    if os.name == "nt":
        import msvcrt

        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


@contextmanager
def managed_runtime_transition_lock(
    *,
    backend_mode: str,
    app_data_root: Path | None = None,
) -> Iterator[None]:
    """Serialize Managed runtime selection/mutation across threads and processes.

    External mode deliberately exits before resolving or creating any Managed path.
    Nested use in the same thread is reentrant while the OS lock remains held once.
    """

    if backend_mode == "external":
        yield
        return
    if backend_mode != "managed":
        raise ValueError(f"Unknown backend mode for managed runtime lock: {backend_mode!r}")

    marker_path = _activation_marker_path(app_data_root)
    runtime_root = marker_path.parent
    expected_parent = runtime_root.parent
    if os.path.normcase(str(expected_parent.resolve())) != os.path.normcase(str(expected_parent)):
        raise RuntimeError("Managed runtime lock parent resolves outside its app-owned path.")
    lock_path = runtime_root / "managed-transition.lock"
    key = os.path.normcase(str(lock_path.resolve(strict=False)))
    with _TRANSITION_LOCK_STATES_GUARD:
        state = _TRANSITION_LOCK_STATES.setdefault(key, _TransitionLockState(threading.RLock()))

    state.thread_lock.acquire()
    try:
        thread_id = threading.get_ident()
        if state.owner_thread == thread_id:
            state.depth += 1
        else:
            runtime_root.mkdir(parents=True, exist_ok=True)
            _ensure_runtime_root_owned(runtime_root)
            if lock_path.is_symlink():
                raise RuntimeError("Managed runtime lock file must not be a symbolic link.")
            stream = lock_path.open("a+b")
            try:
                stream.seek(0, os.SEEK_END)
                if stream.tell() == 0:
                    stream.write(b"\0")
                    stream.flush()
                    os.fsync(stream.fileno())
                _lock_os_file(stream)
            except BaseException:
                stream.close()
                raise
            state.owner_thread = thread_id
            state.depth = 1
            state.stream = stream
        try:
            yield
        finally:
            state.depth -= 1
            if state.depth == 0:
                stream = state.stream
                state.stream = None
                state.owner_thread = None
                if stream is not None:
                    try:
                        _unlock_os_file(stream)
                    finally:
                        stream.close()
    finally:
        state.thread_lock.release()


def _atomic_write_bytes(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _canonical_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _graph_sha256(distributions: list[tuple[str, str]]) -> str:
    graph = "".join(f"{_canonical_name(name)}=={version}\n" for name, version in sorted(distributions))
    return hashlib.sha256(graph.encode("utf-8")).hexdigest()


def load_managed_artifact_manifest() -> dict[str, Any]:
    try:
        raw = MANAGED_RUNTIME_MANIFEST_PATH.read_bytes()
        payload = json.loads(raw.decode("utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Managed runtime artifact manifest is missing or invalid: {exc}") from exc
    if hashlib.sha256(raw).hexdigest() != MANAGED_ARTIFACT_MANIFEST_SHA256:
        raise RuntimeError("Managed runtime artifact manifest does not match the pinned provenance hash.")
    artifacts = payload.get("artifacts")
    if payload.get("schemaVersion") != 1 or not isinstance(artifacts, list):
        raise RuntimeError("Managed runtime artifact manifest has an unsupported schema.")
    names: set[str] = set()
    graph: list[tuple[str, str]] = []
    for item in artifacts:
        if not isinstance(item, dict):
            raise RuntimeError("Managed runtime artifact manifest contains a malformed package record.")
        name = item.get("canonicalName")
        version = item.get("version")
        digest = item.get("sha256")
        if not isinstance(name, str) or not isinstance(version, str) or not isinstance(digest, str):
            raise RuntimeError("Managed runtime artifact manifest contains an incomplete package record.")
        canonical = _canonical_name(name)
        if canonical in names or canonical != name or not _SHA256_RE.fullmatch(digest):
            raise RuntimeError(f"Managed runtime artifact manifest has a duplicate or invalid package record: {name}")
        names.add(canonical)
        graph.append((canonical, version))
    expected_count = payload.get("packageCount")
    actual_graph = _graph_sha256(graph)
    if expected_count != len(artifacts) or expected_count != 160 or payload.get("packageGraphSha256") != actual_graph:
        raise RuntimeError("Managed runtime artifact manifest package graph does not match its recorded count/hash.")
    target = payload.get("target")
    if (
        not isinstance(target, dict)
        or target.get("pythonVersion") != MANAGED_PYTHON_VERSION
        or target.get("pythonBuild") != MANAGED_PYTHON_BUILD
        or target.get("backendRevision") != MANAGED_BACKEND_REVISION
        or target.get("torchBackend") != MANAGED_RUNTIME_TORCH_PROFILE
        or target.get("platform") != "win_amd64"
    ):
        raise RuntimeError("Managed runtime artifact manifest targets an unexpected Python build.")
    fixed_versions = {
        "certifi": "2026.10.19",
        "brotli": "1.2.1",
        "torch": "2.10.0+cu128",
        "torchaudio": "2.10.0+cu128",
        "dacvae": "1.0.0",
        "silentcipher": "1.0.5",
    }
    versions = {item["canonicalName"]: item["version"] for item in artifacts}
    if any(versions.get(name) != version for name, version in fixed_versions.items()):
        raise RuntimeError("Managed runtime artifact manifest does not preserve its security/runtime pins.")
    return payload


def managed_runtime_paths(
    profile: str,
    *,
    app_data_root: Path | None = None,
) -> ManagedRuntimePaths:
    if profile != MANAGED_RUNTIME_TORCH_PROFILE:
        raise RuntimeError(
            f"The staged Python {MANAGED_PYTHON_VERSION} candidate is only prepared for "
            f"the {MANAGED_RUNTIME_TORCH_PROFILE} profile; got {profile!r}."
        )
    app_root = (app_data_root or studio_app_data_root()).expanduser().resolve()
    runtime_root = app_root / "managed-runtimes" / "Irodori-TTS"
    base_directory = runtime_root / "python" / MANAGED_PYTHON_BASE_NAME
    environment_directory = runtime_root / "venvs" / MANAGED_RUNTIME_ID / profile
    return ManagedRuntimePaths(
        runtime_root=runtime_root,
        base_directory=base_directory,
        base_python=base_directory / "python.exe",
        environment_directory=environment_directory,
        environment_python=environment_directory / "Scripts" / "python.exe",
        manifest_path=runtime_root / "manifests" / MANAGED_RUNTIME_ID / f"{profile}.json",
        active_marker_path=runtime_root / "active-runtime.json",
    )


def _legacy_python(backend_root: Path) -> Path:
    scripts = "Scripts" if sys.platform == "win32" else "bin"
    executable = "python.exe" if sys.platform == "win32" else "python"
    return backend_root / ".venv" / scripts / executable


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _same_real_path(left: Path, right: Path) -> bool:
    try:
        return os.path.normcase(str(left.resolve(strict=True))) == os.path.normcase(str(right.resolve(strict=True)))
    except OSError:
        return False


def _ensure_path_inside(child: Path, parent: Path) -> None:
    try:
        child.resolve(strict=True).relative_to(parent.resolve(strict=True))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Managed candidate path resolves outside its app-owned runtime root: {child}") from exc


def _ensure_runtime_root_owned(runtime_root: Path) -> None:
    try:
        app_root = runtime_root.parents[1].resolve(strict=True)
        expected_parent = app_root / "managed-runtimes"
        parent_real = runtime_root.parent.resolve(strict=True)
        runtime_real = runtime_root.resolve(strict=True)
    except OSError as exc:
        raise RuntimeError(f"Managed candidate app-owned runtime root is unavailable: {runtime_root}") from exc
    expected_runtime = expected_parent / "Irodori-TTS"
    if os.path.normcase(str(parent_real)) != os.path.normcase(str(expected_parent)) or os.path.normcase(
        str(runtime_real)
    ) != os.path.normcase(str(expected_runtime)):
        raise RuntimeError("Managed candidate runtime root does not resolve to its dedicated app-owned path.")


def _read_pyvenv_home(path: Path) -> Path:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise RuntimeError(f"Managed candidate pyvenv.cfg is unreadable: {exc}") from exc
    for line in lines:
        key, separator, value = line.partition("=")
        if separator and key.strip().lower() == "home" and value.strip():
            return Path(value.strip())
    raise RuntimeError("Managed candidate pyvenv.cfg has no base runtime home.")


def _identity_probe(python: Path) -> dict[str, Any]:
    code = r'''import certifi, hashlib, importlib.metadata as md, json, re, ssl, sys
from pathlib import Path
canonical = lambda s: re.sub(r"[-_.]+", "-", s).lower()
items = sorted((canonical(d.metadata.get("Name", "")), d.version) for d in md.distributions())
graph = "".join(f"{name}=={version}\n" for name, version in items).encode()
bundle = Path(certifi.where())
context = ssl.create_default_context(cafile=str(bundle))
certs = context.get_ca_certs(binary_form=True)
print(json.dumps({"version":".".join(map(str, sys.version_info[:3])), "implementation":sys.implementation.name,
 "prefix":sys.prefix, "base_prefix":sys.base_prefix, "executable":sys.executable, "distribution_count":len(items),
 "package_graph_sha256":hashlib.sha256(graph).hexdigest(),
 "ca_bundle_path":str(bundle.resolve()), "ca_bundle_sha256":hashlib.sha256(bundle.read_bytes()).hexdigest(), "ca_root_count":len(certs),
 "tls_verify_mode":"CERT_REQUIRED" if context.verify_mode == ssl.CERT_REQUIRED else str(context.verify_mode),
 "tls_check_hostname":context.check_hostname,
 "present_rejected_fingerprints":sorted(hashlib.sha256(cert).hexdigest() for cert in certs
  if hashlib.sha256(cert).hexdigest() in {
   "7dd78d5f4f13459a83dff9abbba62edbaf6f2d102bf257fd712f4d9f2746ed8d",
   "f2edaaff3d9b701fb4d14c9f285f8c0bad90fc3bcc1fa07d47f4718edaba34a5",
   "d7a7a0fb5d7e2731d771e9484ebcdef71d5f0c3e0a2948782bc83ee0ea699ef4",
   "86a1ecba089c4a8d3bbe2734c612ba341d813e043cf9e8a862cd5c57a36bbe6b"})}))'''
    try:
        result = subprocess.run(
            [str(python), "-I", "-B", "-c", code],
            cwd=str(python.parent),
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60.0,
        )
        return json.loads(result.stdout.strip().splitlines()[-1])
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired, json.JSONDecodeError, IndexError) as exc:
        raise RuntimeError(f"Managed candidate Python identity/graph/TLS probe failed: {exc}") from exc


def _validate_candidate(
    paths: ManagedRuntimePaths,
    *,
    profile: str,
    backend_revision: str | None,
    manifest_sha256: str,
    identity_reader: Any = _identity_probe,
) -> BackendPythonSelection:
    if sys.platform != "win32":
        raise RuntimeError("The staged managed Python candidate is supported only on Windows.")
    if profile != MANAGED_RUNTIME_TORCH_PROFILE:
        raise RuntimeError(f"No staged Python candidate is prepared for torch profile {profile!r}.")
    if not backend_revision or not re.fullmatch(r"[0-9a-f]{40}", backend_revision):
        raise RuntimeError("The managed backend revision cannot be verified for the staged runtime.")
    if not paths.manifest_path.is_file() or not paths.base_python.is_file() or not paths.environment_python.is_file():
        raise RuntimeError("The active managed runtime marker points to an incomplete candidate.")
    _ensure_runtime_root_owned(paths.runtime_root)
    _ensure_path_inside(paths.manifest_path, paths.runtime_root)
    _ensure_path_inside(paths.base_directory, paths.runtime_root)
    _ensure_path_inside(paths.environment_directory, paths.runtime_root)
    _ensure_path_inside(paths.base_python, paths.base_directory)
    _ensure_path_inside(paths.environment_python, paths.environment_directory)
    if _sha256_file(paths.manifest_path) != manifest_sha256:
        raise RuntimeError("The managed runtime manifest does not match the active marker hash.")
    try:
        manifest = json.loads(paths.manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"The managed runtime manifest is invalid: {exc}") from exc
    expected = load_managed_artifact_manifest()
    if backend_revision != expected["target"].get("backendRevision"):
        raise RuntimeError("The managed runtime artifact manifest is not prepared for the current backend revision.")
    expected_graph = expected["packageGraphSha256"]
    expected_fields = {
        "schemaVersion": 1,
        "runtimeId": MANAGED_RUNTIME_ID,
        "torchBackend": profile,
        "backendRevision": backend_revision,
        "pythonVersion": MANAGED_PYTHON_VERSION,
        "pythonBuild": MANAGED_PYTHON_BUILD,
        "baseExecutableSha256": MANAGED_PYTHON_EXE_SHA256,
        "artifactManifestSha256": MANAGED_ARTIFACT_MANIFEST_SHA256,
        "packageCount": expected["packageCount"],
        "packageGraphSha256": expected_graph,
        "caBundleSha256": MANAGED_CA_BUNDLE_SHA256,
        "caRootCount": MANAGED_CA_ROOT_COUNT,
        "tlsVerifyMode": "CERT_REQUIRED",
        "tlsCheckHostname": True,
        "rejectedCertificateFingerprintsAbsent": list(MANAGED_REJECTED_CA_FINGERPRINTS),
    }
    for key, value in expected_fields.items():
        if manifest.get(key) != value:
            raise RuntimeError(f"The managed runtime manifest has an unexpected {key} value.")

    build_file = paths.base_directory / "BUILD"
    _ensure_path_inside(build_file, paths.base_directory)
    if not build_file.is_file() or build_file.read_text(encoding="ascii").strip() != MANAGED_PYTHON_BUILD:
        raise RuntimeError("The managed Python base BUILD file does not match the pinned PBS build.")
    build_hash = _sha256_file(build_file)
    if manifest.get("baseBuildFileSha256") != build_hash:
        raise RuntimeError("The managed Python base BUILD file hash does not match its candidate manifest.")
    if _sha256_file(paths.base_python) != MANAGED_PYTHON_EXE_SHA256:
        raise RuntimeError("The managed Python base executable hash does not match the pinned runtime.")
    pyvenv_home = _read_pyvenv_home(paths.environment_directory / "pyvenv.cfg")
    if not _same_real_path(pyvenv_home, paths.base_directory):
        raise RuntimeError("The managed candidate venv resolves to an unexpected Python base.")

    identity = identity_reader(paths.environment_python)
    prefix = Path(str(identity.get("prefix", "")))
    base_prefix = Path(str(identity.get("base_prefix", "")))
    if identity.get("implementation") != "cpython" or identity.get("version") != MANAGED_PYTHON_VERSION:
        raise RuntimeError("The managed candidate reports an unexpected Python implementation/version.")
    if not _same_real_path(prefix, paths.environment_directory) or not _same_real_path(base_prefix, paths.base_directory):
        raise RuntimeError("The managed candidate Python reports an unexpected venv/base prefix.")
    if not _same_real_path(Path(str(identity.get("executable", ""))), paths.environment_python):
        raise RuntimeError("The managed candidate Python reports an unexpected executable path.")
    for key in (
        "distribution_count", "package_graph_sha256", "ca_bundle_sha256", "ca_root_count",
        "tls_verify_mode", "tls_check_hostname",
    ):
        if identity.get(key) != {
            "distribution_count": expected["packageCount"],
            "package_graph_sha256": expected_graph,
            "ca_bundle_sha256": MANAGED_CA_BUNDLE_SHA256,
            "ca_root_count": MANAGED_CA_ROOT_COUNT,
            "tls_verify_mode": "CERT_REQUIRED",
            "tls_check_hostname": True,
        }[key]:
            raise RuntimeError(f"The managed candidate runtime check failed for {key}.")
    if identity.get("present_rejected_fingerprints") != []:
        raise RuntimeError("A rejected certificate fingerprint is present in the candidate CA bundle.")
    _ensure_path_inside(Path(str(identity.get("ca_bundle_path", ""))), paths.environment_directory)
    return BackendPythonSelection(
        mode="managed-candidate",
        runtime_id=MANAGED_RUNTIME_ID,
        python=paths.environment_python,
        environment=paths.environment_directory,
        candidate=True,
        manifest_sha256=manifest_sha256,
    )


def write_managed_candidate_manifest(
    *,
    profile: str,
    backend_revision: str,
    app_data_root: Path | None = None,
    identity_reader: Any = _identity_probe,
) -> Path:
    """Record a candidate only after its base, graph, venv and TLS checks pass."""
    paths = managed_runtime_paths(profile, app_data_root=app_data_root)
    if not re.fullmatch(r"[0-9a-f]{40}", backend_revision):
        raise RuntimeError("The managed backend revision is not a full Git SHA.")
    expected = load_managed_artifact_manifest()
    if backend_revision != expected["target"].get("backendRevision"):
        raise RuntimeError("The managed runtime artifact manifest is not prepared for this backend revision.")
    if not paths.base_python.is_file() or not paths.environment_python.is_file():
        raise RuntimeError("The staged managed runtime base or environment is incomplete.")
    _ensure_runtime_root_owned(paths.runtime_root)
    _ensure_path_inside(paths.base_directory, paths.runtime_root)
    _ensure_path_inside(paths.environment_directory, paths.runtime_root)
    build_file = paths.base_directory / "BUILD"
    _ensure_path_inside(build_file, paths.base_directory)
    if not build_file.is_file() or build_file.read_text(encoding="ascii").strip() != MANAGED_PYTHON_BUILD:
        raise RuntimeError("The managed Python base BUILD file does not match the pinned PBS build.")
    build_hash = _sha256_file(build_file)
    if _sha256_file(paths.base_python) != MANAGED_PYTHON_EXE_SHA256:
        raise RuntimeError("The managed Python base executable hash does not match the pinned runtime.")
    if not _same_real_path(_read_pyvenv_home(paths.environment_directory / "pyvenv.cfg"), paths.base_directory):
        raise RuntimeError("The staged managed venv resolves to an unexpected Python base.")
    identity = identity_reader(paths.environment_python)
    expected_identity = {
        "version": MANAGED_PYTHON_VERSION,
        "implementation": "cpython",
        "distribution_count": expected["packageCount"],
        "package_graph_sha256": expected["packageGraphSha256"],
        "ca_bundle_sha256": MANAGED_CA_BUNDLE_SHA256,
        "ca_root_count": MANAGED_CA_ROOT_COUNT,
        "tls_verify_mode": "CERT_REQUIRED",
        "tls_check_hostname": True,
        "present_rejected_fingerprints": [],
    }
    for key, value in expected_identity.items():
        if identity.get(key) != value:
            raise RuntimeError(f"The staged managed candidate failed {key} validation.")
    if not _same_real_path(Path(str(identity.get("prefix", ""))), paths.environment_directory) or not _same_real_path(
        Path(str(identity.get("base_prefix", ""))), paths.base_directory
    ):
        raise RuntimeError("The staged managed Python reports an unexpected venv/base prefix.")
    if not _same_real_path(Path(str(identity.get("executable", ""))), paths.environment_python):
        raise RuntimeError("The staged managed Python reports an unexpected executable path.")
    _ensure_path_inside(Path(str(identity.get("ca_bundle_path", ""))), paths.environment_directory)
    if paths.manifest_path.exists():
        raise RuntimeError(f"Preserving an existing candidate manifest; refusing overwrite: {paths.manifest_path}")
    payload = {
        "schemaVersion": 1,
        "runtimeId": MANAGED_RUNTIME_ID,
        "torchBackend": profile,
        "backendRevision": backend_revision,
        "pythonVersion": MANAGED_PYTHON_VERSION,
        "pythonBuild": MANAGED_PYTHON_BUILD,
        "baseExecutableSha256": MANAGED_PYTHON_EXE_SHA256,
        "artifactManifestSha256": MANAGED_ARTIFACT_MANIFEST_SHA256,
        "baseBuildFileSha256": build_hash,
        "packageCount": expected["packageCount"],
        "packageGraphSha256": expected["packageGraphSha256"],
        "caBundleSha256": MANAGED_CA_BUNDLE_SHA256,
        "caRootCount": MANAGED_CA_ROOT_COUNT,
        "tlsVerifyMode": "CERT_REQUIRED",
        "tlsCheckHostname": True,
        "rejectedCertificateFingerprintsAbsent": list(MANAGED_REJECTED_CA_FINGERPRINTS),
    }
    paths.manifest_path.parent.mkdir(parents=True, exist_ok=True)
    _ensure_path_inside(paths.manifest_path.parent, paths.runtime_root)
    with paths.manifest_path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    return paths.manifest_path


def validate_managed_candidate(
    *,
    profile: str,
    backend_revision: str | None,
    app_data_root: Path | None = None,
    identity_reader: Any = _identity_probe,
) -> BackendPythonSelection:
    paths = managed_runtime_paths(profile, app_data_root=app_data_root)
    if not paths.manifest_path.is_file():
        raise RuntimeError("The staged managed runtime candidate manifest is missing.")
    digest = _sha256_file(paths.manifest_path)
    return _validate_candidate(
        paths,
        profile=profile,
        backend_revision=backend_revision,
        manifest_sha256=digest,
        identity_reader=identity_reader,
    )


def _activate_managed_candidate_locked(
    *,
    profile: str,
    backend_revision: str,
    app_data_root: Path | None = None,
    identity_reader: Any = _identity_probe,
) -> BackendPythonSelection:
    """Validate a completed app-owned candidate and atomically select it."""
    paths = managed_runtime_paths(profile, app_data_root=app_data_root)
    digest = _sha256_file(paths.manifest_path) if paths.manifest_path.is_file() else ""
    selection = _validate_candidate(
        paths,
        profile=profile,
        backend_revision=backend_revision,
        manifest_sha256=digest,
        identity_reader=identity_reader,
    )
    marker = {
        "schemaVersion": 1,
        "runtimeId": MANAGED_RUNTIME_ID,
        "torchBackend": profile,
        "backendRevision": backend_revision,
        "manifestSha256": digest,
    }
    paths.runtime_root.mkdir(parents=True, exist_ok=True)
    marker_bytes = (json.dumps(marker, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    _atomic_write_bytes(paths.active_marker_path, marker_bytes)
    return selection


def activate_managed_candidate(
    *,
    profile: str,
    backend_revision: str,
    app_data_root: Path | None = None,
    identity_reader: Any = _identity_probe,
) -> BackendPythonSelection:
    with managed_runtime_transition_lock(backend_mode="managed", app_data_root=app_data_root):
        return _activate_managed_candidate_locked(
            profile=profile,
            backend_revision=backend_revision,
            app_data_root=app_data_root,
            identity_reader=identity_reader,
        )


def _begin_managed_runtime_transition_locked(
    managed_root: Path,
    *,
    profile: str,
    backend_revision: str | None,
    app_data_root: Path | None = None,
    identity_reader: Any = _identity_probe,
) -> ManagedRuntimeActivationSnapshot:
    """Validate and atomically deactivate an active candidate before checkout mutation.

    The exact marker bytes stay in memory for the caller's rollback transaction. If
    the process is interrupted after unlinking, the marker remains absent and normal
    selection safely returns to the checkout's legacy venv.
    """

    marker_path = _activation_marker_path(app_data_root)
    if not marker_path.exists():
        return ManagedRuntimeActivationSnapshot(marker_path=marker_path, marker_bytes=None)
    runtime_root = marker_path.parent
    _ensure_path_inside(marker_path, runtime_root)
    try:
        marker_bytes = marker_path.read_bytes()
    except OSError as exc:
        raise RuntimeError(f"The active managed runtime marker cannot be preserved: {exc}") from exc
    selection = select_managed_python(
        managed_root,
        profile=profile,
        backend_revision=backend_revision,
        app_data_root=app_data_root,
        identity_reader=identity_reader,
    )
    if not selection.candidate:
        raise RuntimeError("The active managed runtime marker did not select a validated candidate.")
    try:
        current = marker_path.read_bytes()
    except OSError as exc:
        raise RuntimeError(f"The active managed runtime marker changed during transition: {exc}") from exc
    if current != marker_bytes:
        raise RuntimeError("The active managed runtime marker changed during transition.")
    marker_path.unlink()
    return ManagedRuntimeActivationSnapshot(marker_path=marker_path, marker_bytes=marker_bytes)


def begin_managed_runtime_transition(
    managed_root: Path,
    *,
    profile: str,
    backend_revision: str | None,
    app_data_root: Path | None = None,
    identity_reader: Any = _identity_probe,
) -> ManagedRuntimeActivationSnapshot:
    with managed_runtime_transition_lock(backend_mode="managed", app_data_root=app_data_root):
        return _begin_managed_runtime_transition_locked(
            managed_root,
            profile=profile,
            backend_revision=backend_revision,
            app_data_root=app_data_root,
            identity_reader=identity_reader,
        )


def _restore_managed_runtime_activation_locked(
    snapshot: ManagedRuntimeActivationSnapshot,
    *,
    profile: str,
    backend_revision: str | None,
    app_data_root: Path | None = None,
    identity_reader: Any = _identity_probe,
) -> bool:
    """Restore a saved candidate marker only when it still matches a full validation."""

    marker_bytes = snapshot.marker_bytes
    if marker_bytes is None:
        return False
    marker_path = _activation_marker_path(app_data_root)
    if os.path.normcase(str(marker_path.resolve())) != os.path.normcase(str(snapshot.marker_path.resolve())):
        return False
    try:
        marker = json.loads(marker_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False
    expected_keys = {"schemaVersion", "runtimeId", "torchBackend", "backendRevision", "manifestSha256"}
    if (
        not isinstance(marker, dict)
        or set(marker) != expected_keys
        or marker.get("schemaVersion") != 1
        or marker.get("runtimeId") != MANAGED_RUNTIME_ID
        or marker.get("torchBackend") != profile
        or marker.get("backendRevision") != backend_revision
    ):
        return False
    digest = marker.get("manifestSha256")
    if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
        return False
    try:
        paths = managed_runtime_paths(profile, app_data_root=app_data_root)
        _validate_candidate(
            paths,
            profile=profile,
            backend_revision=backend_revision,
            manifest_sha256=digest,
            identity_reader=identity_reader,
        )
    except (OSError, RuntimeError):
        return False

    if marker_path.exists():
        try:
            return marker_path.read_bytes() == marker_bytes and select_managed_python(
                paths.runtime_root,
                profile=profile,
                backend_revision=backend_revision,
                app_data_root=app_data_root,
                identity_reader=identity_reader,
            ).candidate
        except (OSError, RuntimeError):
            return False
    _ensure_runtime_root_owned(paths.runtime_root)
    _atomic_write_bytes(marker_path, marker_bytes)
    try:
        select_managed_python(
            paths.runtime_root,
            profile=profile,
            backend_revision=backend_revision,
            app_data_root=app_data_root,
            identity_reader=identity_reader,
        )
        return True
    except RuntimeError:
        try:
            if marker_path.read_bytes() == marker_bytes:
                marker_path.unlink()
        except OSError:
            pass
        return False


def restore_managed_runtime_activation(
    snapshot: ManagedRuntimeActivationSnapshot,
    *,
    profile: str,
    backend_revision: str | None,
    app_data_root: Path | None = None,
    identity_reader: Any = _identity_probe,
) -> bool:
    with managed_runtime_transition_lock(backend_mode="managed", app_data_root=app_data_root):
        return _restore_managed_runtime_activation_locked(
            snapshot,
            profile=profile,
            backend_revision=backend_revision,
            app_data_root=app_data_root,
            identity_reader=identity_reader,
        )


def rollback_managed_candidate(
    managed_root: Path,
    *,
    profile: str,
    backend_revision: str,
    app_data_root: Path | None = None,
    identity_reader: Any = _identity_probe,
) -> BackendPythonSelection:
    """Select the preserved checkout venv by removing only a validated marker."""

    with managed_runtime_transition_lock(backend_mode="managed", app_data_root=app_data_root):
        marker_path = _activation_marker_path(app_data_root)
        if not marker_path.is_file():
            raise RuntimeError("There is no active managed candidate to roll back.")
        try:
            marker_bytes = marker_path.read_bytes()
        except OSError as exc:
            raise RuntimeError(f"The active managed runtime marker cannot be read: {exc}") from exc
        candidate = select_managed_python(
            managed_root,
            profile=profile,
            backend_revision=backend_revision,
            app_data_root=app_data_root,
            identity_reader=identity_reader,
        )
        if not candidate.candidate:
            raise RuntimeError("The active managed runtime marker did not select a validated candidate.")
        legacy_python = _legacy_python(managed_root)
        _ensure_path_inside(legacy_python, managed_root)
        if not legacy_python.is_file():
            raise RuntimeError("The Managed checkout legacy Python environment is missing.")
        try:
            if marker_path.read_bytes() != marker_bytes:
                raise RuntimeError("The active managed runtime marker changed during rollback.")
        except OSError as exc:
            raise RuntimeError(f"The active managed runtime marker changed during rollback: {exc}") from exc
        marker_path.unlink()
        return BackendPythonSelection(
            mode="legacy-managed",
            runtime_id="legacy-managed-venv",
            python=legacy_python,
            environment=managed_root / ".venv",
            candidate=False,
        )


def _select_managed_python_locked(
    managed_root: Path,
    *,
    profile: str,
    backend_revision: str | None = None,
    app_data_root: Path | None = None,
    identity_reader: Any = _identity_probe,
) -> BackendPythonSelection:
    app_root = (app_data_root or studio_app_data_root()).expanduser().resolve()
    runtime_root = app_root / "managed-runtimes" / "Irodori-TTS"
    marker_path = runtime_root / "active-runtime.json"
    if not marker_path.exists():
        return BackendPythonSelection(
            mode="legacy-managed",
            runtime_id="legacy-managed-venv",
            python=_legacy_python(managed_root),
            environment=managed_root / ".venv",
            candidate=False,
        )
    _ensure_path_inside(marker_path, runtime_root)
    paths = managed_runtime_paths(profile, app_data_root=app_data_root)
    try:
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"The active managed runtime marker is invalid: {exc}") from exc
    expected_keys = {"schemaVersion", "runtimeId", "torchBackend", "backendRevision", "manifestSha256"}
    if not isinstance(marker, dict) or set(marker) != expected_keys:
        raise RuntimeError("The active managed runtime marker has an unexpected schema.")
    if marker.get("schemaVersion") != 1 or marker.get("runtimeId") != MANAGED_RUNTIME_ID:
        raise RuntimeError("The active managed runtime marker selects an unsupported runtime.")
    if marker.get("torchBackend") != profile:
        raise RuntimeError("The active managed runtime profile does not match the selected Torch profile.")
    if marker.get("backendRevision") != backend_revision:
        raise RuntimeError("The active managed runtime was not validated for the current backend revision.")
    digest = marker.get("manifestSha256")
    if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
        raise RuntimeError("The active managed runtime marker has an invalid manifest hash.")
    return _validate_candidate(
        paths,
        profile=profile,
        backend_revision=backend_revision,
        manifest_sha256=digest,
        identity_reader=identity_reader,
    )


def select_managed_python(
    managed_root: Path,
    *,
    profile: str,
    backend_revision: str | None = None,
    app_data_root: Path | None = None,
    identity_reader: Any = _identity_probe,
) -> BackendPythonSelection:
    with managed_runtime_transition_lock(backend_mode="managed", app_data_root=app_data_root):
        return _select_managed_python_locked(
            managed_root,
            profile=profile,
            backend_revision=backend_revision,
            app_data_root=app_data_root,
            identity_reader=identity_reader,
        )


def select_backend_python(
    backend_mode: str,
    backend_root: Path,
    *,
    profile: str,
    backend_revision: str | None = None,
    app_data_root: Path | None = None,
    identity_reader: Any = _identity_probe,
) -> BackendPythonSelection:
    if backend_mode == "managed":
        return select_managed_python(
            backend_root,
            profile=profile,
            backend_revision=backend_revision,
            app_data_root=app_data_root,
            identity_reader=identity_reader,
        )
    if backend_mode != "external":
        raise RuntimeError(f"Unsupported Irodori-TTS backend mode: {backend_mode}")
    return BackendPythonSelection(
        mode="external",
        runtime_id="external-checkout-venv",
        python=_legacy_python(backend_root),
        environment=backend_root / ".venv",
        candidate=False,
    )


def require_legacy_managed_mutation(selection: BackendPythonSelection, operation: str) -> None:
    """Block old in-place sync/checkout flows while a separate candidate is active."""
    if selection.candidate:
        raise RuntimeError(
            f"Managed {operation} is blocked while the staged runtime is active; "
            "the candidate-aware staged update workflow is not enabled yet."
        )


def managed_candidate_uv_environment(
    runtime_root: Path,
    environment_directory: Path,
    *,
    parent: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Return a child-only uv environment; callers must never mutate os.environ."""
    result = dict(os.environ if parent is None else parent)
    for key in (
        "UV_INDEX", "UV_INDEX_URL", "UV_EXTRA_INDEX_URL", "UV_DEFAULT_INDEX", "UV_INSECURE_HOST",
        "UV_NO_VERIFY_HOSTS", "UV_FIND_LINKS", "UV_CONFIG_FILE", "UV_PROJECT", "UV_OFFLINE",
        "UV_PYTHON", "UV_PYTHON_CPYTHON_BUILD", "UV_PYTHON_DOWNLOADS_JSON_URL",
    ):
        result.pop(key, None)
    result.update({
        "UV_NO_CONFIG": "1",
        "UV_PYTHON_DOWNLOADS": "never",
        "UV_PYTHON_INSTALL_DIR": str(runtime_root / "python"),
        "UV_PROJECT_ENVIRONMENT": str(environment_directory),
    })
    return result


def managed_candidate_base_uv_environment(
    runtime_root: Path,
    *,
    parent: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Return a child-only exact-build environment for uv's official local mirror installer."""
    result = dict(os.environ if parent is None else parent)
    for key in (
        "UV_INDEX", "UV_INDEX_URL", "UV_EXTRA_INDEX_URL", "UV_DEFAULT_INDEX", "UV_INSECURE_HOST",
        "UV_NO_VERIFY_HOSTS", "UV_FIND_LINKS", "UV_CONFIG_FILE", "UV_PYTHON",
        "UV_PYTHON_DOWNLOADS_JSON_URL",
    ):
        result.pop(key, None)
    result.update({
        "UV_NO_CONFIG": "1",
        "UV_PYTHON_CPYTHON_BUILD": MANAGED_PYTHON_BUILD,
        "UV_PYTHON_DOWNLOADS": "automatic",
        "UV_PYTHON_INSTALL_DIR": str(runtime_root / "python"),
    })
    return result


def managed_candidate_uv_setup_plan(
    uv: str,
    profile: str,
    *,
    app_data_root: Path,
    verified_python_mirror: Path,
    final_wheelhouse: Path,
    hashed_requirements: Path,
    source_review_approved: bool = False,
) -> dict[str, Any]:
    """Describe, but do not execute, the offline candidate setup after native source review."""
    if not source_review_approved:
        raise RuntimeError("Native review of the five exact source archives is required before candidate setup.")
    paths = managed_runtime_paths(profile, app_data_root=app_data_root)
    if not verified_python_mirror.is_dir():
        raise RuntimeError("The verified official PBS local mirror is required.")
    if not final_wheelhouse.is_dir() or not hashed_requirements.is_file():
        raise RuntimeError("The final hash-checked wheelhouse and requirements manifest are required.")
    mirror_uri = verified_python_mirror.resolve().as_uri().rstrip("/") + "/"
    base_install_command = [
        uv, "python", "install", MANAGED_PYTHON_VERSION,
        "--install-dir", str(paths.runtime_root / "python"),
        "--no-bin", "--no-registry", "--no-config", "--no-cache", "--mirror", mirror_uri,
    ]
    venv_command = [
        uv, "venv", "--python", str(paths.base_python), "--no-python-downloads", "--no-config", "--no-cache",
        str(paths.environment_directory),
    ]
    install_command = [
        uv, "pip", "install", "--python", str(paths.environment_python), "--offline", "--no-index",
        "--find-links", str(final_wheelhouse), "--link-mode", "copy", "--require-hashes", "--no-deps",
        "--no-build", "--no-config", "--no-cache", "-r", str(hashed_requirements),
    ]
    check_command = [uv, "pip", "check", "--python", str(paths.environment_python), "--offline", "--no-config", "--no-cache"]
    return {
        "base": {"python": str(paths.base_python), "version": MANAGED_PYTHON_VERSION, "build": MANAGED_PYTHON_BUILD,
                 "executableSha256": MANAGED_PYTHON_EXE_SHA256},
        "environment": str(paths.environment_directory),
        "commands": [base_install_command, venv_command, install_command, check_command],
        "baseInstallChildEnvironment": managed_candidate_base_uv_environment(paths.runtime_root),
        "candidateChildEnvironment": managed_candidate_uv_environment(paths.runtime_root, paths.environment_directory),
        "mutatesBackendCheckout": False,
        "runsSourceBuildHooks": False,
    }


def _wheel_tag_supported(tag: str) -> bool:
    parts = tag.split("-")
    if len(parts) != 3:
        return False
    python_tag, abi_tag, platform_tag = parts
    if platform_tag not in {"any", "win_amd64"}:
        return False
    if python_tag in {"py3", "py2.py3"}:
        return abi_tag == "none"
    if python_tag == "py311":
        return abi_tag == "none"
    if python_tag == "cp311":
        return platform_tag == "win_amd64" and abi_tag in {"cp311", "abi3", "none"}
    match = re.fullmatch(r"cp(\d{2,3})", python_tag)
    return bool(
        match
        and int(match.group(1)) <= 311
        and abi_tag == "abi3"
        and platform_tag == "win_amd64"
    )


def _wheel_tags_supported(tags: list[str]) -> bool:
    if not tags:
        return False
    compatible_python3 = False
    for tag in tags:
        parts = tag.split("-")
        if len(parts) == 3 and parts[0] == "py2" and parts[1] == "none" and parts[2] in {"any", "win_amd64"}:
            continue
        if not _wheel_tag_supported(tag):
            return False
        if tag.startswith(("py2.py3-", "py3-", "py311-", "cp")):
            compatible_python3 = True
    return compatible_python3


def _inspect_wheel_metadata(path: Path, expected_tags: list[str]) -> tuple[str, str]:
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if len(names) > 250_000:
                raise RuntimeError(f"Wheel has an unreasonable member count: {path.name}")
            if len(names) != len(set(names)):
                raise RuntimeError(f"Wheel has duplicate member paths: {path.name}")
            for name in names:
                member_path = PurePosixPath(name)
                raw_parts = name.rstrip("/").split("/")
                if "\\" in name or member_path.is_absolute() or any(part in {"", ".", ".."} for part in raw_parts):
                    raise RuntimeError(f"Wheel has an unsafe member path: {path.name}: {name}")
                info = archive.getinfo(name)
                mode = (info.external_attr >> 16) & 0xFFFF
                if stat.S_ISLNK(mode):
                    raise RuntimeError(f"Wheel contains a symbolic link: {path.name}: {name}")
            metadata_paths = [
                name for name in names
                if len(PurePosixPath(name).parts) == 2
                and PurePosixPath(name).parts[0].endswith(".dist-info")
                and PurePosixPath(name).parts[1] == "METADATA"
            ]
            wheel_paths = [
                name for name in names
                if len(PurePosixPath(name).parts) == 2
                and PurePosixPath(name).parts[0].endswith(".dist-info")
                and PurePosixPath(name).parts[1] == "WHEEL"
            ]
            if len(metadata_paths) != 1 or len(wheel_paths) != 1:
                raise RuntimeError(f"Wheel must contain exactly one METADATA and WHEEL file: {path.name}")
            if archive.getinfo(metadata_paths[0]).file_size > 1024 * 1024 or archive.getinfo(wheel_paths[0]).file_size > 1024 * 1024:
                raise RuntimeError(f"Wheel metadata exceeds the inspection cap: {path.name}")
            metadata_bytes = archive.read(metadata_paths[0])
            wheel_bytes = archive.read(wheel_paths[0])
    except (OSError, zipfile.BadZipFile, KeyError) as exc:
        raise RuntimeError(f"Cannot inspect wheel metadata without extraction: {path.name}: {exc}") from exc
    if len(metadata_bytes) > 1024 * 1024 or len(wheel_bytes) > 1024 * 1024:
        raise RuntimeError(f"Wheel metadata exceeds the inspection cap: {path.name}")
    metadata_text = metadata_bytes.decode("utf-8", errors="strict")
    wheel_text = wheel_bytes.decode("utf-8", errors="strict")
    values: dict[str, str] = {}
    for line in metadata_text.splitlines():
        key, separator, value = line.partition(":")
        if separator and key.lower() in {"name", "version"}:
            values[key.lower()] = value.strip()
    actual_tags = [line.partition(":")[2].strip() for line in wheel_text.splitlines() if line.lower().startswith("tag:")]
    if not values.get("name") or not values.get("version") or not actual_tags:
        raise RuntimeError(f"Wheel metadata is missing Name, Version or Tag fields: {path.name}")

    def expand(tags: list[str]) -> set[str]:
        expanded: set[str] = set()
        for tag in tags:
            parts = tag.split("-")
            if len(parts) != 3:
                raise RuntimeError(f"Wheel has a malformed PEP 425 tag: {path.name}: {tag}")
            expanded.update("-".join(group) for group in itertools.product(*(part.split(".") for part in parts)))
        return expanded

    if expand(expected_tags) != expand(actual_tags):
        raise RuntimeError(f"Wheel metadata tags do not match the recorded wheel tags: {path.name}")
    if not _wheel_tags_supported(actual_tags):
        raise RuntimeError(f"Wheel is not compatible with CPython 3.11 / win_amd64: {path.name}")
    return _canonical_name(values["name"]), values["version"]


def write_managed_runtime_requirements(
    wheelhouse: Path,
    distribution_records: list[dict[str, Any]],
    destination: Path,
    *,
    source_review_approved: bool = False,
) -> Path:
    """Write an exact local-wheel-only hash requirements file after static native review."""
    if not source_review_approved:
        raise RuntimeError("Native review of the five exact source archives is required before candidate installation.")
    if not wheelhouse.is_dir():
        raise RuntimeError("The final wheel-only candidate wheelhouse is missing.")
    artifact_manifest = load_managed_artifact_manifest()
    expected = {item["canonicalName"]: item for item in artifact_manifest["artifacts"]}
    records_by_name: dict[str, dict[str, Any]] = {}
    for record in distribution_records:
        name = record.get("canonicalName")
        if not isinstance(name, str) or name in records_by_name:
            raise RuntimeError(f"Candidate wheel records contain a duplicate or invalid package: {name!r}")
        records_by_name[name] = record
    if set(records_by_name) != set(expected):
        missing = sorted(set(expected) - set(records_by_name))
        extra = sorted(set(records_by_name) - set(expected))
        raise RuntimeError(f"Candidate wheel records do not match the 160-package graph; missing={missing}, extra={extra}")

    wheelhouse_entries = list(wheelhouse.iterdir())
    if any(not path.is_file() for path in wheelhouse_entries):
        raise RuntimeError("The final candidate wheelhouse contains a non-file entry.")
    wheel_files = {path.name for path in wheelhouse_entries}
    expected_files: set[str] = set()
    output_lines = []
    for name in sorted(expected):
        plan_item = expected[name]
        record = records_by_name[name]
        version = record.get("version")
        filename = record.get("filename")
        digest = record.get("sha256")
        size = record.get("size")
        tags = record.get("wheelTags")
        if version != plan_item["version"] or not isinstance(filename, str) or Path(filename).name != filename or not filename.endswith(".whl"):
            raise RuntimeError(f"Candidate wheel does not match its pinned package/version: {name}")
        if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest) or not isinstance(size, int) or size < 1:
            raise RuntimeError(f"Candidate wheel record has invalid hash/size: {name}")
        if not isinstance(tags, list) or not tags or not all(isinstance(tag, str) for tag in tags):
            raise RuntimeError(f"Candidate wheel record has no tags: {name}")
        if plan_item["artifactKind"] == "wheel":
            for key in ("filename", "sha256", "size", "wheelTags"):
                if record.get(key) != plan_item.get(key if key != "sha256" else "sha256"):
                    raise RuntimeError(f"Verified runtime wheel differs from the portable artifact manifest: {name} ({key})")
        else:
            if record.get("sourceSha256") != plan_item["sha256"]:
                raise RuntimeError(f"Built wheel is not bound to the exact reviewed source archive: {name}")
            if record.get("buildBackendSha256") != MANAGED_BUILD_BACKEND_WHEEL_SHA256:
                raise RuntimeError(f"Built wheel did not use the pinned setuptools build backend: {name}")
        path = wheelhouse / filename
        if path.is_symlink():
            raise RuntimeError(f"Candidate wheelhouse entries must be regular files: {filename}")
        try:
            resolved_root = wheelhouse.resolve(strict=True)
            resolved_file = path.resolve(strict=True)
            resolved_file.relative_to(resolved_root)
        except (OSError, ValueError) as exc:
            raise RuntimeError(f"Candidate wheel path is missing or resolves outside its wheelhouse: {path}") from exc
        if _sha256_file(path) != digest or path.stat().st_size != size:
            raise RuntimeError(f"Candidate wheel bytes do not match their recorded hash/size: {filename}")
        actual_name, actual_version = _inspect_wheel_metadata(path, tags)
        if actual_name != name or actual_version != version:
            raise RuntimeError(f"Wheel METADATA name/version does not match its package record: {filename}")
        expected_files.add(filename)
        output_lines.append(f"{name}=={version} --hash=sha256:{digest}")

    if wheel_files != expected_files:
        raise RuntimeError(
            f"The final candidate wheelhouse must contain only its 160 recorded wheels; "
            f"unexpected={sorted(wheel_files - expected_files)}, missing={sorted(expected_files - wheel_files)}"
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise RuntimeError(f"Preserving an existing requirements file; refusing overwrite: {destination}")
    with destination.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write("\n".join(output_lines) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    return destination
