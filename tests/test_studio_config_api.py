"""Tests for studio config API write boundaries."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

STUDIO_ROOT = Path(__file__).resolve().parents[1]
if str(STUDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDIO_ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from studio_backend.bootstrap_app import create_bootstrap_app  # noqa: E402
from studio_backend.studio_config import load_config, save_config  # noqa: E402


class StudioConfigApiTests(unittest.TestCase):
    def test_bootstrap_cpu_precision_is_fp32_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            client = TestClient(create_bootstrap_app(studio_root))
            response = client.get("/api/bootstrap")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["precisions"]["cpu"], ["fp32"])

    def test_generic_config_ignores_external_path_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            valid_path = studio_root / "Irodori-TTS"
            valid_path.mkdir()
            (valid_path / "pyproject.toml").write_text("name='x'", encoding="utf-8")
            (valid_path / "irodori_tts").mkdir()
            (valid_path / "irodori_tts" / "inference_runtime.py").write_text("", encoding="utf-8")
            save_config(
                studio_root,
                {
                    "backendMode": "external",
                    "irodoriTtsPath": str(valid_path.resolve()),
                },
            )

            client = TestClient(create_bootstrap_app(studio_root))
            response = client.post(
                "/api/studio/config",
                json={"irodori_tts_path": str(studio_root)},
            )
            self.assertEqual(response.status_code, 200)

            config = load_config(studio_root)
            self.assertEqual(config["irodoriTtsPath"], str(valid_path.resolve()))

    def test_generic_config_does_not_accept_invalid_path_field(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            original_path = str((studio_root / "original").resolve())
            save_config(studio_root, {"irodoriTtsPath": original_path})

            client = TestClient(create_bootstrap_app(studio_root))
            response = client.post(
                "/api/studio/config",
                json={"irodori_tts_path": str(studio_root)},
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(load_config(studio_root)["irodoriTtsPath"], original_path)

    def test_hugging_face_home_path_is_an_explicit_local_config_field(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            client = TestClient(create_bootstrap_app(studio_root))
            response = client.post(
                "/api/studio/config",
                json={"hugging_face_home_path": "C:/models/irodori"},
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                load_config(studio_root)["huggingFaceHomePath"],
                "C:/models/irodori",
            )

    def test_hugging_face_home_path_rejects_an_existing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            invalid = studio_root / "not-a-directory"
            invalid.write_text("x", encoding="utf-8")
            client = TestClient(create_bootstrap_app(studio_root))
            response = client.post(
                "/api/studio/config",
                json={"hugging_face_home_path": str(invalid)},
            )
            self.assertEqual(response.status_code, 422)

    def test_switching_model_source_clears_the_other_locator(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = Path(tmp)
            save_config(
                studio_root,
                {
                    "modelSelection": {
                        "source": "local",
                        "checkpointPath": "C:/old/model.safetensors",
                    }
                },
            )
            client = TestClient(create_bootstrap_app(studio_root))

            repo_response = client.post(
                "/api/studio/config",
                json={
                    "model_source": "huggingface",
                    "model_repo_id": "Aratako/Irodori-TTS-v4.1-Small",
                },
            )
            self.assertEqual(repo_response.status_code, 200)
            selection = load_config(studio_root)["modelSelection"]
            self.assertNotIn("checkpointPath", selection)
            self.assertEqual(selection["repoId"], "Aratako/Irodori-TTS-v4.1-Small")

            local_response = client.post(
                "/api/studio/config",
                json={
                    "model_source": "local",
                    "model_checkpoint_path": "C:/new/model.safetensors",
                },
            )
            self.assertEqual(local_response.status_code, 200)
            selection = local_response.json()["modelSelection"]
            self.assertNotIn("repoId", selection)
            self.assertEqual(selection["checkpointPath"], "C:/new/model.safetensors")


if __name__ == "__main__":
    unittest.main()
