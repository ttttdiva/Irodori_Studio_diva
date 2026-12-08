from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from studio_backend.hf_cache import (
    IRODORI_HF_HOME_ENV,
    apply_hugging_face_environment,
    configured_hugging_face_home,
)
from studio_backend.studio_config import save_config


class HuggingFaceCacheTests(unittest.TestCase):
    def test_configured_home_maps_to_hub_child_without_creating_directories(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "models" / "irodori"
            save_config(root, {"huggingFaceHomePath": str(home)})
            environment = {"HF_HOME": "old-home", "HF_HUB_CACHE": "old-hub"}

            result = apply_hugging_face_environment(root, environment)

            self.assertEqual(configured_hugging_face_home(root, environment), home.resolve())
            self.assertEqual(
                result,
                {"home": str(home.resolve()), "hub": str((home / "hub").resolve())},
            )
            self.assertEqual(environment["HF_HOME"], str(home.resolve()))
            self.assertEqual(environment["HF_HUB_CACHE"], str((home / "hub").resolve()))
            self.assertEqual(environment["HUGGINGFACE_HUB_CACHE"], str((home / "hub").resolve()))
            self.assertFalse(home.exists())

    def test_environment_fallback_is_opt_in_and_existing_hf_values_are_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "from-env"
            environment = {
                IRODORI_HF_HOME_ENV: str(home),
                "HF_HOME": "old-home",
                "HF_HUB_CACHE": "old-hub",
            }

            result = apply_hugging_face_environment(root, environment)

            self.assertEqual(
                result,
                {"home": str(home.resolve()), "hub": str((home / "hub").resolve())},
            )
            self.assertEqual(environment["HF_HOME"], str(home.resolve()))
            self.assertEqual(environment["HF_HUB_CACHE"], str((home / "hub").resolve()))

    def test_empty_configuration_preserves_process_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = {"HF_HOME": "old-home", "HF_HUB_CACHE": "old-hub"}

            result = apply_hugging_face_environment(Path(temporary), environment)

            self.assertIsNone(result)
            self.assertEqual(environment, {"HF_HOME": "old-home", "HF_HUB_CACHE": "old-hub"})

    def test_invalid_existing_file_is_ignored_at_startup(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            invalid = root / "not-a-directory"
            invalid.write_text("x", encoding="utf-8")
            save_config(root, {"huggingFaceHomePath": str(invalid)})
            environment = {"HF_HOME": "old-home", "HF_HUB_CACHE": "old-hub"}

            result = apply_hugging_face_environment(root, environment)

            self.assertIsNone(result)
            self.assertEqual(environment, {"HF_HOME": "old-home", "HF_HUB_CACHE": "old-hub"})


if __name__ == "__main__":
    unittest.main()
