"""Tests for backend update revision pinning."""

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
from studio_backend.backend_manager import BackendManager  # noqa: E402
from studio_backend.studio_config import save_config  # noqa: E402


class BackendUpdateRevisionTests(unittest.TestCase):
    @patch("studio_backend.backend_manager._run")
    @patch(
        "studio_backend.backend_manager._git_fetch_latest_revision",
        return_value="abc1234567890abcdef0123456789abcdef",
    )
    @patch("studio_backend.backend_manager._git_revision")
    def test_update_uses_explicit_revision_not_tested_default(
        self, mock_revision, *_mocks: object,
    ) -> None:
        revisions = [
            "oldrev1234567890",
            "abc1234567890abcdef0123456789abcdef",
            "abc1234567890abcdef0123456789abcdef",
        ]
        mock_revision.side_effect = revisions

        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            managed = studio_root / "managed"
            managed.mkdir()
            (managed / ".git").mkdir()
            save_config(
                studio_root,
                {
                    "backendMode": "managed",
                    "testedBackendRevision": "tested999",
                },
            )

            checkout_calls: list[str] = []

            def fake_run(command, *, cwd=None, timeout=3600.0):
                if command[1] == "checkout":
                    checkout_calls.append(command[2])
                from subprocess import CompletedProcess

                return CompletedProcess(command, 0, stdout="", stderr="")

            with patch("studio_backend.backend_manager.managed_backend_root", return_value=managed):
                with patch.object(managed_runtime, "studio_app_data_root", return_value=studio_root / "appdata"):
                    with patch("studio_backend.backend_manager._run", side_effect=fake_run):
                        with patch("studio_backend.backend_manager.is_irodori_root", return_value=True):
                            with patch.object(
                                BackendManager,
                                "_install_unlocked",
                                return_value={"installed": True},
                            ) as install_mock:
                                manager = BackendManager(studio_root, bootstrap_only=True)
                                manager.update()

            install_mock.assert_called_once()
            assert install_mock.call_args.kwargs["checkout_revision"] == "abc1234567890abcdef0123456789abcdef"


if __name__ == "__main__":
    unittest.main()
