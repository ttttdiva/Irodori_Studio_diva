"""Reject known adapter/base architecture mismatches before expensive inference."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_ARCHITECTURE_FIELDS = (
    "latent_dim", "latent_patch_size", "model_dim", "num_layers", "num_heads",
    "text_encoder_type", "text_tokenizer_repo", "text_dim", "text_layers", "text_heads",
    "speaker_dim", "speaker_layers", "speaker_heads", "speaker_patch_size",
    "use_caption_condition", "caption_dim", "caption_layers", "caption_heads",
    "flow_parameterization",
)


def validate_lora_base(adapter_path: str, model_config: Any) -> None:
    path = Path(adapter_path) / "config.json"
    if not path.is_file():
        # Older/third-party PEFT adapters may have no Irodori config. The
        # external runtime remains responsible for loading/validating those.
        return
    payload = json.loads(path.read_text(encoding="utf-8"))
    config = payload.get("model") if isinstance(payload, dict) else None
    if not isinstance(config, dict):
        raise ValueError("LoRAのIrodoriモデル構成を確認できません")
    mismatched = [
        key for key in _ARCHITECTURE_FIELDS
        if key in config and hasattr(model_config, key)
        and config[key] != getattr(model_config, key)
    ]
    if mismatched:
        raise ValueError(
            "このLoRAは読み込み中のベースモデルと互換性がありません。"
            "学習時と同じベースモデルを選択してください: " + ", ".join(mismatched)
        )
