"""Tests for managed backend status reporting."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

STUDIO_ROOT = Path(__file__).resolve().parents[1]
if str(STUDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDIO_ROOT))

from studio_backend.backend_manager import BackendManager  # noqa: E402


class BackendManagerStatusTests(unittest.TestCase):
    def test_status_reports_external_mode_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            manager = BackendManager(studio_root)
            status = manager.status()
            self.assertEqual(status["mode"], "external")
            self.assertFalse(status["installed"])

    @patch("studio_backend.backend_manager._git_revision", return_value="abc123")
    @patch("studio_backend.backend_manager._git_fetch_latest_revision", return_value="def456")
    @patch("studio_backend.backend_manager.is_irodori_root", return_value=True)
    def test_status_when_managed_installed(self, *_mocks: object) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            managed = studio_root / "managed"
            managed.mkdir()
            (managed / "pyproject.toml").write_text("name='x'", encoding="utf-8")
            (managed / "irodori_tts").mkdir()
            (managed / "irodori_tts" / "inference_runtime.py").write_text("", encoding="utf-8")
            with patch("studio_backend.backend_manager.managed_backend_root", return_value=managed):
                from studio_backend.studio_config import save_config

                save_config(studio_root, {"backendMode": "managed"})
                manager = BackendManager(studio_root)
                status = manager.status()
                self.assertTrue(status["installed"])
                self.assertEqual(status["current_revision"], "abc123")


if __name__ == "__main__":
    unittest.main()
