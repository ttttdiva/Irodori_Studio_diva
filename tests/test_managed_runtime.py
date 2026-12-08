"""Synthetic checks for app-owned managed runtime selection and staging policy."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

STUDIO_ROOT = Path(__file__).resolve().parents[1]
if str(STUDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDIO_ROOT))

from studio_backend import backend_manager as backend_manager_module  # noqa: E402
from studio_backend import diagnostics as diagnostics_module  # noqa: E402
from studio_backend import managed_runtime  # noqa: E402
from studio_backend.backend_manager import BackendManager  # noqa: E402
from studio_backend.studio_config import load_config, save_config  # noqa: E402

REVISION = "89f9d8fbd4d51ea019867ee1197725ede1df13c5"


class ManagedRuntimeTests(unittest.TestCase):
    def test_portable_artifact_manifest_matches_exact_160_distribution_graph(self) -> None:
        manifest = managed_runtime.load_managed_artifact_manifest()
        self.assertEqual(manifest["packageCount"], 160)
        self.assertEqual(len(manifest["artifacts"]), 160)
        self.assertEqual(
            manifest["packageGraphSha256"],
            "d7ef7fd9a6fd1ee7697c4f27b2413f5d40b6a1f761150c918203710fc11ea270",
        )
        self.assertEqual(manifest["target"]["backendRevision"], REVISION)
        self.assertEqual(
            sum(item["artifactKind"] == "wheel" for item in manifest["artifacts"]),
            155,
        )
        self.assertEqual(
            sum(item["artifactKind"] in {"sdist", "vcs"} for item in manifest["artifacts"]),
            5,
        )

    def test_missing_active_marker_keeps_legacy_managed_venv(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            managed = root / "engine"
            legacy_python = managed / ".venv" / "Scripts" / "python.exe"
            legacy_python.parent.mkdir(parents=True)
            legacy_python.write_bytes(b"leave legacy venv alone")
            selection = managed_runtime.select_managed_python(
                managed,
                profile="cu128",
                backend_revision=REVISION,
                app_data_root=root / "appdata" / "Irodori Studio",
            )
            self.assertEqual(selection.mode, "legacy-managed")
            self.assertFalse(selection.candidate)
            self.assertEqual(selection.python, legacy_python)
            self.assertEqual(legacy_python.read_bytes(), b"leave legacy venv alone")

    def test_external_checkout_ignores_even_a_malformed_managed_marker(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            app_data = root / "appdata" / "Irodori Studio"
            marker = app_data / "managed-runtimes" / "Irodori-TTS" / "active-runtime.json"
            marker.parent.mkdir(parents=True)
            marker.write_text("not-json", encoding="utf-8")
            external = root / "external-engine"
            expected = external / ".venv" / "Scripts" / "python.exe"
            selection = managed_runtime.select_backend_python(
                "external", external, profile="cu128", app_data_root=app_data
            )
            self.assertEqual(selection.mode, "external")
            self.assertFalse(selection.candidate)
            self.assertEqual(selection.python, expected)
            self.assertFalse((marker.parent / "managed-transition.lock").exists())

    def test_managed_transition_lock_is_reentrant_and_cross_process(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            app_data = Path(temp) / "appdata" / "Irodori Studio"
            signals = Path(temp) / "signals"
            script = (
                "import sys, time\n"
                "from pathlib import Path\n"
                "from studio_backend.managed_runtime import managed_runtime_transition_lock\n"
                "app_data = Path(sys.argv[1]); signals = Path(sys.argv[2]); signals.mkdir(parents=True, exist_ok=True)\n"
                "(signals / 'started').write_text('started', encoding='ascii')\n"
                "with managed_runtime_transition_lock(backend_mode='managed', app_data_root=app_data):\n"
                "    (signals / 'acquired').write_text('acquired', encoding='ascii')\n"
                "    while not (signals / 'release').exists(): time.sleep(0.01)\n"
            )
            with managed_runtime.managed_runtime_transition_lock(
                backend_mode="managed",
                app_data_root=app_data,
            ):
                with managed_runtime.managed_runtime_transition_lock(
                    backend_mode="managed",
                    app_data_root=app_data,
                ):
                    pass
                child = subprocess.Popen(
                    [sys.executable, "-c", script, str(app_data), str(signals)],
                    cwd=STUDIO_ROOT,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    text=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                started = signals / "started"
                deadline = time.monotonic() + 10
                while not started.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(started.exists())
                self.assertFalse((signals / "acquired").exists())
            acquired = signals / "acquired"
            deadline = time.monotonic() + 10
            while not acquired.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(acquired.exists())
            (signals / "release").write_text("release", encoding="ascii")
            _stdout, stderr = child.communicate(timeout=10)
            self.assertEqual(child.returncode, 0, stderr)
            self.assertTrue(
                (app_data / "managed-runtimes" / "Irodori-TTS" / "managed-transition.lock").is_file()
            )

    def test_external_transition_lock_does_not_create_managed_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            missing_app_data = Path(temp) / "must-not-be-created"
            with managed_runtime.managed_runtime_transition_lock(
                backend_mode="external",
                app_data_root=missing_app_data,
            ):
                pass
            self.assertFalse(missing_app_data.exists())

    def test_backend_status_uses_external_or_legacy_selection_without_crossing_modes(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            studio_root = root / "studio"
            managed = root / "managed-engine"
            external = root / "external-engine"
            managed_python = managed / ".venv" / "Scripts" / "python.exe"
            external_python = external / ".venv" / "Scripts" / "python.exe"
            for python in (managed_python, external_python):
                python.parent.mkdir(parents=True)
                python.write_bytes(b"synthetic only")
            app_data = root / "appdata" / "Irodori Studio"
            marker = app_data / "managed-runtimes" / "Irodori-TTS" / "active-runtime.json"
            marker.parent.mkdir(parents=True)
            marker.write_text("not-json", encoding="utf-8")
            tools = {"git": {"available": True}, "uv": {"available": True}, "python": {"available": True}}
            with (
                patch.object(backend_manager_module, "managed_backend_root", return_value=managed),
                patch.object(backend_manager_module, "is_irodori_root", return_value=True),
                patch.object(backend_manager_module, "environment_tools", return_value=tools),
                patch.object(backend_manager_module, "_git_revision", return_value=REVISION),
                patch.object(managed_runtime, "studio_app_data_root", return_value=app_data),
            ):
                save_config(studio_root, {"backendMode": "external", "irodoriTtsPath": str(external), "torchBackend": "cu128"})
                external_status = BackendManager(studio_root).status()
                self.assertTrue(external_status["ready"])
                self.assertEqual(external_status["runtime_id"], "external-checkout-venv")
                self.assertEqual(external_status["runtime_python"], str(external_python))
                save_config(studio_root, {"backendMode": "managed", "torchBackend": "cu128"})
                managed_status = BackendManager(studio_root).status()
                self.assertFalse(managed_status["ready"])
                self.assertIsNone(managed_status["runtime_python"])
                self.assertIn("marker is invalid", managed_status["runtime_error"])

    def test_malformed_active_marker_fails_closed_instead_of_using_old_venv(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            managed = root / "engine"
            marker = root / "appdata" / "Irodori Studio" / "managed-runtimes" / "Irodori-TTS" / "active-runtime.json"
            marker.parent.mkdir(parents=True)
            marker.write_text("{", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "marker is invalid"):
                managed_runtime.select_managed_python(
                    managed,
                    profile="cu128",
                    backend_revision=REVISION,
                    app_data_root=marker.parents[2],
                )

    def test_transition_unlinks_a_validated_marker_and_interruption_selects_legacy(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            app_data = root / "appdata" / "Irodori Studio"
            managed = root / "engine"
            paths = managed_runtime.managed_runtime_paths("cu128", app_data_root=app_data)
            paths.runtime_root.mkdir(parents=True)
            marker_bytes = (
                json.dumps({
                    "schemaVersion": 1,
                    "runtimeId": managed_runtime.MANAGED_RUNTIME_ID,
                    "torchBackend": "cu128",
                    "backendRevision": REVISION,
                    "manifestSha256": "a" * 64,
                }, separators=(",", ":"))
                + "\n"
            ).encode("utf-8")
            paths.active_marker_path.write_bytes(marker_bytes)
            candidate = managed_runtime.BackendPythonSelection(
                mode="managed-candidate",
                runtime_id=managed_runtime.MANAGED_RUNTIME_ID,
                python=paths.environment_python,
                environment=paths.environment_directory,
                candidate=True,
                manifest_sha256="a" * 64,
            )

            with patch.object(managed_runtime, "select_managed_python", return_value=candidate):
                snapshot = managed_runtime.begin_managed_runtime_transition(
                    managed,
                    profile="cu128",
                    backend_revision=REVISION,
                    app_data_root=app_data,
                )

            self.assertEqual(snapshot.marker_bytes, marker_bytes)
            self.assertFalse(paths.active_marker_path.exists())
            selected = managed_runtime.select_managed_python(
                managed,
                profile="cu128",
                backend_revision=REVISION,
                app_data_root=app_data,
            )
            self.assertEqual(selected.mode, "legacy-managed")
            self.assertEqual(selected.python, managed / ".venv" / "Scripts" / "python.exe")

    def test_candidate_marker_restore_requires_matching_revision_profile_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            app_data = root / "appdata" / "Irodori Studio"
            paths = managed_runtime.managed_runtime_paths("cu128", app_data_root=app_data)
            paths.runtime_root.mkdir(parents=True)
            marker_bytes = (
                json.dumps({
                    "schemaVersion": 1,
                    "runtimeId": managed_runtime.MANAGED_RUNTIME_ID,
                    "torchBackend": "cu128",
                    "backendRevision": REVISION,
                    "manifestSha256": "a" * 64,
                }, separators=(",", ":"))
                + "\n"
            ).encode("utf-8")
            snapshot = managed_runtime.ManagedRuntimeActivationSnapshot(paths.active_marker_path, marker_bytes)
            candidate = managed_runtime.BackendPythonSelection(
                mode="managed-candidate",
                runtime_id=managed_runtime.MANAGED_RUNTIME_ID,
                python=paths.environment_python,
                environment=paths.environment_directory,
                candidate=True,
                manifest_sha256="a" * 64,
            )
            with patch.object(managed_runtime, "_validate_candidate", return_value=candidate) as validate:
                self.assertFalse(managed_runtime.restore_managed_runtime_activation(
                    snapshot,
                    profile="cu128",
                    backend_revision="b" * 40,
                    app_data_root=app_data,
                ))
                self.assertFalse(managed_runtime.restore_managed_runtime_activation(
                    snapshot,
                    profile="cpu",
                    backend_revision=REVISION,
                    app_data_root=app_data,
                ))
                validate.assert_not_called()
                self.assertFalse(paths.active_marker_path.exists())

                self.assertTrue(managed_runtime.restore_managed_runtime_activation(
                    snapshot,
                    profile="cu128",
                    backend_revision=REVISION,
                    app_data_root=app_data,
                ))
                validate.assert_called()
                self.assertEqual(paths.active_marker_path.read_bytes(), marker_bytes)

    def test_restore_rejects_invalid_saved_marker_hash_without_writing_marker(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            app_data = root / "appdata" / "Irodori Studio"
            paths = managed_runtime.managed_runtime_paths("cu128", app_data_root=app_data)
            paths.runtime_root.mkdir(parents=True)
            invalid = b'{"schemaVersion":1,"runtimeId":"cpython-3.11.17-pbs20261021",' \
                b'"torchBackend":"cu128","backendRevision":"' + REVISION.encode() + \
                b'","manifestSha256":"invalid"}\n'
            snapshot = managed_runtime.ManagedRuntimeActivationSnapshot(paths.active_marker_path, invalid)
            self.assertFalse(managed_runtime.restore_managed_runtime_activation(
                snapshot,
                profile="cu128",
                backend_revision=REVISION,
                app_data_root=app_data,
            ))
            self.assertFalse(paths.active_marker_path.exists())

    def test_explicit_rollback_preserves_candidate_marker_if_legacy_python_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            app_data = root / "appdata" / "Irodori Studio"
            managed = root / "engine"
            paths = managed_runtime.managed_runtime_paths("cu128", app_data_root=app_data)
            paths.runtime_root.mkdir(parents=True)
            marker_bytes = (
                json.dumps({
                    "schemaVersion": 1,
                    "runtimeId": managed_runtime.MANAGED_RUNTIME_ID,
                    "torchBackend": "cu128",
                    "backendRevision": REVISION,
                    "manifestSha256": "a" * 64,
                }, separators=(",", ":"))
                + "\n"
            ).encode("utf-8")
            paths.active_marker_path.write_bytes(marker_bytes)
            with patch.object(managed_runtime, "_validate_candidate", return_value=Mock(candidate=True)):
                with self.assertRaisesRegex(RuntimeError, "resolves outside its app-owned runtime root"):
                    managed_runtime.rollback_managed_candidate(
                        managed,
                        profile="cu128",
                        backend_revision=REVISION,
                        app_data_root=app_data,
                    )
            self.assertEqual(paths.active_marker_path.read_bytes(), marker_bytes)

    @unittest.skipUnless(sys.platform == "win32", "managed candidate layout is Windows-only")
    def test_candidate_manifest_activation_and_selection_are_explicit_and_bound(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            app_data = root / "appdata" / "Irodori Studio"
            backend = root / "engine"
            managed_root = backend / ".venv"
            managed_root.mkdir(parents=True)
            old_python = managed_root / "Scripts" / "python.exe"
            old_python.parent.mkdir()
            old_python.write_bytes(b"old runtime stays in place")
            protected = {
                "pyproject.toml": b"upstream project",
                ".python-version": b"3.10\n",
                "uv.lock": b"upstream lock",
            }
            for name, content in protected.items():
                (backend / name).write_bytes(content)

            paths = managed_runtime.managed_runtime_paths("cu128", app_data_root=app_data)
            paths.base_directory.mkdir(parents=True)
            paths.base_python.write_bytes(b"synthetic pinned base")
            build_bytes = b"20261021\n"
            (paths.base_directory / "BUILD").write_bytes(build_bytes)
            paths.environment_directory.mkdir(parents=True)
            paths.environment_python.parent.mkdir(parents=True)
            paths.environment_python.write_bytes(b"synthetic venv python")
            ca_bundle = paths.environment_directory / "Lib" / "site-packages" / "certifi" / "cacert.pem"
            ca_bundle.parent.mkdir(parents=True)
            ca_bundle.write_bytes(b"synthetic CA bundle")
            (paths.environment_directory / "pyvenv.cfg").write_text(
                f"home = {paths.base_directory}\ninclude-system-site-packages = false\n",
                encoding="utf-8",
            )
            manifest = managed_runtime.load_managed_artifact_manifest()
            identity = {
                "version": managed_runtime.MANAGED_PYTHON_VERSION,
                "implementation": "cpython",
                "prefix": str(paths.environment_directory),
                "base_prefix": str(paths.base_directory),
                "executable": str(paths.environment_python),
                "ca_bundle_path": str(ca_bundle),
                "distribution_count": 160,
                "package_graph_sha256": manifest["packageGraphSha256"],
                "ca_bundle_sha256": managed_runtime.MANAGED_CA_BUNDLE_SHA256,
                "ca_root_count": managed_runtime.MANAGED_CA_ROOT_COUNT,
                "tls_verify_mode": "CERT_REQUIRED",
                "tls_check_hostname": True,
                "present_rejected_fingerprints": [],
            }
            base_hash = hashlib.sha256(paths.base_python.read_bytes()).hexdigest()
            build_hash = hashlib.sha256(build_bytes).hexdigest()
            def identity_reader(_python: Path) -> dict[str, object]:
                return identity
            with (
                patch.object(managed_runtime, "sys") as mocked_sys,
                patch.object(managed_runtime, "MANAGED_PYTHON_EXE_SHA256", base_hash),
            ):
                mocked_sys.platform = "win32"
                managed_runtime.write_managed_candidate_manifest(
                    profile="cu128",
                    backend_revision=REVISION,
                    app_data_root=app_data,
                    identity_reader=identity_reader,
                )
                self.assertEqual(
                    managed_runtime._sha256_file(paths.manifest_path),
                    hashlib.sha256(paths.manifest_path.read_bytes()).hexdigest(),
                )
                self.assertEqual(
                    json.loads(paths.manifest_path.read_text(encoding="utf-8"))["baseBuildFileSha256"],
                    build_hash,
                )
                self.assertFalse(paths.active_marker_path.exists())
                activated = managed_runtime.activate_managed_candidate(
                    profile="cu128",
                    backend_revision=REVISION,
                    app_data_root=app_data,
                    identity_reader=identity_reader,
                )
                self.assertTrue(activated.candidate)
                selected = managed_runtime.select_managed_python(
                    backend,
                    profile="cu128",
                    backend_revision=REVISION,
                    app_data_root=app_data,
                    identity_reader=identity_reader,
                )
                self.assertEqual(selected.mode, "managed-candidate")
                self.assertEqual(selected.python, paths.environment_python)
                (paths.base_directory / "BUILD").write_text("20261020\n", encoding="ascii")
                with self.assertRaisesRegex(RuntimeError, "BUILD file"):
                    managed_runtime.select_managed_python(
                        backend,
                        profile="cu128",
                        backend_revision=REVISION,
                        app_data_root=app_data,
                        identity_reader=identity_reader,
                    )
                (paths.base_directory / "BUILD").write_bytes(build_bytes)
                wrong_identity = {**identity, "version": "3.10.11"}
                with self.assertRaisesRegex(RuntimeError, "version"):
                    managed_runtime.select_managed_python(
                        backend,
                        profile="cu128",
                        backend_revision=REVISION,
                        app_data_root=app_data,
                        identity_reader=lambda _python: wrong_identity,
                    )
                for field, wrong_value in (
                    ("package_graph_sha256", "0" * 64),
                    ("ca_bundle_sha256", "1" * 64),
                    ("ca_root_count", managed_runtime.MANAGED_CA_ROOT_COUNT + 1),
                    ("tls_verify_mode", "CERT_NONE"),
                    ("tls_check_hostname", False),
                    ("present_rejected_fingerprints", ["2" * 64]),
                ):
                    expected_error = "certificate fingerprint" if field == "present_rejected_fingerprints" else field
                    with self.subTest(field=field), self.assertRaisesRegex(RuntimeError, expected_error):
                        managed_runtime.select_managed_python(
                            backend,
                            profile="cu128",
                            backend_revision=REVISION,
                            app_data_root=app_data,
                            identity_reader=lambda _python, k=field, v=wrong_value: {**identity, k: v},
                        )
                with self.assertRaisesRegex(RuntimeError, "profile"):
                    managed_runtime.select_managed_python(
                        backend,
                        profile="cpu",
                        backend_revision=REVISION,
                        app_data_root=app_data,
                        identity_reader=identity_reader,
                    )
                with self.assertRaisesRegex(RuntimeError, "blocked"):
                    managed_runtime.require_legacy_managed_mutation(selected, "repair")

                good_marker = paths.active_marker_path.read_bytes()
                tampered_marker = json.loads(good_marker.decode("utf-8"))
                tampered_marker["manifestSha256"] = "f" * 64
                paths.active_marker_path.write_text(json.dumps(tampered_marker), encoding="utf-8")
                with self.assertRaisesRegex(RuntimeError, "manifest does not match"):
                    managed_runtime.select_managed_python(
                        backend,
                        profile="cu128",
                        backend_revision=REVISION,
                        app_data_root=app_data,
                        identity_reader=identity_reader,
                    )

            for name, content in protected.items():
                self.assertEqual((backend / name).read_bytes(), content)
            self.assertEqual(old_python.read_bytes(), b"old runtime stays in place")

    @unittest.skipUnless(sys.platform == "win32", "managed candidate layout is Windows-only")
    def test_marker_for_missing_candidate_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            app_data = root / "appdata" / "Irodori Studio"
            paths = managed_runtime.managed_runtime_paths("cu128", app_data_root=app_data)
            paths.runtime_root.mkdir(parents=True)
            paths.active_marker_path.write_text(
                json.dumps({
                    "schemaVersion": 1,
                    "runtimeId": managed_runtime.MANAGED_RUNTIME_ID,
                    "torchBackend": "cu128",
                    "backendRevision": REVISION,
                    "manifestSha256": "a" * 64,
                }),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(RuntimeError, "incomplete candidate"):
                managed_runtime.select_managed_python(
                    root / "engine", profile="cu128", backend_revision=REVISION, app_data_root=app_data
                )

    def test_candidate_setup_plan_is_offline_hash_only_and_does_not_mutate_parent_env(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            app_data = root / "appdata" / "Irodori Studio"
            mirror = root / "pbs mirror"
            wheelhouse = root / "final wheelhouse"
            mirror.mkdir()
            wheelhouse.mkdir()
            requirements = root / "runtime-requirements.txt"
            requirements.write_text("# synthetic hash-locked graph\n", encoding="utf-8")
            parent = {"UV_INDEX_URL": "https://invalid.example/simple", "UV_PROJECT_ENVIRONMENT": "old"}
            with self.assertRaisesRegex(RuntimeError, "Native review"):
                managed_runtime.managed_candidate_uv_setup_plan(
                    "uv",
                    "cu128",
                    app_data_root=app_data,
                    verified_python_mirror=mirror,
                    final_wheelhouse=wheelhouse,
                    hashed_requirements=requirements,
                )
            with patch.dict("os.environ", parent, clear=True):
                plan = managed_runtime.managed_candidate_uv_setup_plan(
                    "uv",
                    "cu128",
                    app_data_root=app_data,
                    verified_python_mirror=mirror,
                    final_wheelhouse=wheelhouse,
                    hashed_requirements=requirements,
                    source_review_approved=True,
                )
            self.assertEqual(parent, {"UV_INDEX_URL": "https://invalid.example/simple", "UV_PROJECT_ENVIRONMENT": "old"})
            self.assertEqual(len(plan["commands"]), 4)
            self.assertIn("--mirror", plan["commands"][0])
            install = plan["commands"][2]
            for required in ("--offline", "--no-index", "--require-hashes", "--no-deps", "--no-build", "--no-config", "--no-cache", "--link-mode", "copy"):
                self.assertIn(required, install)
            self.assertNotIn("sync", install)
            self.assertFalse(plan["mutatesBackendCheckout"])
            self.assertFalse(plan["runsSourceBuildHooks"])
            self.assertEqual(plan["candidateChildEnvironment"]["UV_PYTHON_DOWNLOADS"], "never")
            self.assertEqual(plan["baseInstallChildEnvironment"]["UV_PYTHON_CPYTHON_BUILD"], "20261021")
            self.assertEqual(plan["baseInstallChildEnvironment"]["UV_PYTHON_DOWNLOADS"], "automatic")
            self.assertNotIn("UV_INDEX_URL", plan["candidateChildEnvironment"])

    def test_hash_requirements_generator_checks_wheel_metadata_and_reviewed_source_binding(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            wheelhouse = root / "wheelhouse"
            wheelhouse.mkdir()
            wheel_records: list[dict[str, object]] = []
            artifacts: list[dict[str, object]] = []
            specs = [
                ("demo", "1.0", "demo-1.0-py3-none-any.whl", "wheel", None),
                ("source-demo", "2.0", "source_demo-2.0-py3-none-any.whl", "sdist", "b" * 64),
            ]
            for name, version, filename, kind, source_hash in specs:
                tag = "py3-none-any"
                dist_info = f"{name.replace('-', '_')}-{version}.dist-info"
                path = wheelhouse / filename
                with zipfile.ZipFile(path, "w") as archive:
                    archive.writestr(f"{dist_info}/METADATA", f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
                    archive.writestr(f"{dist_info}/WHEEL", f"Wheel-Version: 1.0\nTag: {tag}\n")
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                record: dict[str, object] = {
                    "canonicalName": name,
                    "version": version,
                    "filename": filename,
                    "sha256": digest,
                    "size": path.stat().st_size,
                    "wheelTags": [tag],
                }
                artifact: dict[str, object] = {
                    "canonicalName": name,
                    "version": version,
                    "artifactKind": kind,
                    "sha256": digest if kind == "wheel" else source_hash,
                }
                if kind == "wheel":
                    artifact.update({"filename": filename, "size": path.stat().st_size, "wheelTags": [tag]})
                else:
                    record["sourceSha256"] = source_hash
                    record["buildBackendSha256"] = managed_runtime.MANAGED_BUILD_BACKEND_WHEEL_SHA256
                wheel_records.append(record)
                artifacts.append(artifact)

            with patch.object(managed_runtime, "load_managed_artifact_manifest", return_value={"artifacts": artifacts}):
                with self.assertRaisesRegex(RuntimeError, "Native review"):
                    managed_runtime.write_managed_runtime_requirements(
                        wheelhouse, wheel_records, root / "blocked.txt"
                    )
                requirements = managed_runtime.write_managed_runtime_requirements(
                    wheelhouse,
                    wheel_records,
                    root / "requirements.txt",
                    source_review_approved=True,
                )
                self.assertIn("demo==1.0 --hash=sha256:", requirements.read_text(encoding="utf-8"))
                self.assertIn("source-demo==2.0 --hash=sha256:", requirements.read_text(encoding="utf-8"))

                invalid_records = [dict(record) for record in wheel_records]
                invalid_records[1]["sourceSha256"] = "c" * 64
                with self.assertRaisesRegex(RuntimeError, "exact reviewed source archive"):
                    managed_runtime.write_managed_runtime_requirements(
                        wheelhouse,
                        invalid_records,
                        root / "invalid-requirements.txt",
                        source_review_approved=True,
                    )

    def test_compressed_filename_wheel_tags_match_expanded_wheel_metadata_tags(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "argbind-0.3.9-py2.py3-none-any.whl"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr(
                    "argbind-0.3.9.dist-info/METADATA",
                    "Metadata-Version: 2.1\nName: argbind\nVersion: 0.3.9\n",
                )
                archive.writestr(
                    "argbind-0.3.9.dist-info/WHEEL",
                    "Wheel-Version: 1.0\nTag: py2-none-any\nTag: py3-none-any\n",
                )
            self.assertEqual(
                managed_runtime._inspect_wheel_metadata(path, ["py2.py3-none-any"]),
                ("argbind", "0.3.9"),
            )
            with self.assertRaisesRegex(RuntimeError, "do not match"):
                managed_runtime._inspect_wheel_metadata(path, ["py3-none-any"])

    def test_manager_mutations_delegate_to_candidate_aware_transaction(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            studio_root = root / "studio"
            managed = root / "managed-engine"
            managed.mkdir()
            save_config(studio_root, {"backendMode": "managed", "torchBackend": "cu128"})
            (managed / ".git").mkdir()
            with (
                patch.object(backend_manager_module, "managed_backend_root", return_value=managed),
                patch.object(BackendManager, "_install_unlocked", return_value={"installed": True}) as install,
                patch.object(backend_manager_module, "_resolve_update_revision", return_value="b" * 40),
                patch.object(backend_manager_module, "_git_revision", return_value=REVISION),
                patch.object(managed_runtime, "studio_app_data_root", return_value=root / "appdata"),
            ):
                manager = BackendManager(studio_root, bootstrap_only=True)
                manager.install(torch_backend="cu128")
                manager.repair(inline=True)
                manager.update(target_revision="b" * 40, inline=True)
            self.assertEqual(install.call_count, 3)

    def _run_candidate_install_fixture(
        self,
        *,
        target_revision: str,
        operation: str = "install",
        requested_profile: str = "cu128",
    ) -> dict[str, object]:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            app_data = root / "appdata" / "Irodori Studio"
            app_data.mkdir(parents=True)
            studio_root = root / "studio"
            managed = root / "managed-engine"
            (managed / ".git").mkdir(parents=True)
            python = managed / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
            python.parent.mkdir(parents=True)
            python_bytes = b"legacy python fixture stays unchanged"
            python.write_bytes(python_bytes)
            paths = managed_runtime.managed_runtime_paths("cu128", app_data_root=app_data)
            paths.runtime_root.mkdir(parents=True)
            marker_bytes = (
                json.dumps({
                    "schemaVersion": 1,
                    "runtimeId": managed_runtime.MANAGED_RUNTIME_ID,
                    "torchBackend": "cu128",
                    "backendRevision": REVISION,
                    "manifestSha256": "a" * 64,
                }, separators=(",", ":"))
                + "\n"
            ).encode("utf-8")
            paths.active_marker_path.write_bytes(marker_bytes)
            candidate = managed_runtime.BackendPythonSelection(
                mode="managed-candidate",
                runtime_id=managed_runtime.MANAGED_RUNTIME_ID,
                python=paths.environment_python,
                environment=paths.environment_directory,
                candidate=True,
                manifest_sha256="a" * 64,
            )
            save_config(
                studio_root,
                {
                    "backendMode": "managed",
                    "torchBackend": "cu128",
                    "testedBackendRevision": target_revision,
                    "installedBackendRevision": REVISION,
                    "modelSelection": {"source": "local", "checkpointPath": "keep-me.safetensors"},
                    "customUserSetting": {"preserve": True},
                },
            )
            state: dict[str, object] = {"revision": REVISION, "sync_calls": 0, "active_during_mutation": []}
            config_path = studio_root / ".studio" / "config.json"
            config_bytes = config_path.read_bytes()

            def fake_run(command, *, cwd=None, timeout=3600.0, env=None):
                state["sync_calls"] = int(state["sync_calls"]) + int(len(command) > 1 and command[1] == "sync")
                raise AssertionError(f"candidate-active operation attempted process execution: {command}")

            with (
                patch.object(backend_manager_module, "managed_backend_root", return_value=managed),
                patch.object(backend_manager_module, "_run", side_effect=fake_run),
                patch.object(backend_manager_module, "_git_revision", side_effect=lambda _root: str(state["revision"])),
                patch.object(managed_runtime, "studio_app_data_root", return_value=app_data),
                patch.object(managed_runtime, "_validate_candidate", return_value=candidate),
            ):
                manager = BackendManager(studio_root, bootstrap_only=True)
                error: Exception | None = None
                operation_result: object = None
                try:
                    if operation == "install":
                        operation_result = manager.install(torch_backend=requested_profile)
                    elif operation == "repair":
                        operation_result = manager.repair(inline=True)
                    elif operation == "update":
                        operation_result = manager.update(target_revision=target_revision, inline=True)
                    elif operation == "rollback":
                        operation_result = backend_manager_module._rollback_managed_environment(
                            studio_root,
                            managed,
                            target_revision,
                            torch_backend="cu128",
                        )
                    else:
                        raise AssertionError(f"unexpected fixture operation: {operation}")
                except Exception as exc:  # capture transaction status for assertions below
                    error = exc
                selected = managed_runtime.select_managed_python(
                    managed,
                    profile="cu128",
                    backend_revision=str(state["revision"]),
                    app_data_root=app_data,
                )
                config = load_config(studio_root)
                return {
                    "error": error,
                    "operation_result": operation_result,
                    "rollback_succeeded": getattr(error, "rollback_succeeded", None),
                    "revision": state["revision"],
                    "sync_calls": state["sync_calls"],
                    "active_during_mutation": state["active_during_mutation"],
                    "marker_exists": paths.active_marker_path.exists(),
                    "marker_bytes": paths.active_marker_path.read_bytes() if paths.active_marker_path.exists() else None,
                    "config_bytes": config_path.read_bytes(),
                    "expected_config_bytes": config_bytes,
                    "legacy_python_bytes": python.read_bytes(),
                    "expected_legacy_python_bytes": python_bytes,
                    "runtime_mode": selected.mode,
                    "config": config,
                    "expected_marker_bytes": marker_bytes,
                }

    def test_candidate_active_install_is_validation_only_noop(self) -> None:
        result = self._run_candidate_install_fixture(target_revision=REVISION)
        self.assertIsNone(result["error"])
        self.assertTrue(result["marker_exists"])
        self.assertEqual(result["marker_bytes"], result["expected_marker_bytes"])
        self.assertEqual(result["runtime_mode"], "managed-candidate")
        self.assertEqual(result["sync_calls"], 0)
        self.assertEqual(result["config_bytes"], result["expected_config_bytes"])
        self.assertEqual(result["legacy_python_bytes"], result["expected_legacy_python_bytes"])
        self.assertEqual(result["config"]["customUserSetting"], {"preserve": True})
        self.assertEqual(result["config"]["modelSelection"]["checkpointPath"], "keep-me.safetensors")

    def test_candidate_active_update_to_different_revision_is_rejected_without_mutation(self) -> None:
        new_revision = "b" * 40
        result = self._run_candidate_install_fixture(target_revision=new_revision, operation="update")
        self.assertIsInstance(result["error"], RuntimeError)
        self.assertEqual(result["revision"], REVISION)
        self.assertTrue(result["marker_exists"])
        self.assertEqual(result["marker_bytes"], result["expected_marker_bytes"])
        self.assertEqual(result["runtime_mode"], "managed-candidate")
        self.assertEqual(result["sync_calls"], 0)
        self.assertEqual(result["config_bytes"], result["expected_config_bytes"])
        self.assertEqual(result["legacy_python_bytes"], result["expected_legacy_python_bytes"])

    def test_candidate_active_profile_change_is_rejected_without_mutation(self) -> None:
        result = self._run_candidate_install_fixture(target_revision=REVISION, requested_profile="cpu")
        self.assertIsInstance(result["error"], RuntimeError)
        self.assertEqual(result["revision"], REVISION)
        self.assertTrue(result["marker_exists"])
        self.assertEqual(result["marker_bytes"], result["expected_marker_bytes"])
        self.assertEqual(result["runtime_mode"], "managed-candidate")
        self.assertEqual(result["sync_calls"], 0)
        self.assertEqual(result["config_bytes"], result["expected_config_bytes"])
        self.assertEqual(result["legacy_python_bytes"], result["expected_legacy_python_bytes"])

    def test_candidate_active_repair_is_noop_and_explicit_rollback_only_removes_marker(self) -> None:
        repair = self._run_candidate_install_fixture(target_revision=REVISION, operation="repair")
        rollback = self._run_candidate_install_fixture(target_revision=REVISION, operation="rollback")
        self.assertIsNone(repair["error"])
        self.assertTrue(repair["marker_exists"])
        self.assertEqual(repair["marker_bytes"], repair["expected_marker_bytes"])
        self.assertEqual(repair["runtime_mode"], "managed-candidate")
        self.assertEqual(repair["sync_calls"], 0)
        self.assertEqual(repair["config_bytes"], repair["expected_config_bytes"])
        self.assertEqual(repair["legacy_python_bytes"], repair["expected_legacy_python_bytes"])
        self.assertIsNone(rollback["error"])
        self.assertFalse(rollback["marker_exists"])
        self.assertEqual(rollback["runtime_mode"], "legacy-managed")
        self.assertEqual(rollback["sync_calls"], 0)
        self.assertEqual(rollback["config_bytes"], rollback["expected_config_bytes"])
        self.assertEqual(rollback["legacy_python_bytes"], rollback["expected_legacy_python_bytes"])
        self.assertTrue(rollback["operation_result"])

    def test_config_rollback_merges_in_one_atomic_replace_and_sets_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            studio_root = Path(temp) / "studio"
            save_config(
                studio_root,
                {
                    "backendMode": "managed",
                    "torchBackend": "cpu",
                    "installedBackendRevision": "b" * 40,
                    "backendRecoveryMode": False,
                    "modelSelection": {"source": "local", "checkpointPath": "keep.safetensors"},
                    "customUserSetting": {"keep": True},
                },
            )
            snapshot = backend_manager_module._ManagedOperationSnapshot(
                revision=REVISION,
                previous_profile="cu128",
                operation_profile="cpu",
                config_values={
                    "backendMode": "managed",
                    "torchBackend": "cu128",
                    "installedBackendRevision": REVISION,
                },
                activation=managed_runtime.ManagedRuntimeActivationSnapshot(Path(temp) / "marker.json", None),
            )
            with patch.object(backend_manager_module.os, "replace", wraps=backend_manager_module.os.replace) as replace:
                backend_manager_module._restore_managed_operation_config(
                    studio_root,
                    snapshot,
                    recovery_mode=True,
                )
            self.assertEqual(replace.call_count, 1)
            config = load_config(studio_root)
            self.assertEqual(config["torchBackend"], "cu128")
            self.assertEqual(config["installedBackendRevision"], REVISION)
            self.assertTrue(config["backendRecoveryMode"])
            self.assertEqual(config["modelSelection"]["checkpointPath"], "keep.safetensors")
            self.assertEqual(config["customUserSetting"], {"keep": True})

    def test_diagnostics_does_not_fall_back_to_legacy_python_on_invalid_marker(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            studio_root = root / "studio"
            managed = root / "managed-engine"
            legacy_python = managed / ".venv" / "Scripts" / "python.exe"
            legacy_python.parent.mkdir(parents=True)
            legacy_python.write_bytes(b"must not be probed")
            save_config(studio_root, {"backendMode": "managed", "torchBackend": "cu128"})
            fake_manager = Mock()
            fake_manager.status.return_value = {
                "mode": "managed",
                "ready": False,
                "runtime_python": None,
                "runtime_error": "invalid active marker",
                "runtime_id": None,
                "runtime_candidate": False,
            }
            tools = {
                "git": {"available": True},
                "uv": {"available": True},
                "python": {"available": True},
            }
            with (
                patch.object(diagnostics_module, "BackendManager", return_value=fake_manager),
                patch.object(diagnostics_module, "environment_tools", return_value=tools),
                patch.object(diagnostics_module, "is_irodori_root", return_value=True),
                patch.object(diagnostics_module.subprocess, "run") as probe,
            ):
                report = diagnostics_module.collect_diagnostics(
                    studio_root=studio_root,
                    irodori_root=managed,
                    model_status={},
                )
            probe.assert_not_called()
            self.assertIsNone(report["python"]["venv_python"])
            self.assertEqual(report["python"]["runtime_error"], "invalid active marker")

    def test_diagnostics_uses_candidate_selection_without_spawning_its_probe(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            studio_root = root / "studio"
            managed = root / "managed-engine"
            candidate_python = root / "app-owned" / "venv" / "Scripts" / "python.exe"
            candidate_python.parent.mkdir(parents=True)
            candidate_python.write_bytes(b"synthetic candidate; never executed")
            save_config(studio_root, {"backendMode": "managed", "torchBackend": "cu128"})
            selection = managed_runtime.BackendPythonSelection(
                mode="managed-candidate",
                runtime_id=managed_runtime.MANAGED_RUNTIME_ID,
                python=candidate_python,
                environment=candidate_python.parent.parent,
                candidate=True,
                manifest_sha256="a" * 64,
            )
            tools = {
                "git": {"available": True},
                "uv": {"available": True},
                "python": {"available": True},
            }
            probe = Mock(return_value=Mock(stdout='{"pytorch":"2.10.0+cu128","cuda":false,"gpu":null}'))
            with (
                patch.object(backend_manager_module, "managed_backend_root", return_value=managed),
                patch.object(backend_manager_module, "is_irodori_root", return_value=True),
                patch.object(backend_manager_module, "environment_tools", return_value=tools),
                patch.object(backend_manager_module, "_git_revision", return_value=REVISION),
                patch.object(backend_manager_module, "select_backend_python", return_value=selection),
                patch.object(diagnostics_module, "environment_tools", return_value=tools),
                patch.object(diagnostics_module, "is_irodori_root", return_value=True),
                patch.object(diagnostics_module.subprocess, "run", probe),
            ):
                report = diagnostics_module.collect_diagnostics(
                    studio_root=studio_root,
                    irodori_root=managed,
                    model_status={},
                )

            probe.assert_called_once()
            self.assertEqual(probe.call_args.args[0][0], str(candidate_python))
            self.assertEqual(report["python"]["venv_python"], str(candidate_python))
            self.assertEqual(report["python"]["runtime_id"], managed_runtime.MANAGED_RUNTIME_ID)
            self.assertTrue(report["python"]["runtime_candidate"])
            self.assertFalse(report["python"]["cuda_available"])


if __name__ == "__main__":
    unittest.main()
