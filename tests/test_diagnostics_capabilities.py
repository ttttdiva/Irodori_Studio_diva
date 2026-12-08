"""Tests for capability reporting from model runtime metadata."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

STUDIO_ROOT = Path(__file__).resolve().parents[1]
if str(STUDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDIO_ROOT))

from studio_backend.diagnostics import build_capabilities  # noqa: E402


class CapabilityReportingTests(unittest.TestCase):
    def test_unloaded_model_reports_no_capabilities(self) -> None:
        caps = build_capabilities({"loaded": False})
        self.assertFalse(caps["referenceAudio"])
        self.assertFalse(caps["lora"])

    def test_loaded_model_uses_runtime_flags(self) -> None:
        caps = build_capabilities({
            "loaded": True,
            "use_caption_condition": True,
            "use_speaker_condition": True,
            "use_duration_predictor": False,
            "supports_reference_audio": True,
            "supports_multiple_reference_audio": True,
            "supports_lora": False,
        })
        self.assertTrue(caps["referenceAudio"])
        self.assertTrue(caps["multipleReferenceAudio"])
        self.assertFalse(caps["lora"])


if __name__ == "__main__":
    unittest.main()
