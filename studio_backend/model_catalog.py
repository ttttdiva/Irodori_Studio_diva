from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

QUANTIZATION_METADATA_KEY = "irodori_quantization_json"
MAX_SAFETENSORS_HEADER_BYTES = 64 * 1024 * 1024

QUANTIZATION_TYPES_BY_SUBFOLDER = {
    "int8-weight-only": "int8_weight_only",
    "int8-dynamic": "int8_dynamic_activation_int8_weight",
    "int4-weight-only": "int4_weight_only",
    "float8-weight-only": "float8_weight_only",
    "float8-dynamic": "float8_dynamic_activation_float8_weight",
}

_QUANTIZATION_LABELS = {
    "int8_weight_only": "INT8 Weight-only",
    "int8_dynamic_activation_int8_weight": "INT8 Dynamic",
    "int4_weight_only": "INT4 Weight-only",
    "float8_weight_only": "FP8 Weight-only",
    "float8_dynamic_activation_float8_weight": "FP8 Dynamic",
}


@dataclass(frozen=True)
class OfficialModel:
    id: str
    name: str
    description: str
    repo_id: str
    subfolder: str | None
    relative_directory: Path
    tier: str
    recommended: bool = False
    experimental: bool = False
    installable: bool = False
    official: bool = True

    @property
    def hf_source(self) -> str:
        return f"{self.repo_id}/{self.subfolder}" if self.subfolder else self.repo_id

    @property
    def relative_checkpoint(self) -> Path:
        return self.relative_directory / "model.safetensors"


OFFICIAL_MODELS = (
    OfficialModel(
        id="irodori-v5-small", name="Irodori v5 Small",
        description="声質・演技の分離、自然言語タグ、最長60秒の新世代モデル",
        repo_id="Aratako/Irodori-TTS-v5-Small", subfolder=None,
        relative_directory=Path("Irodori-TTS-v5-Small"), tier="standard",
    ),
    OfficialModel(
        id="irodori-v5-small-mf", name="Irodori v5 Small MF（高速）",
        description="MeanFlow・標準4ステップ。参照音声と演技タグ対応、Voice Caption・CFG調整なし",
        repo_id="Aratako/Irodori-TTS-v5-Small-MF", subfolder=None,
        relative_directory=Path("Irodori-TTS-v5-Small-MF"), tier="standard",
    ),
    OfficialModel(
        id="irodori-v4.1-small-standard",
        name="Irodori v4.1 Small",
        description="品質を優先する標準モデル",
        repo_id="Aratako/Irodori-TTS-v4.1-Small",
        subfolder=None,
        relative_directory=Path("Irodori-TTS-v4.1-Small"),
        tier="standard",
        recommended=True,
    ),
    OfficialModel(
        id="irodori-v4-large-standard",
        name="Irodori v4 Large",
        description="3.29Bパラメータの高品質フル精度モデル（高VRAM向け）",
        repo_id="Aratako/Irodori-TTS-v4-Large",
        subfolder=None,
        relative_directory=Path("Irodori-TTS-v4-Large"),
        tier="high-quality",
    ),
    OfficialModel(
        id="irodori-v4-large-int8-weight-only",
        name="Irodori v4 Large INT8",
        description="BF16演算の省メモリLarge。チェックポイント約3,662 MiB（VRAM必要量ではありません）",
        repo_id="Aratako/Irodori-TTS-v4-Large-Quantized",
        subfolder="int8-weight-only",
        relative_directory=Path("Irodori-TTS-v4-Large-Quantized") / "int8-weight-only",
        tier="memory-saving",
    ),
    OfficialModel(
        id="irodori-v4-large-int8-dynamic",
        name="Irodori v4 Large INT8 Dynamic",
        description="動的INT8量子化Large。CUDA環境で検証されたモデル",
        repo_id="Aratako/Irodori-TTS-v4-Large-Quantized",
        subfolder="int8-dynamic",
        relative_directory=Path("Irodori-TTS-v4-Large-Quantized") / "int8-dynamic",
        tier="memory-saving",
    ),
    OfficialModel(
        id="irodori-v4-large-int4-weight-only",
        name="Irodori v4 Large INT4",
        description="最小サイズのLarge。CUDA Compute Capability 8.0以上が必要",
        repo_id="Aratako/Irodori-TTS-v4-Large-Quantized",
        subfolder="int4-weight-only",
        relative_directory=Path("Irodori-TTS-v4-Large-Quantized") / "int4-weight-only",
        tier="memory-saving",
    ),
    OfficialModel(
        id="irodori-v4-large-float8-weight-only",
        name="Irodori v4 Large FP8",
        description="FP8重みのLarge。CUDA Compute Capability 8.9以上が必要",
        repo_id="Aratako/Irodori-TTS-v4-Large-Quantized",
        subfolder="float8-weight-only",
        relative_directory=Path("Irodori-TTS-v4-Large-Quantized") / "float8-weight-only",
        tier="memory-saving",
    ),
    OfficialModel(
        id="irodori-v4-large-float8-dynamic",
        name="Irodori v4 Large FP8 Dynamic",
        description="動的FP8量子化Large。CUDA Compute Capability 8.9以上が必要",
        repo_id="Aratako/Irodori-TTS-v4-Large-Quantized",
        subfolder="float8-dynamic",
        relative_directory=Path("Irodori-TTS-v4-Large-Quantized") / "float8-dynamic",
        tier="memory-saving",
    ),
    OfficialModel(
        id="irodori-v4.1-small-int8-weight-only",
        name="Irodori v4.1 Small INT8",
        description="品質と省VRAMのバランスを取る推奨量子化モデル",
        repo_id="Aratako/Irodori-TTS-v4.1-Small-Quantized",
        subfolder="int8-weight-only",
        relative_directory=Path("Irodori-TTS-v4.1-Small-Quantized") / "int8-weight-only",
        tier="memory-saving",
        recommended=True,
        installable=True,
    ),
    OfficialModel(
        id="irodori-v4.1-small-int4-weight-only",
        name="Irodori v4.1 Small INT4",
        description="VRAMをさらに抑える実験的な量子化モデル",
        repo_id="Aratako/Irodori-TTS-v4.1-Small-Quantized",
        subfolder="int4-weight-only",
        relative_directory=Path("Irodori-TTS-v4.1-Small-Quantized") / "int4-weight-only",
        tier="minimum-memory",
        experimental=True,
        installable=True,
    ),
    OfficialModel(
        id="irodori-v3-500m",
        name="Irodori v3 Base (500M)",
        description="Irodori v3の標準ベースモデル",
        repo_id="Aratako/Irodori-TTS-500M-v3",
        subfolder=None,
        relative_directory=Path("Irodori-TTS-500M-v3"),
        tier="standard",
        installable=True,
    ),
    OfficialModel(
        id="irodori-v3-600m-voice-design",
        name="Irodori v3 VoiceDesign (600M)",
        description="キャプションで声質を指定できるIrodori v3モデル",
        repo_id="Aratako/Irodori-TTS-600M-v3-VoiceDesign",
        subfolder=None,
        relative_directory=Path("Irodori-TTS-600M-v3-VoiceDesign"),
        tier="voice-design",
        installable=True,
    ),
)

# Curated community checkpoints are catalog entries for convenience, but they
# are not part of the official Irodori-TTS upstream model set.  Keep the
# repository root as the source so the external runtime fetches only the root
# model.safetensors and tokenizer/* files.
COMMUNITY_MODELS = (
    OfficialModel(
        id="irodori-v4.1-anime",
        name="Irodori-TTS v4.1 Anime",
        description=(
            "phasefield-audio提供のフル精度コミュニティモデル"
            "（Irodori-TTS公式upstreamではありません）"
        ),
        repo_id="phasefield-audio/Irodori-TTS-v4.1-Anime",
        subfolder=None,
        relative_directory=Path("Irodori-TTS-v4.1-Anime"),
        tier="community",
        official=False,
    ),
)

CATALOG_MODELS = OFFICIAL_MODELS + COMMUNITY_MODELS
OFFICIAL_MODELS_BY_ID = {model.id: model for model in OFFICIAL_MODELS}


_EMOJI_MODEL_REPOS = {
    "Aratako/Irodori-TTS-v4-Small",
    "Aratako/Irodori-TTS-v4.1-Small",
    "Aratako/Irodori-TTS-v4-Large",
    "Aratako/Irodori-TTS-v4.1-Small-Quantized",
    "Aratako/Irodori-TTS-v4-Large-Quantized",
}


def supports_official_performance_emoji(checkpoint: str) -> bool:
    """Recognize official v4 families, including installed and HF-cache paths.

    The runtime's version=4 also describes older v3 models. Do not infer the
    annotation contract from that broad runtime family or unknown fine-tunes.
    """
    source = checkpoint.replace("\\", "/").strip("/")
    folded = source.casefold()
    parts = set(folded.split("/"))
    return any(
        folded == repo.casefold() or folded.startswith(repo.casefold() + "/")
        or repo.split("/")[-1].casefold() in parts
        or ("models--" + repo.replace("/", "--")).casefold() in parts
        for repo in _EMOJI_MODEL_REPOS
    )


def standard_checkpoint(irodori_root: Path) -> str:
    model = OFFICIAL_MODELS_BY_ID["irodori-v4.1-small-standard"]
    local = irodori_root / "models" / model.relative_checkpoint
    if local.is_file():
        inspected = inspect_checkpoint(local)
        if inspected["metadata_error"] is None and inspected["quantization"] is None:
            return str(local.absolute())
    return model.hf_source


def shared_v5_checkpoint(source: str) -> Path | None:
    if source not in {"Aratako/Irodori-TTS-v5-Small", "Aratako/Irodori-TTS-v5-Small-MF"}:
        return None
    configured = os.environ.get("IRODORI_MODEL_ROOT")
    root = Path(configured).expanduser() if configured else Path(Path(__file__).resolve().anchor) / "AI" / "models" / "Cold_F" / "tts"
    directory = root / source.rsplit("/", 1)[-1]
    checkpoint = directory / "model.safetensors"
    if checkpoint.is_file() and (directory / "tokenizer" / "tokenizer.json").is_file() and (directory / "tokenizer" / "tokenizer_config.json").is_file():
        return checkpoint.absolute()
    return None


def find_cached_checkpoint(
    source: str,
    *,
    cache_dir: Path | None = None,
) -> Path | None:
    """Find a checkpoint in the official HF cache without network access."""

    parts = [part for part in str(source).strip().split("/") if part]
    if len(parts) < 2:
        return None
    repo_id = "/".join(parts[:2])
    subfolder = "/".join(parts[2:])
    filename = f"{subfolder}/model.safetensors" if subfolder else "model.safetensors"
    try:
        from huggingface_hub import try_to_load_from_cache

        kwargs: dict[str, Any] = {
            "repo_id": repo_id,
            "filename": filename,
            "revision": None,
        }
        if cache_dir is not None:
            kwargs["cache_dir"] = str(cache_dir)
        resolved = try_to_load_from_cache(**kwargs)
    except (ImportError, OSError, RuntimeError, TypeError, ValueError):
        return None
    if not isinstance(resolved, (str, Path)):
        return None
    path = Path(resolved).expanduser()
    # HF snapshots normally symlink to extensionless blobs. Keep the snapshot
    # filename and tokenizer neighbours for metadata inspection and loading.
    return path.absolute() if path.is_file() else None


def _configured_hf_hub_cache() -> Path | None:
    raw = (
        os.environ.get("HF_HUB_CACHE")
        or os.environ.get("HUGGINGFACE_HUB_CACHE")
        or ""
    ).strip()
    return Path(raw).expanduser() if raw else None


def read_safetensors_metadata(path: Path) -> dict[str, str]:
    """Read only the bounded JSON header; model tensors never enter memory."""
    file_size = path.stat().st_size
    with path.open("rb") as handle:
        raw_length = handle.read(8)
        if len(raw_length) != 8:
            raise ValueError("Safetensorsヘッダーがありません")
        header_length = int.from_bytes(raw_length, "little", signed=False)
        if header_length <= 0 or header_length > MAX_SAFETENSORS_HEADER_BYTES:
            raise ValueError("Safetensorsヘッダーサイズが不正です")
        if 8 + header_length > file_size:
            raise ValueError("Safetensorsファイルが途中で切れています")
        header = json.loads(handle.read(header_length).decode("utf-8"))
    if not isinstance(header, dict):
        raise ValueError("SafetensorsヘッダーがJSONオブジェクトではありません")
    metadata = header.get("__metadata__", {})
    if not isinstance(metadata, dict):
        raise ValueError("Safetensorsメタデータが不正です")
    return {str(key): str(value) for key, value in metadata.items()}


def parse_quantization_metadata(metadata: dict[str, str]) -> dict[str, Any] | None:
    raw = metadata.get(QUANTIZATION_METADATA_KEY)
    if raw is None:
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("量子化メタデータが不正です") from exc
    if not isinstance(payload, dict):
        raise ValueError("量子化メタデータがJSONオブジェクトではありません")
    quantization_type = str(payload.get("quantization_type", "")).strip()
    if payload.get("format_version") != 1 or payload.get("backend") != "torchao":
        raise ValueError("未対応の量子化メタデータ形式です")
    if quantization_type not in _QUANTIZATION_LABELS:
        raise ValueError("未対応の量子化方式です")
    return {
        **payload,
        "quantization_type": quantization_type,
        "label": _QUANTIZATION_LABELS.get(quantization_type, quantization_type),
    }


def inspect_checkpoint(path: Path) -> dict[str, Any]:
    logical_path = path.expanduser().absolute()
    result: dict[str, Any] = {
        "path": str(logical_path),
        "size_bytes": logical_path.stat().st_size,
        "quantization": None,
        "metadata_error": None,
    }
    if logical_path.suffix.lower() != ".safetensors":
        return result
    try:
        result["quantization"] = parse_quantization_metadata(
            read_safetensors_metadata(logical_path)
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        result["metadata_error"] = str(exc)
    return result


def _local_model_id(path: Path) -> str:
    digest = hashlib.sha256(str(path.resolve()).casefold().encode("utf-8")).hexdigest()[:16]
    return f"local-{digest}"


def _display_name(path: Path) -> str:
    if path.name == "model.safetensors":
        return path.parent.name
    return path.stem


def quantization_compatibility(
    quantization: dict[str, Any] | None,
    *,
    torchao_available: bool,
    cuda_capability: tuple[int, int] | None,
) -> tuple[bool, str | None]:
    if quantization is None:
        return True, None
    if not torchao_available:
        return False, "量子化モデルの読込に必要なTorchAOがありません"
    if quantization.get("quantization_type") == "int4_weight_only":
        if cuda_capability is None or cuda_capability < (8, 0):
            return False, "INT4にはCompute Capability 8.0以上のCUDA GPUが必要です"
    if str(quantization.get("quantization_type", "")).startswith("float8_"):
        if cuda_capability is None or cuda_capability < (8, 9):
            return False, "FP8にはCompute Capability 8.9以上のCUDA GPUが必要です"
    return True, "量子化モデルはBF16演算を使用します。公式検証はNVIDIA CUDA環境です"


def _entry_from_path(
    path: Path,
    *,
    official: OfficialModel | None,
    torchao_available: bool,
    cuda_capability: tuple[int, int] | None,
    source_override: str | None = None,
    installed: bool = True,
    cached: bool = False,
) -> dict[str, Any]:
    inspected = inspect_checkpoint(path)
    supported, compatibility_message = quantization_compatibility(
        inspected["quantization"],
        torchao_available=torchao_available,
        cuda_capability=cuda_capability,
    )
    if inspected["metadata_error"]:
        supported = False
        compatibility_message = inspected["metadata_error"]
    if official and official.subfolder:
        expected_type = QUANTIZATION_TYPES_BY_SUBFOLDER[official.subfolder]
        if (inspected["quantization"] or {}).get("quantization_type") != expected_type:
            supported = False
            compatibility_message = "公式モデルの配置と量子化メタデータが一致しません"
    elif official and inspected["quantization"] is not None:
        supported = False
        compatibility_message = "フル精度モデルの配置に量子化チェックポイントがあります"
    return {
        "id": official.id if official else _local_model_id(path),
        "name": official.name if official else _display_name(path),
        "description": official.description if official else "Irodori-TTSで検出したローカルモデル",
        "source": source_override or inspected["path"],
        "hf_source": official.hf_source if official else None,
        "path": inspected["path"],
        "installed": installed,
        "cached": cached,
        "cache_path": inspected["path"] if cached else None,
        "installable": False,
        "official": bool(official and official.official),
        "tier": official.tier if official else "custom",
        "recommended": bool(official and official.recommended),
        "experimental": bool(official and official.experimental),
        "size_bytes": inspected["size_bytes"],
        "quantization": inspected["quantization"],
        "supported": supported,
        "compatibility_message": compatibility_message,
    }


def build_model_catalog(
    irodori_root: Path,
    *,
    cuda_capability: tuple[int, int] | None = None,
    torchao_available: bool | None = None,
) -> list[dict[str, Any]]:
    models_root = irodori_root / "models"
    outputs_root = irodori_root / "outputs"
    has_torchao = (
        importlib.util.find_spec("torchao") is not None
        if torchao_available is None
        else torchao_available
    )
    # Resolve only for identity/deduplication, never as a loadable source path.
    catalog_paths = {
        (models_root / model.relative_checkpoint).resolve() for model in CATALOG_MODELS
    }
    discovered: set[Path] = set()
    for root in (models_root, outputs_root):
        if not root.is_dir():
            continue
        discovered.update(
            path.absolute()
            for path in root.glob("**/model.safetensors")
            if ".studio-downloads" not in path.parts
        )
        discovered.update(
            path.absolute()
            for path in root.glob("**/checkpoint_*.pt")
            if ".studio-downloads" not in path.parts
        )

    entries: list[dict[str, Any]] = []
    hf_cache_dir = _configured_hf_hub_cache()
    for model in CATALOG_MODELS:
        path = (models_root / model.relative_checkpoint).absolute()
        if path.is_file():
            entries.append(
                _entry_from_path(
                    path,
                    official=model,
                    torchao_available=has_torchao,
                    cuda_capability=cuda_capability,
                )
            )
            continue
        shared_path = shared_v5_checkpoint(model.hf_source)
        if shared_path is not None:
            catalog_paths.add(shared_path.resolve())
            entries.append(_entry_from_path(shared_path, official=model, torchao_available=has_torchao,
                                            cuda_capability=cuda_capability))
            continue
        cached_path = find_cached_checkpoint(model.hf_source, cache_dir=hf_cache_dir)
        if cached_path is not None:
            entries.append(
                _entry_from_path(
                    cached_path,
                    official=model,
                    torchao_available=has_torchao,
                    cuda_capability=cuda_capability,
                    source_override=model.hf_source,
                    installed=False,
                    cached=True,
                )
            )
            continue
        quantization_type = QUANTIZATION_TYPES_BY_SUBFOLDER.get(model.subfolder)
        quantization = (
            {
                "quantization_type": quantization_type,
                "label": _QUANTIZATION_LABELS[quantization_type],
                "profile": "core",
            }
            if quantization_type else None
        )
        supported, compatibility_message = quantization_compatibility(
            quantization, torchao_available=has_torchao, cuda_capability=cuda_capability
        )
        entries.append(
            {
                "id": model.id,
                "name": model.name,
                "description": model.description,
                "source": model.hf_source,
                "hf_source": model.hf_source,
                "path": None,
                "installed": False,
                "cached": False,
                "cache_path": None,
                "installable": model.installable,
                "official": model.official,
                "tier": model.tier,
                "recommended": model.recommended,
                "experimental": model.experimental,
                "size_bytes": None,
                "quantization": quantization,
                "supported": supported,
                "compatibility_message": compatibility_message,
            }
        )

    for path in sorted(discovered):
        identity = path.resolve()
        if identity in catalog_paths:
            continue
        catalog_paths.add(identity)
        entries.append(
            _entry_from_path(
                path,
                official=None,
                torchao_available=has_torchao,
                cuda_capability=cuda_capability,
            )
        )
    return entries
