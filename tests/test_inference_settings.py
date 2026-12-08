from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from studio_backend.studio_config import (
    inference_selection_has_saved_preference,
    inference_settings_from_selection,
    load_config,
    merge_inference_into_selection,
    merge_inference_with_defaults,
    save_config,
)


class StudioConfigInferencePersistenceTests(unittest.TestCase):
    def test_round_trip_preserves_last_successful_runtime_selection(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            studio_root = Path(temporary)
            selection = {
                "source": "huggingface",
                "repoId": "Aratako/example/int8-weight-only",
                "modelDevice": "cuda",
                "modelPrecision": "bf16",
                "codecDevice": "cpu",
                "codecPrecision": "fp32",
            }
            save_config(studio_root, {"modelSelection": selection})
            restored = inference_settings_from_selection(
                load_config(studio_root)["modelSelection"]
            )
            self.assertEqual(
                restored,
                {
                    "checkpoint": "Aratako/example/int8-weight-only",
                    "model_device": "cuda",
                    "model_precision": "bf16",
                    "codec_device": "cpu",
                    "codec_precision": "fp32",
                },
            )

    def test_merge_inference_into_selection_updates_checkpoint_and_devices(self) -> None:
        merged = merge_inference_into_selection(
            {
                "source": "local",
                "checkpointPath": "C:/old/model.safetensors",
                "repoId": "Aratako/Irodori-TTS-v4.1-Small",
            },
            {
                "checkpoint": "Aratako/Irodori-TTS-v4.1-Small-Quantized/int8-weight-only",
                "model_device": "cuda",
                "model_precision": "bf16",
                "codec_device": "cuda",
                "codec_precision": "bf16",
            },
        )
        self.assertEqual(merged["repoId"], "Aratako/Irodori-TTS-v4.1-Small-Quantized/int8-weight-only")
        self.assertNotIn("checkpointPath", merged)
        self.assertEqual(merged["modelDevice"], "cuda")
        self.assertEqual(merged["codecPrecision"], "bf16")

    def test_missing_checkpoint_returns_none(self) -> None:
        self.assertIsNone(inference_settings_from_selection({"source": "local"}))

    def test_partial_selection_overlays_checkpoint_only_onto_defaults(self) -> None:
        defaults = {
            "checkpoint": "Aratako/Irodori-TTS-v4.1-Small",
            "model_device": "cpu",
            "model_precision": "fp32",
            "codec_device": "cpu",
            "codec_precision": "fp32",
        }
        merged = merge_inference_with_defaults(
            defaults,
            {"source": "huggingface", "repoId": "Aratako/Irodori-TTS-v4.1-Small"},
        )
        self.assertEqual(merged, defaults)

    def test_legacy_config_without_runtime_fields_keeps_hardware_defaults(self) -> None:
        defaults = {
            "checkpoint": "Aratako/Irodori-TTS-v4.1-Small",
            "model_device": "cpu",
            "model_precision": "fp32",
            "codec_device": "cpu",
            "codec_precision": "fp32",
        }
        with tempfile.TemporaryDirectory() as temporary:
            studio_root = Path(temporary)
            save_config(
                studio_root,
                {
                    "modelSelection": {
                        "source": "huggingface",
                        "repoId": "Aratako/Irodori-TTS-v4.1-Small",
                        "modelDevice": None,
                        "modelPrecision": None,
                    }
                },
            )
            merged = merge_inference_with_defaults(
                defaults,
                load_config(studio_root)["modelSelection"],
            )
        self.assertEqual(merged["model_device"], "cpu")
        self.assertEqual(merged["model_precision"], "fp32")

    def test_saved_cuda_runtime_fields_override_defaults(self) -> None:
        defaults = {
            "checkpoint": "Aratako/Irodori-TTS-v4.1-Small",
            "model_device": "cpu",
            "model_precision": "fp32",
            "codec_device": "cpu",
            "codec_precision": "fp32",
        }
        merged = merge_inference_with_defaults(
            defaults,
            {
                "source": "huggingface",
                "repoId": "Aratako/Irodori-TTS-v4.1-Small",
                "modelDevice": "cuda",
                "modelPrecision": "bf16",
                "codecDevice": "cuda",
                "codecPrecision": "bf16",
            },
        )
        self.assertEqual(merged["model_device"], "cuda")
        self.assertEqual(merged["model_precision"], "bf16")

    def test_saved_preference_detects_runtime_fields_even_with_same_checkpoint(self) -> None:
        checkpoint = "Aratako/Irodori-TTS-v4.1-Small"
        self.assertTrue(
            inference_selection_has_saved_preference(
                {
                    "source": "huggingface",
                    "repoId": checkpoint,
                    "modelDevice": "cuda",
                },
                baseline_checkpoint=checkpoint,
            )
        )
        self.assertFalse(
            inference_selection_has_saved_preference(
                {"source": "huggingface", "repoId": checkpoint},
                baseline_checkpoint=checkpoint,
            )
        )

    def test_custom_hf_repo_without_runtime_is_saved_preference(self) -> None:
        baseline = "Aratako/Irodori-TTS-v4.1-Small"
        self.assertTrue(
            inference_selection_has_saved_preference(
                {
                    "source": "huggingface",
                    "repoId": "Aratako/custom-missing-model",
                },
                baseline_checkpoint=baseline,
            )
        )

    def test_custom_local_path_without_runtime_is_saved_preference(self) -> None:
        baseline = "Aratako/Irodori-TTS-v4.1-Small"
        self.assertTrue(
            inference_selection_has_saved_preference(
                {
                    "source": "local",
                    "checkpointPath": "/tmp/missing-model.safetensors",
                },
                baseline_checkpoint=baseline,
            )
        )


if __name__ == "__main__":
    unittest.main()
