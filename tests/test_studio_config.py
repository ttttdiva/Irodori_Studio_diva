"""Tests for studio configuration helpers."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

STUDIO_ROOT = Path(__file__).resolve().parents[1]
if str(STUDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDIO_ROOT))

from studio_backend.studio_config import (  # noqa: E402
    DEFAULT_HF_REPO,
    default_config,
    load_config,
    resolve_checkpoint_from_selection,
    save_config,
)

EXPECTED_TESTED_BACKEND_REVISION = "89f9d8fbd4d51ea019867ee1197725ede1df13c5"


class StudioConfigTests(unittest.TestCase):
    def test_default_tested_backend_revision_is_pinned(self) -> None:
        self.assertEqual(
            default_config()["testedBackendRevision"],
            EXPECTED_TESTED_BACKEND_REVISION,
        )
        script = (STUDIO_ROOT / "start-studio.ps1").read_text(encoding="utf-8")
        self.assertIn(
            f'testedBackendRevision = "{EXPECTED_TESTED_BACKEND_REVISION}"',
            script,
        )

    def test_default_model_selection_uses_v41_small(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            config = load_config(studio_root)
            self.assertEqual(config["modelSelection"]["repoId"], DEFAULT_HF_REPO)
            self.assertEqual(config["huggingFaceHomePath"], "")

    def test_hugging_face_home_path_is_persisted_separately_from_backend_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            save_config(studio_root, {"huggingFaceHomePath": "C:/models/irodori"})
            config = load_config(studio_root)
            self.assertEqual(config["huggingFaceHomePath"], "C:/models/irodori")
            self.assertEqual(config["irodoriTtsPath"], "")

    def test_legacy_checkpoint_path_migrates_to_local_selection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            config_dir = studio_root / ".studio"
            config_dir.mkdir()
            (config_dir / "config.json").write_text(
                json.dumps({"checkpointPath": "C:\\models\\model.safetensors"}),
                encoding="utf-8",
            )
            config = load_config(studio_root)
            self.assertEqual(config["modelSelection"]["source"], "local")
            self.assertEqual(
                config["modelSelection"]["checkpointPath"],
                "C:\\models\\model.safetensors",
            )

    def test_resolve_checkpoint_from_hf_repo(self) -> None:
        checkpoint = resolve_checkpoint_from_selection(
            {"source": "huggingface", "repoId": "Aratako/Irodori-TTS-v4.1-Small"}
        )
        self.assertEqual(checkpoint, "Aratako/Irodori-TTS-v4.1-Small")

    def test_save_config_preserves_backend_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            save_config(studio_root, {"backendMode": "managed", "modelSelection": {"source": "huggingface", "repoId": "Aratako/Irodori-TTS-v4.1-Small"}})
            saved = save_config(studio_root, {"torchBackend": "cpu"})
            self.assertEqual(saved["backendMode"], "managed")
            self.assertEqual(saved["modelSelection"]["repoId"], "Aratako/Irodori-TTS-v4.1-Small")


if __name__ == "__main__":
    unittest.main()
