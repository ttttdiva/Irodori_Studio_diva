"""Tests for atomic external backend path apply."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

STUDIO_ROOT = Path(__file__).resolve().parents[1]
if str(STUDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDIO_ROOT))

from studio_backend import managed_runtime  # noqa: E402
from studio_backend.backend_manager import apply_external_backend_path  # noqa: E402
from studio_backend.studio_config import load_config  # noqa: E402


class ExternalBackendApplyTests(unittest.TestCase):
    def test_apply_rejects_invalid_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            with self.assertRaises(ValueError):
                apply_external_backend_path(studio_root, str(studio_root))

    def test_apply_saves_valid_external_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            backend = studio_root / "Irodori-TTS"
            backend.mkdir()
            (backend / "pyproject.toml").write_text("name='x'", encoding="utf-8")
            (backend / "irodori_tts").mkdir()
            (backend / "irodori_tts" / "inference_runtime.py").write_text("", encoding="utf-8")
            app_data = Path(tmp) / "appdata" / "Irodori Studio"
            with patch.object(managed_runtime, "studio_app_data_root", return_value=app_data):
                result = apply_external_backend_path(studio_root, str(backend))
            self.assertTrue(result["applied"])
            config = load_config(studio_root)
            self.assertEqual(config["backendMode"], "external")
            self.assertTrue(str(config["irodoriTtsPath"]).endswith("Irodori-TTS"))
            runtime_root = app_data / "managed-runtimes" / "Irodori-TTS"
            self.assertTrue((runtime_root / "managed-transition.lock").is_file())
            self.assertFalse((runtime_root / "active-runtime.json").exists())

    def test_managed_to_external_switch_waits_for_managed_operation_without_reading_marker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp) / "studio"
            backend = Path(tmp) / "external-engine"
            backend.mkdir()
            (backend / "pyproject.toml").write_text("name='x'", encoding="utf-8")
            (backend / "irodori_tts").mkdir()
            (backend / "irodori_tts" / "inference_runtime.py").write_text("original", encoding="utf-8")
            external_source = backend / "irodori_tts" / "inference_runtime.py"
            source_before = external_source.read_bytes()
            app_data = Path(tmp) / "appdata" / "Irodori Studio"
            marker = app_data / "managed-runtimes" / "Irodori-TTS" / "active-runtime.json"
            marker.parent.mkdir(parents=True)
            marker_bytes = b"malformed marker must remain unconsulted"
            marker.write_bytes(marker_bytes)
            from studio_backend.studio_config import save_config

            save_config(studio_root, {"backendMode": "managed", "torchBackend": "cu128"})

            with (
                patch.object(managed_runtime, "studio_app_data_root", return_value=app_data),
                patch.object(
                    managed_runtime,
                    "_select_managed_python_locked",
                    side_effect=AssertionError("external switch must not read marker"),
                ),
            ):
                result = apply_external_backend_path(studio_root, str(backend))

            self.assertTrue(result["applied"])
            self.assertEqual(load_config(studio_root)["backendMode"], "external")
            self.assertEqual(marker.read_bytes(), marker_bytes)
            self.assertEqual(external_source.read_bytes(), source_before)
            self.assertTrue((marker.parent / "managed-transition.lock").is_file())


if __name__ == "__main__":
    unittest.main()
