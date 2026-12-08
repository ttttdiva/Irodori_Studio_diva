"""Tests for managed/external backend mode guards and pending operations."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

STUDIO_ROOT = Path(__file__).resolve().parents[1]
if str(STUDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDIO_ROOT))

from studio_backend import backend_manager as backend_manager_module  # noqa: E402
from studio_backend import managed_runtime  # noqa: E402
from studio_backend.backend_manager import (  # noqa: E402
    BackendManager,
    apply_pending_backend_operation,
)
from studio_backend.managed_runtime import MANAGED_RUNTIME_ID, BackendPythonSelection  # noqa: E402
from studio_backend.studio_config import load_config, save_config  # noqa: E402


class BackendModeGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        app_data_temp = tempfile.TemporaryDirectory()
        self.addCleanup(app_data_temp.cleanup)
        self.app_data_root = Path(app_data_temp.name) / "Irodori Studio"
        patcher = patch.object(managed_runtime, "studio_app_data_root", return_value=self.app_data_root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_external_mode_rejects_repair(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            save_config(studio_root, {"backendMode": "external"})
            manager = BackendManager(studio_root, bootstrap_only=False)
            with self.assertRaises(RuntimeError):
                manager.repair()

    def test_bootstrap_install_rejects_external_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            save_config(studio_root, {"backendMode": "external"})
            manager = BackendManager(studio_root, bootstrap_only=True)
            with self.assertRaises(RuntimeError):
                manager.install()

    def test_live_install_is_noop_when_candidate_revision_and_profile_match(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp) / "studio"
            managed = Path(tmp) / "managed"
            (managed / ".git").mkdir(parents=True)
            marker = Path(tmp) / "appdata" / "active-runtime.json"
            marker.parent.mkdir(parents=True)
            marker_bytes = b"candidate marker stays untouched"
            marker.write_bytes(marker_bytes)
            save_config(
                studio_root,
                {
                    "backendMode": "managed",
                    "torchBackend": "cu128",
                    "installedBackendRevision": "a" * 40,
                    "testedBackendRevision": "a" * 40,
                },
            )
            config_bytes = (studio_root / ".studio" / "config.json").read_bytes()
            selection = BackendPythonSelection(
                mode="managed-candidate",
                runtime_id=MANAGED_RUNTIME_ID,
                python=Path(tmp) / "candidate" / "python.exe",
                environment=Path(tmp) / "candidate",
                candidate=True,
                manifest_sha256="b" * 64,
            )
            with (
                patch("studio_backend.backend_manager.managed_backend_root", return_value=managed),
                patch("studio_backend.backend_manager._git_revision", return_value="a" * 40),
                patch("studio_backend.backend_manager.select_backend_python", return_value=selection),
                patch("studio_backend.backend_manager._run", side_effect=AssertionError("live mutation")),
                patch.object(BackendManager, "_install_unlocked") as install,
            ):
                result = BackendManager(studio_root, bootstrap_only=False).install(torch_backend="cu128")
            self.assertTrue(result["no_op"])
            self.assertEqual(result["operation"], "install")
            self.assertNotIn("pendingBackendOperation", load_config(studio_root))
            self.assertEqual((studio_root / ".studio" / "config.json").read_bytes(), config_bytes)
            self.assertEqual(marker.read_bytes(), marker_bytes)
            install.assert_not_called()

    def test_live_install_rejects_invalid_active_marker_before_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp) / "studio"
            managed = Path(tmp) / "managed"
            (managed / ".git").mkdir(parents=True)
            marker = Path(tmp) / "appdata" / "active-runtime.json"
            marker.parent.mkdir(parents=True)
            marker_bytes = b"malformed candidate marker"
            marker.write_bytes(marker_bytes)
            save_config(studio_root, {"backendMode": "managed", "torchBackend": "cu128"})
            with (
                patch("studio_backend.backend_manager.managed_backend_root", return_value=managed),
                patch("studio_backend.backend_manager._git_revision", return_value="a" * 40),
                patch(
                    "studio_backend.backend_manager.select_backend_python",
                    side_effect=RuntimeError("active marker is invalid"),
                ),
                patch("studio_backend.backend_manager._run", side_effect=AssertionError("live mutation")),
                patch.object(BackendManager, "_install_unlocked") as install,
            ):
                with self.assertRaisesRegex(RuntimeError, "active marker is invalid"):
                    BackendManager(studio_root, bootstrap_only=False).install(torch_backend="cu128")
            self.assertEqual(marker.read_bytes(), marker_bytes)
            self.assertNotIn("pendingBackendOperation", load_config(studio_root))
            install.assert_not_called()

    def test_configure_rejects_candidate_profile_change_without_config_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp) / "studio"
            managed = Path(tmp) / "managed"
            (managed / ".git").mkdir(parents=True)
            paths = managed_runtime.managed_runtime_paths("cu128", app_data_root=self.app_data_root)
            paths.runtime_root.mkdir(parents=True, exist_ok=True)
            marker_bytes = (
                b'{"schemaVersion":1,"runtimeId":"cpython-3.11.17-pbs20261021",'
                b'"torchBackend":"cu128","backendRevision":"' + b"a" * 40 +
                b'","manifestSha256":"' + b"b" * 64 + b'"}\n'
            )
            paths.active_marker_path.write_bytes(marker_bytes)
            candidate = BackendPythonSelection(
                mode="managed-candidate",
                runtime_id=MANAGED_RUNTIME_ID,
                python=paths.environment_python,
                environment=paths.environment_directory,
                candidate=True,
                manifest_sha256="b" * 64,
            )
            save_config(studio_root, {"backendMode": "managed", "torchBackend": "cu128"})
            config_path = studio_root / ".studio" / "config.json"
            config_bytes = config_path.read_bytes()
            with (
                patch("studio_backend.backend_manager.managed_backend_root", return_value=managed),
                patch("studio_backend.backend_manager._git_revision", return_value="a" * 40),
                patch.object(backend_manager_module, "select_backend_python", return_value=candidate),
            ):
                with self.assertRaisesRegex(RuntimeError, "profile cannot be changed"):
                    BackendManager(studio_root).configure(torch_backend="cpu")
            self.assertEqual(config_path.read_bytes(), config_bytes)
            self.assertEqual(paths.active_marker_path.read_bytes(), marker_bytes)

    def test_managed_to_external_config_switch_does_not_read_candidate_marker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp) / "studio"
            managed = Path(tmp) / "managed"
            (managed / ".git").mkdir(parents=True)
            paths = managed_runtime.managed_runtime_paths("cu128", app_data_root=self.app_data_root)
            paths.runtime_root.mkdir(parents=True, exist_ok=True)
            marker_bytes = b"malformed marker is not consulted during External switch"
            paths.active_marker_path.write_bytes(marker_bytes)
            save_config(studio_root, {"backendMode": "managed", "torchBackend": "cu128"})

            def select_for_mode(mode, root, **_kwargs):
                if mode != "external":
                    raise AssertionError("Managed marker was read during an External switch")
                return BackendPythonSelection(
                    mode="external",
                    runtime_id="external-checkout-venv",
                    python=Path(root) / ".venv" / "Scripts" / "python.exe",
                    environment=Path(root) / ".venv",
                    candidate=False,
                )

            with (
                patch("studio_backend.backend_manager.managed_backend_root", return_value=managed),
                patch.object(backend_manager_module, "select_backend_python", side_effect=select_for_mode),
                patch.object(managed_runtime, "_validate_candidate", side_effect=AssertionError("marker validation")),
            ):
                status = BackendManager(studio_root).configure(mode="external")
            self.assertEqual(status["mode"], "external")
            self.assertEqual(paths.active_marker_path.read_bytes(), marker_bytes)
            self.assertFalse((paths.runtime_root / "active-runtime.json.tmp").exists())

    def test_already_external_config_change_does_not_create_managed_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp) / "studio"
            managed = Path(tmp) / "managed"
            save_config(studio_root, {"backendMode": "external", "torchBackend": "cu128"})
            with patch("studio_backend.backend_manager.managed_backend_root", return_value=managed):
                status = BackendManager(studio_root).configure(torch_backend="cpu")
            self.assertEqual(status["mode"], "external")
            runtime_root = self.app_data_root / "managed-runtimes" / "Irodori-TTS"
            self.assertFalse(runtime_root.exists())

    def _pending_candidate_case(
        self, operation: str, target_revision: str
    ) -> tuple[dict, bytes, bytes, bytes, bytes, dict]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        studio_root = root / "studio"
        managed = root / "managed"
        (managed / ".git").mkdir(parents=True)
        paths = managed_runtime.managed_runtime_paths("cu128", app_data_root=self.app_data_root)
        paths.runtime_root.mkdir(parents=True, exist_ok=True)
        marker_bytes = (
            b'{"schemaVersion":1,"runtimeId":"cpython-3.11.17-pbs20261021",'
            b'"torchBackend":"cu128","backendRevision":"' + b"a" * 40 +
            b'","manifestSha256":"' + b"b" * 64 + b'"}\n'
        )
        paths.active_marker_path.write_bytes(marker_bytes)
        candidate = BackendPythonSelection(
            mode="managed-candidate",
            runtime_id=MANAGED_RUNTIME_ID,
            python=paths.environment_python,
            environment=paths.environment_directory,
            candidate=True,
            manifest_sha256="b" * 64,
        )
        save_config(
            studio_root,
            {
                "backendMode": "managed",
                "torchBackend": "cu128",
                "installedBackendRevision": "a" * 40,
                "pendingBackendOperation": {
                    "operation": operation,
                    "targetRevision": target_revision,
                    "torchBackend": "cu128",
                },
                "customUserSetting": {"preserve": True},
            },
        )
        config_path = studio_root / ".studio" / "config.json"
        config_bytes = config_path.read_bytes()
        with (
            patch("studio_backend.backend_manager.managed_backend_root", return_value=managed),
            patch("studio_backend.backend_manager._git_revision", return_value="a" * 40),
            patch("studio_backend.backend_manager._run", side_effect=AssertionError("candidate pending mutation")),
            patch.object(managed_runtime, "_validate_candidate", return_value=candidate),
        ):
            result = apply_pending_backend_operation(studio_root)
        return (
            result,
            config_bytes,
            config_path.read_bytes(),
            marker_bytes,
            paths.active_marker_path.read_bytes(),
            load_config(studio_root),
        )

    def test_pending_candidate_update_rejection_clears_stale_request_and_preserves_runtime(self) -> None:
        result, config_before, config_after, marker_before, marker_after, config = self._pending_candidate_case(
            "update", "c" * 40
        )
        self.assertTrue(result["failed"])
        self.assertFalse(result["pending"])
        self.assertTrue(result["rollback_succeeded"])
        self.assertFalse(result["recovery_required"])
        self.assertEqual(result["operation"], "update")
        self.assertNotEqual(config_after, config_before)
        self.assertNotIn("pendingBackendOperation", config)
        self.assertEqual(config["installedBackendRevision"], "a" * 40)
        self.assertEqual(config["customUserSetting"], {"preserve": True})
        self.assertEqual(config["lastBackendOperation"]["state"], "failed")
        self.assertFalse(config.get("backendRecoveryMode"))
        self.assertEqual(marker_after, marker_before)

    def test_pending_candidate_repair_noop_clears_request_without_runtime_mutation(self) -> None:
        result, config_before, config_after, marker_before, marker_after, config = self._pending_candidate_case(
            "repair", "a" * 40
        )
        self.assertTrue(result["no_op"])
        self.assertFalse(result["pending"])
        self.assertEqual(result["operation"], "repair")
        self.assertNotEqual(config_after, config_before)
        self.assertNotIn("pendingBackendOperation", config)
        self.assertEqual(config["installedBackendRevision"], "a" * 40)
        self.assertEqual(config["customUserSetting"], {"preserve": True})
        self.assertEqual(config["lastBackendOperation"]["state"], "succeeded")
        self.assertFalse(config.get("backendRecoveryMode"))
        self.assertEqual(marker_after, marker_before)

    def test_runtime_update_defers_for_managed_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            managed = Path(tmp) / "managed"
            managed.mkdir()
            (managed / ".git").mkdir()
            save_config(studio_root, {"backendMode": "managed"})
            with patch("studio_backend.backend_manager.managed_backend_root", return_value=managed):
                with patch(
                    "studio_backend.backend_manager._git_fetch_latest_revision",
                    return_value="abc1234567890abcdef0123456789abcdef",
                ):
                    manager = BackendManager(studio_root, bootstrap_only=False)
                    result = manager.update()
            self.assertTrue(result.get("deferred"))
            config = load_config(studio_root)
            pending = config.get("pendingBackendOperation")
            self.assertIsInstance(pending, dict)
            self.assertEqual(pending.get("operation"), "update")
            self.assertEqual(pending.get("targetRevision"), "abc1234567890abcdef0123456789abcdef")

    def test_update_defer_fails_without_latest_sha(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            managed = Path(tmp) / "managed"
            managed.mkdir()
            (managed / ".git").mkdir()
            save_config(studio_root, {"backendMode": "managed"})
            with patch("studio_backend.backend_manager.managed_backend_root", return_value=managed):
                with patch(
                    "studio_backend.backend_manager._git_fetch_latest_revision",
                    return_value=None,
                ):
                    manager = BackendManager(studio_root, bootstrap_only=False)
                    with self.assertRaises(RuntimeError):
                        manager.update()

    def test_external_mode_switch_cancels_pending(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            save_config(
                studio_root,
                {
                    "backendMode": "managed",
                    "backendRecoveryMode": True,
                    "pendingBackendOperation": {
                        "operation": "update",
                        "targetRevision": "abc1234567890",
                    },
                },
            )
            save_config(studio_root, {"backendMode": "external"})
            config = load_config(studio_root)
            self.assertNotIn("pendingBackendOperation", config)
            self.assertFalse(config.get("backendRecoveryMode"))

    def test_apply_pending_clears_on_failure_without_boot_loop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            managed = Path(tmp) / "managed"
            managed.mkdir()
            (managed / ".git").mkdir()
            save_config(
                studio_root,
                {
                    "backendMode": "managed",
                    "installedBackendRevision": "oldrev1234567890",
                    "pendingBackendOperation": {
                        "operation": "repair",
                        "targetRevision": "abc1234567890",
                        "torchBackend": "cu128",
                    },
                },
            )
            with patch("studio_backend.backend_manager.managed_backend_root", return_value=managed):
                with patch.object(
                    BackendManager,
                    "_install_unlocked",
                    side_effect=RuntimeError("uv sync failed"),
                ):
                    with patch(
                        "studio_backend.backend_manager._rollback_managed_environment",
                        return_value=True,
                    ):
                        result = apply_pending_backend_operation(studio_root)
            self.assertTrue(result.get("failed"))
            config = load_config(studio_root)
            self.assertNotIn("pendingBackendOperation", config)
            self.assertNotIn("inProgressBackendOperation", config)
            last = config.get("lastBackendOperation")
            self.assertIsInstance(last, dict)
            self.assertEqual(last.get("state"), "failed")
            self.assertFalse(config.get("backendRecoveryMode"))

    def test_apply_pending_venv_restore_failure_triggers_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            managed = Path(tmp) / "managed"
            managed.mkdir()
            (managed / ".git").mkdir()
            save_config(
                studio_root,
                {
                    "backendMode": "managed",
                    "installedBackendRevision": "oldrev1234567890",
                    "pendingBackendOperation": {
                        "operation": "repair",
                        "targetRevision": "abc1234567890",
                        "torchBackend": "cu128",
                    },
                },
            )
            with patch("studio_backend.backend_manager.managed_backend_root", return_value=managed):
                with patch.object(
                    BackendManager,
                    "_install_unlocked",
                    side_effect=RuntimeError("uv sync failed"),
                ):
                    with patch(
                        "studio_backend.backend_manager._rollback_managed_environment",
                        return_value=False,
                    ):
                        result = apply_pending_backend_operation(studio_root)
            self.assertTrue(result.get("failed"))
            self.assertTrue(result.get("recovery_required"))
            config = load_config(studio_root)
            self.assertTrue(config.get("backendRecoveryMode"))

    def test_apply_pending_success_records_last_operation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            managed = Path(tmp) / "managed"
            managed.mkdir()
            (managed / ".git").mkdir()
            save_config(
                studio_root,
                {
                    "backendMode": "managed",
                    "pendingBackendOperation": {
                        "operation": "repair",
                        "targetRevision": "abc1234567890",
                        "torchBackend": "cu128",
                    },
                },
            )
            with patch("studio_backend.backend_manager.managed_backend_root", return_value=managed):
                with patch.object(
                    BackendManager,
                    "_install_unlocked",
                    return_value={"installed": True, "message": "ok"},
                ):
                    result = apply_pending_backend_operation(studio_root)
            self.assertFalse(result.get("failed"))
            config = load_config(studio_root)
            self.assertNotIn("pendingBackendOperation", config)
            last = config.get("lastBackendOperation")
            self.assertEqual(last.get("state"), "succeeded")
            self.assertEqual(last.get("operation"), "repair")

    def test_apply_pending_external_mode_clears_without_touching_managed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            save_config(
                studio_root,
                {
                    "backendMode": "external",
                    "pendingBackendOperation": {
                        "operation": "update",
                        "targetRevision": "abc1234567890",
                    },
                },
            )
            config_path = studio_root / ".studio" / "config.json"
            config_before = config_path.read_bytes()
            app_data = self.app_data_root
            runtime_root = app_data / "managed-runtimes" / "Irodori-TTS"
            with patch.object(BackendManager, "_install_unlocked") as install_mock:
                result = apply_pending_backend_operation(studio_root)
            self.assertIsNone(result)
            install_mock.assert_not_called()
            config = load_config(studio_root)
            self.assertNotIn("pendingBackendOperation", config)
            self.assertEqual(config_path.read_bytes(), config_before)
            self.assertFalse(runtime_root.exists())

    def test_in_progress_state_triggers_recovery_without_loop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            save_config(
                studio_root,
                {
                    "backendMode": "managed",
                    "inProgressBackendOperation": {
                        "operation": "update",
                        "targetRevision": "abc1234567890",
                        "state": "in_progress",
                    },
                },
            )
            result = apply_pending_backend_operation(studio_root)
            self.assertTrue(result.get("failed"))
            config = load_config(studio_root)
            self.assertNotIn("inProgressBackendOperation", config)
            self.assertTrue(config.get("backendRecoveryMode"))


if __name__ == "__main__":
    unittest.main()
