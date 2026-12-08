"""Cheap preflight for Studio's Small-only upstream training templates.

This deliberately reads configuration, never checkpoint tensors, and never downloads.
Large inference is independent of Studio's guided training support.
"""
from __future__ import annotations

import json
from pathlib import Path

from studio_backend.model_catalog import (
    find_cached_checkpoint,
    parse_quantization_metadata,
    read_safetensors_metadata,
)

SMALL_TRAINING_SOURCES = frozenset({
    "Aratako/Irodori-TTS-v4-Small",
    "Aratako/Irodori-TTS-v4.1-Small",
    # Existing catalog entry; its model card identifies the full-precision
    # repository root as a v4.1-Small fine-tune (quantized subfolders excluded).
    "phasefield-audio/Irodori-TTS-v4.1-Anime",
})
TRAINING_COMPATIBILITY_MESSAGE = (
    "Studioの学習はv4 / v4.1 Smallのフル精度ベースモデルに対応しています。"
    "Large・量子化・MeanFlow・v2/v3はこの学習設定では使用できません。"
    "読み上げ用モデルとは別にAratako/Irodori-TTS-v4.1-Smallを選択してください"
)
# Architecture identifiers from upstream configs/train_v4_small_{lora,speaker_inversion}.yaml.
_SMALL_ARCHITECTURE = {
    "latent_dim": 32,
    "latent_patch_size": 1,
    "text_tokenizer_repo": "sbintuitions/modernbert-ja-310m",
    "text_encoder_type": "pretrained",
    "model_dim": 1280,
    "num_layers": 12,
    "num_heads": 20,
    "speaker_dim": 768,
    "speaker_layers": 8,
    "speaker_heads": 12,
    "speaker_patch_size": 4,
    "use_caption_condition": True,
    "use_duration_predictor": True,
}


def validate_training_checkpoint(checkpoint: str) -> None:
    source = str(checkpoint).strip()
    path = Path(source).expanduser()
    if path.suffix.lower() == ".pt":
        raise ValueError(
            "この.ptのモデル構成は読み込み前に安全に確認できません。"
            "互換Smallのsafetensorsまたは確認済みHubモデルを選択してください"
        )
    if path.suffix.lower() != ".safetensors":
        # The official HF cache lookup is strictly local. It preserves custom
        # Small fine-tunes/resumes without downloading or trusting a repo name.
        cached = find_cached_checkpoint(source)
        if cached is not None:
            path = cached
        elif source in SMALL_TRAINING_SOURCES:
            return
        else:
            raise ValueError(
                TRAINING_COMPATIBILITY_MESSAGE
                + "。未確認のHubモデルは既存HFキャッシュのメタデータを確認できません。"
                "互換Smallのローカルsafetensorsを指定してください"
            )
    if not path.is_file():
        raise FileNotFoundError(f"学習用チェックポイントが見つかりません: {path}")
    metadata = read_safetensors_metadata(path)
    if parse_quantization_metadata(metadata) is not None:
        raise ValueError(TRAINING_COMPATIBILITY_MESSAGE)
    try:
        config = json.loads(metadata.get("config_json", "null"))
    except json.JSONDecodeError as exc:
        raise ValueError("学習用チェックポイントのconfig_jsonが不正です") from exc
    if not isinstance(config, dict):
        raise ValueError("学習用チェックポイントのモデル構成を確認できません")
    if (
        any(config.get(key) != expected for key, expected in _SMALL_ARCHITECTURE.items())
        or config.get("flow_parameterization", "rf_velocity") != "rf_velocity"
    ):
        raise ValueError(TRAINING_COMPATIBILITY_MESSAGE)
