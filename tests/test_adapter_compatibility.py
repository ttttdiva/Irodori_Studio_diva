from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from studio_backend.adapter_compatibility import validate_lora_base


class AdapterCompatibilityTests(unittest.TestCase):
    def test_small_lora_is_rejected_on_large_and_accepted_on_matching_base(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            config = {"model_dim": 1280, "num_layers": 12, "text_tokenizer_repo": "modernbert"}
            (Path(temporary) / "config.json").write_text(json.dumps({"model": config}))
            validate_lora_base(temporary, SimpleNamespace(**config))
            with self.assertRaisesRegex(ValueError, "ベースモデル"):
                validate_lora_base(temporary, SimpleNamespace(model_dim=2048, num_layers=24, text_tokenizer_repo="t5gemma2"))

    def test_legacy_adapters_defer_to_upstream_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            validate_lora_base(temporary, SimpleNamespace(model_dim=2048))

    def test_present_but_invalid_config_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "config.json"
            for payload in ("{", "{}", "[]"):
                path.write_text(payload)
                with self.assertRaises(ValueError):
                    validate_lora_base(temporary, SimpleNamespace())
