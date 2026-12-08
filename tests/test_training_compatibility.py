from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio_backend.model_catalog import QUANTIZATION_METADATA_KEY
from studio_backend.training_compatibility import (
    _SMALL_ARCHITECTURE,
    validate_training_checkpoint,
)


class TrainingCompatibilityTests(unittest.TestCase):
    def test_known_small_sources_are_accepted_without_downloading(self) -> None:
        for source in ("Aratako/Irodori-TTS-v4-Small", "Aratako/Irodori-TTS-v4.1-Small", "phasefield-audio/Irodori-TTS-v4.1-Anime"):
            validate_training_checkpoint(source)

    def test_other_families_and_quantized_sources_are_rejected(self) -> None:
        for source in (
            "Aratako/Irodori-TTS-v4-Large",
            "Aratako/Irodori-TTS-v4-Large-Quantized/int8-weight-only",
            "Aratako/Irodori-TTS-v4.1-Small-Quantized/int4-weight-only",
            "Aratako/Irodori-TTS-v4.1-Small-MF",
            "Aratako/Irodori-TTS-500M-v3",
            "custom/unverified", "legacy.pt",
        ):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "Small"):
                validate_training_checkpoint(source)

    def test_local_metadata_not_filename_decides_compatibility(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "renamed.safetensors"
            for config, quantized, accepted in (
                ({**_SMALL_ARCHITECTURE, "flow_parameterization": "rf_velocity"}, False, True),
                ({**_SMALL_ARCHITECTURE, "model_dim": 2048}, False, False),
                ({**_SMALL_ARCHITECTURE, "flow_parameterization": "meanflow"}, False, False),
                (_SMALL_ARCHITECTURE, True, False),
                ({}, False, False),
            ):
                metadata = {"config_json": json.dumps(config)}
                if quantized:
                    metadata[QUANTIZATION_METADATA_KEY] = json.dumps({
                        "format_version": 1, "backend": "torchao",
                        "quantization_type": "int8_weight_only",
                    })
                header = json.dumps({"__metadata__": metadata}).encode()
                path.write_bytes(len(header).to_bytes(8, "little") + header)
                if accepted:
                    validate_training_checkpoint(str(path))
                else:
                    with self.assertRaises(ValueError):
                        validate_training_checkpoint(str(path))


    def test_cached_custom_small_passes_and_cached_large_or_quantized_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "model.safetensors"
            for config, quantized, accepted in (
                (_SMALL_ARCHITECTURE, False, True),
                ({**_SMALL_ARCHITECTURE, "model_dim": 2048}, False, False),
                (_SMALL_ARCHITECTURE, True, False),
            ):
                metadata = {"config_json": json.dumps(config)}
                if quantized:
                    metadata[QUANTIZATION_METADATA_KEY] = json.dumps({
                        "format_version": 1, "backend": "torchao", "quantization_type": "int8_weight_only",
                    })
                header = json.dumps({"__metadata__": metadata}).encode()
                path.write_bytes(len(header).to_bytes(8, "little") + header)
                with patch("studio_backend.training_compatibility.find_cached_checkpoint", return_value=path) as cache:
                    if accepted:
                        validate_training_checkpoint("custom/cached-small")
                    else:
                        with self.assertRaises(ValueError):
                            validate_training_checkpoint("custom/cached-small")
                    cache.assert_called_once_with("custom/cached-small")

    def test_known_anime_source_does_not_bypass_incompatible_cached_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "model.safetensors"
            config = {**_SMALL_ARCHITECTURE, "model_dim": 2048}
            header = json.dumps({"__metadata__": {"config_json": json.dumps(config)}}).encode()
            path.write_bytes(len(header).to_bytes(8, "little") + header)
            with patch("studio_backend.training_compatibility.find_cached_checkpoint", return_value=path):
                with self.assertRaises(ValueError):
                    validate_training_checkpoint("phasefield-audio/Irodori-TTS-v4.1-Anime")
