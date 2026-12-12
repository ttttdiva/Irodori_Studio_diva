from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from studio_backend.drama3_service import _validate_loopback_url
from studio_backend.torch_profiles import validate_torch_backend_profile


class NamedRequest(BaseModel):
    """Base schema for user-named resources with normalized surrounding whitespace."""

    @field_validator("name", mode="before", check_fields=False)
    @classmethod
    def strip_resource_name(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


_OPERATION_PATTERN = r"^(?:run_[A-Za-z0-9_-]{1,128}|[0-9a-f]{32})$"
_JOB_PATTERN = r"^[0-9a-f]{32}$"


class ModelUnloadRequest(BaseModel):
    operation_id: str | None = Field(default=None, pattern=_OPERATION_PATTERN)


class ModelLoadRequest(BaseModel):
    """Select one resident inference engine and its model.

    ``checkpoint`` remains the canonical Irodori field.  Drama3 clients may use
    the shorter ``model`` field, so both forms are accepted and normalized in
    both directions for persistence/front-end compatibility.
    """

    operation_id: str | None = Field(default=None, pattern=_OPERATION_PATTERN)
    engine: Literal["irodori", "drama3"] = "irodori"
    checkpoint: str | None = None
    model: str | None = None
    model_device: str = "cuda"
    model_precision: Literal["fp32", "bf16"] = "bf16"
    codec_device: str = "cuda"
    codec_precision: Literal["fp32", "bf16"] = "bf16"
    compile_model: bool = False
    compile_dynamic: bool = False

    @model_validator(mode="before")
    @classmethod
    def normalize_engine_model(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        normalized = dict(value)
        checkpoint = normalized.get("checkpoint")
        model = normalized.get("model")
        if (checkpoint is None or not str(checkpoint).strip()) and model:
            normalized["checkpoint"] = model
        if (model is None or not str(model).strip()) and checkpoint:
            normalized["model"] = checkpoint
        return normalized

    @model_validator(mode="after")
    def validate_engine_model(self) -> ModelLoadRequest:
        if self.engine == "drama3":
            model = (self.model or self.checkpoint or "").strip()
            if not model:
                raise ValueError("Drama3 model is required")
        elif not (self.checkpoint or self.model or "").strip():
            raise ValueError("checkpoint is required")
        return self


class SynthesisPlanRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    readings: list[dict[str, Any]] = Field(default_factory=list, max_length=4000)


class ProfileSynthesisRequest(BaseModel):
    operation_id: str | None = Field(default=None, pattern=_OPERATION_PATTERN)
    job_id: str | None = Field(default=None, pattern=_JOB_PATTERN)
    speed: float | None = Field(default=None, ge=0.5, le=2.0)
    text: str = Field(min_length=1, max_length=4000)
    synthesis_text: str | None = Field(default=None, max_length=4000)
    readings: list[dict[str, Any]] = Field(default_factory=list, max_length=256)
    line_id: str | None = Field(default=None, max_length=160)
    caption: str | None = Field(default=None, max_length=1000)
    voice_caption: str | None = Field(default=None, max_length=1000)
    style_caption: str | None = Field(default=None, max_length=1000)
    cfg_scale_tag: float | None = Field(default=None, ge=0.0, le=12.0)
    cfg_scale_style: float | None = Field(default=None, ge=0.0, le=12.0)
    num_steps: int | None = Field(default=None, ge=1, le=120)
    seed: int | None = None

    @field_validator("caption", "synthesis_text", mode="before")
    @classmethod
    def empty_caption_to_none(cls, value: Any) -> Any:
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value


class SynthesisPayload(BaseModel):
    operation_id: str | None = Field(default=None, pattern=_OPERATION_PATTERN)
    job_id: str | None = Field(default=None, pattern=_JOB_PATTERN)
    engine: Literal["irodori", "drama3"] = "irodori"
    # ``model`` is the generic wire field.  The profile-facing aliases below
    # preserve a readable saved Voice Library schema without forcing clients to
    # know which engine is active.
    model: str | None = None
    drama_model: str | None = None
    drama_voice: str | None = "none"
    drama_voice_path: str | None = None
    drama_references: list[dict[str, str]] = Field(default_factory=list, max_length=32)
    # OpenAI-compatible service spelling accepted on direct Studio synthesis
    # calls; profile payloads use the explicit ``drama_references`` name.
    reference_wavs: list[dict[str, str]] = Field(default_factory=list, max_length=32)
    drama_tags: str = Field(default="", max_length=4000)
    drama_ref_transcript: str | None = None
    drama_temperature: float | None = Field(default=None, gt=0.0, le=2.0)
    temperature: float | None = Field(default=None, gt=0.0, le=2.0)
    top_k: int | None = Field(default=None, ge=1, le=4097)
    top_p: float | None = Field(default=None, gt=0.0, le=1.0)
    request_id: str | None = Field(default=None, max_length=128)
    line_id: str | None = None
    text: str = Field(min_length=1, max_length=4000)
    # ``text`` remains the user-visible source for metadata/subtitles. When
    # readings are applied, the runtime consumes this transformed value while
    # the original text remains intact for project/export persistence.
    synthesis_text: str | None = Field(default=None, max_length=4000)
    readings: list[dict[str, Any]] = Field(default_factory=list, max_length=256)
    caption: str | None = None
    voice_caption: str | None = Field(default=None, max_length=1000)
    style_caption: str | None = Field(default=None, max_length=1000)
    original_text: str | None = Field(default=None, max_length=4000)
    continuation_wav: str | None = None
    ref_wavs: list[str] = Field(default_factory=list)
    ref_embed: str | None = None
    lora_adapter: str | None = None
    no_ref: bool = False
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    seconds: float | None = Field(default=None, gt=0.0, le=60.0)
    num_steps: int | None = Field(default=None, ge=1, le=120)
    seed: int | None = None
    cfg_guidance_mode: Literal["independent", "joint", "alternating"] = "independent"
    cfg_scale_text: float = Field(default=3.0, ge=0.0, le=12.0)
    cfg_scale_caption: float = Field(default=3.0, ge=0.0, le=12.0)
    cfg_scale_voice: float = Field(default=3.0, ge=0.0, le=12.0)
    cfg_scale_style: float = Field(default=5.0, ge=0.0, le=12.0)
    cfg_scale_tag: float | None = Field(default=None, ge=0.0, le=12.0)
    cfg_scale_speaker: float = Field(default=5.0, ge=0.0, le=12.0)
    cfg_min_t: float = Field(default=0.5, ge=0.0, le=1.0)
    cfg_max_t: float = Field(default=1.0, ge=0.0, le=1.0)
    t_schedule_mode: Literal["linear", "sway"] = "linear"
    sway_coeff: float = Field(default=-1.0, ge=-2.0, le=2.0)
    truncation_factor: float | None = Field(default=None, gt=0.0)
    rescale_k: float | None = Field(default=None, gt=0.0)
    rescale_sigma: float | None = Field(default=None, gt=0.0)
    speaker_kv_scale: float | None = Field(default=None, gt=0.0)
    speaker_kv_min_t: float = Field(default=0.9, ge=0.0, le=1.0)
    speaker_kv_max_layers: int | None = Field(default=None, ge=0)
    context_kv_cache: bool = True
    trim_tail: bool = True

    @field_validator("caption", "ref_embed", "lora_adapter", "synthesis_text", mode="before")
    @classmethod
    def empty_string_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("model", "drama_model", "drama_voice", "request_id", mode="before")
    @classmethod
    def empty_drama_value_to_none(cls, value: Any) -> Any:
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @field_validator("drama_tags", mode="before")
    @classmethod
    def empty_drama_tags_to_none(cls, value: Any) -> str:
        return str(value or "")

    @model_validator(mode="before")
    @classmethod
    def normalize_drama_aliases(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        normalized = dict(value)
        if not normalized.get("drama_references") and normalized.get("reference_wavs"):
            normalized["drama_references"] = normalized["reference_wavs"]
        if normalized.get("drama_voice_path") and not normalized.get("drama_voice"):
            normalized["drama_voice"] = normalized["drama_voice_path"]
        if normalized.get("drama_temperature") is not None and normalized.get("temperature") is None:
            normalized["temperature"] = normalized["drama_temperature"]
        if normalized.get("drama_ref_transcript") and normalized.get("drama_references"):
            refs = [dict(item) for item in normalized["drama_references"]]
            if refs and not refs[0].get("transcript"):
                refs[0]["transcript"] = normalized["drama_ref_transcript"]
            normalized["drama_references"] = refs
        return normalized

    @model_validator(mode="after")
    def validate_drama_payload(self) -> SynthesisPayload:
        if self.engine == "drama3":
            model = (self.drama_model or self.model or "drama3-small").strip()
            if model not in {"drama3-small", "drama3-q4_k", "drama3-q5_k"}:
                raise ValueError(f"Unsupported Drama3 model: {model}")
            voice = self.drama_voice or "none"
            if voice != "none":
                voice_path = Path(voice).expanduser()
                if not voice_path.is_absolute() or not voice_path.name.lower().endswith(".voice.gguf"):
                    raise ValueError("Drama3 voice must be 'none' or an absolute .voice.gguf path")
            for item in [*self.drama_references, *self.reference_wavs]:
                if not item.get("path"):
                    raise ValueError("Drama3 reference audio requires a path")
                if not item.get("transcript", "").strip():
                    raise ValueError("Drama3 reference audio requires a transcript")
        return self


class ProjectSaveRequest(NamedRequest):
    name: str = Field(min_length=1, max_length=120)
    project: dict[str, Any]


class ProjectRenameRequest(NamedRequest):
    name: str = Field(min_length=1, max_length=120)


class AudioReleaseRequest(BaseModel):
    audio_files: list[str] = Field(default_factory=list, max_length=256)
    project_name: str | None = Field(default=None, max_length=120)


class RecordingDatasetCreateRequest(NamedRequest):
    name: str = Field(min_length=1, max_length=120)


class RecordingDatasetRenameRequest(NamedRequest):
    name: str = Field(min_length=1, max_length=120)


class AudioImportSource(BaseModel):
    path: str = Field(min_length=1, max_length=2000)
    start_seconds: float = Field(default=0.0, ge=0.0)
    end_seconds: float | None = Field(default=None, gt=0.0)

    @field_validator("path", mode="before")
    @classmethod
    def strip_audio_import_path(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def validate_audio_import_range(self) -> AudioImportSource:
        if self.end_seconds is not None and self.end_seconds <= self.start_seconds:
            raise ValueError("音声の終了位置は開始位置より後である必要があります")
        return self


class AudioImportJobCreateRequest(BaseModel):
    dataset_id: str = Field(min_length=1, max_length=96)
    sources: list[AudioImportSource] = Field(min_length=1, max_length=64)
    asr_model: str = Field(default="large-v3", min_length=1, max_length=500)
    asr_device: Literal["auto", "cuda", "cpu"] = "auto"
    asr_compute_type: str = Field(default="auto", min_length=1, max_length=40)
    asr_cpu_threads: int = Field(default=8, ge=1, le=64)
    language: str = Field(default="ja", min_length=2, max_length=16)
    beam_size: int = Field(default=5, ge=1, le=10)
    window_seconds: float = Field(default=300.0, ge=30.0, le=1800.0)
    window_overlap_seconds: float = Field(default=15.0, ge=12.0, le=60.0)
    vad_threshold: float = Field(default=0.5, ge=0.0, le=1.0)
    vad_min_speech_ms: int = Field(default=250, ge=0, le=5000)
    vad_min_silence_ms: int = Field(default=350, ge=50, le=5000)
    vad_speech_pad_ms: int = Field(default=180, ge=0, le=1000)
    merge_gap_seconds: float = Field(default=0.65, ge=0.0, le=3.0)
    min_clip_seconds: float = Field(default=1.5, ge=0.5, le=10.0)
    max_clip_seconds: float = Field(default=12.0, ge=2.0, le=30.0)
    min_text_characters: int = Field(default=2, ge=1, le=100)
    min_word_probability: float = Field(default=0.45, ge=0.0, le=1.0)
    min_avg_logprob: float = Field(default=-1.0, ge=-10.0, le=0.0)
    max_no_speech_probability: float = Field(default=0.60, ge=0.0, le=1.0)
    max_compression_ratio: float = Field(default=2.40, ge=1.0, le=10.0)
    min_rms_dbfs: float = Field(default=-45.0, ge=-120.0, le=0.0)
    max_clipping_ratio: float = Field(default=0.001, ge=0.0, le=1.0)
    max_silence_ratio: float = Field(default=0.65, ge=0.0, le=1.0)
    min_estimated_snr_db: float = Field(default=0.0, ge=0.0, le=60.0)
    auto_accept: bool = True
    overwrite_existing: bool = False

    @field_validator("dataset_id", "asr_model", "asr_compute_type", "language", mode="before")
    @classmethod
    def strip_audio_import_value(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def validate_audio_import_settings(self) -> AudioImportJobCreateRequest:
        if self.min_clip_seconds > self.max_clip_seconds:
            raise ValueError("最短クリップ時間は最長クリップ時間以下にしてください")
        if self.window_overlap_seconds < self.max_clip_seconds:
            raise ValueError("窓の重複時間は最長クリップ時間以上にしてください")
        return self


class RecordingReviewRequest(BaseModel):
    text: str | None = Field(default=None, max_length=4000)
    accepted: bool | None = None

    @field_validator("text", mode="before")
    @classmethod
    def strip_review_text(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class TrainingJobCreateRequest(NamedRequest):
    name: str = Field(min_length=1, max_length=80)
    dataset_id: str = Field(min_length=1, max_length=96)
    method: Literal["speaker_inversion", "lora"] = "speaker_inversion"
    checkpoint: str | None = None
    device: str = "cuda"
    precision: Literal["fp32", "bf16"] = "bf16"
    max_steps: int = Field(default=500, ge=1, le=1_000_000)

    @model_validator(mode="before")
    @classmethod
    def apply_method_default_steps(cls, value: Any) -> Any:
        if isinstance(value, dict) and "max_steps" not in value:
            value = dict(value)
            value["max_steps"] = 1500 if value.get("method") == "lora" else 500
        return value

    @field_validator("checkpoint", mode="before")
    @classmethod
    def training_empty_checkpoint_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value


class JobResumeRequest(BaseModel):
    overwrite_existing: bool = False


class TrainedModelRenameRequest(NamedRequest):
    name: str = Field(min_length=1, max_length=80)


class ExportSegment(BaseModel):
    id: str
    text: str
    caption: str = ""
    voice_name: str = ""
    audio_file: str
    seed: int | None = None


class ProductionExportRequest(BaseModel):
    project_name: str = Field(default="irodori-project", min_length=1, max_length=120)
    segments: list[ExportSegment] = Field(min_length=1)
    project: dict[str, Any] = Field(default_factory=dict)
    gap_ms: int = Field(default=250, ge=0, le=5000)
    include_master: bool = True
    include_srt: bool = True
    include_vtt: bool = True
    include_csv: bool = True


class DialogRequest(BaseModel):
    kind: Literal["checkpoint", "speaker", "reference", "voice", "lora", "image"]
    multiple: bool = False


class StudioConfigUpdateRequest(BaseModel):
    backend_mode: Literal["managed", "external"] | None = None
    torch_backend: str | None = None
    model_engine: Literal["irodori", "drama3"] | None = None
    model_source: Literal["huggingface", "local"] | None = None
    model_repo_id: str | None = None
    model_checkpoint_path: str | None = None
    hugging_face_home_path: str | None = None
    drama3_runtime_path: str | None = None
    drama3_service_path: str | None = None
    drama3_service_url: str | None = None
    drama3_autostart: bool | None = None

    @field_validator("torch_backend", mode="before")
    @classmethod
    def validate_torch_backend(cls, value: Any) -> Any:
        if value is None:
            return None
        return validate_torch_backend_profile(str(value))

    @field_validator(
        "model_repo_id",
        "model_checkpoint_path",
        "hugging_face_home_path",
        "drama3_runtime_path",
        "drama3_service_path",
        "drama3_service_url",
        mode="before",
    )
    @classmethod
    def strip_optional_path(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @field_validator("hugging_face_home_path")
    @classmethod
    def validate_hugging_face_home_path(cls, value: str | None) -> str | None:
        if value:
            path = Path(value).expanduser()
            if path.exists() and not path.is_dir():
                raise ValueError("Hugging Face cache root must be a directory")
        return value

    @field_validator("drama3_service_url")
    @classmethod
    def validate_drama3_service_url(cls, value: str | None) -> str | None:
        if value:
            return _validate_loopback_url(value.strip())
        return value


class BackendInstallRequest(BaseModel):
    torch_backend: str | None = None

    @field_validator("torch_backend", mode="before")
    @classmethod
    def validate_torch_backend(cls, value: Any) -> Any:
        if value is None:
            return None
        return validate_torch_backend_profile(str(value))


class BackendUpdateRequest(BaseModel):
    target_revision: str | None = None

    @field_validator("target_revision", mode="before")
    @classmethod
    def strip_revision(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class ExternalBackendPathRequest(BaseModel):
    path: str = Field(min_length=1, max_length=4096)

    @field_validator("path", mode="before")
    @classmethod
    def strip_path(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class VoiceThumbnailSourceRequest(BaseModel):
    source_path: str = Field(min_length=1, max_length=4096)


class VoiceProfileRequest(NamedRequest):
    profile_id: str | None = None
    display_order: int | None = Field(default=None, ge=0)
    name: str = Field(min_length=1, max_length=80)
    style_name: str = Field(default="ノーマル", min_length=1, max_length=80)
    enabled: bool = False
    engine: Literal["irodori", "drama3"] = "irodori"
    source_type: Literal["speaker", "reference", "drama3", "none"] = "none"
    ref_embed: str | None = None
    ref_wavs: list[str] = Field(default_factory=list, max_length=32)
    # Drama3 stores transcript metadata alongside the managed reference paths.
    # The path list remains ``ref_wavs`` for backwards-compatible Voice Library
    # records and copy-on-save ownership.
    reference_transcripts: list[str] = Field(default_factory=list, max_length=32)
    drama_references: list[dict[str, str]] = Field(default_factory=list, max_length=32)
    drama_model: Literal["drama3-small", "drama3-q4_k", "drama3-q5_k"] = "drama3-small"
    drama_voice: str = "none"
    drama_voice_path: str | None = None
    drama_tags: str = Field(default="", max_length=4000)
    drama_ref_transcript: str | None = None
    drama_temperature: float | None = Field(default=None, gt=0.0, le=2.0)
    temperature: float | None = Field(default=None, gt=0.0, le=2.0)
    top_k: int | None = Field(default=None, ge=1, le=4097)
    top_p: float | None = Field(default=None, gt=0.0, le=1.0)
    lora_adapter: str | None = None
    default_caption: str = Field(default="", max_length=1000)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    num_steps: int = Field(default=12, ge=1, le=120)
    seed: int | None = None
    cfg_scale_text: float = Field(default=3.0, ge=0.0, le=12.0)
    cfg_scale_caption: float = Field(default=3.0, ge=0.0, le=12.0)
    cfg_scale_voice: float = Field(default=3.0, ge=0.0, le=12.0)
    cfg_scale_style: float = Field(default=5.0, ge=0.0, le=12.0)
    cfg_scale_tag: float | None = Field(default=None, ge=0.0, le=12.0)
    cfg_scale_speaker: float = Field(default=5.0, ge=0.0, le=12.0)
    policy: str = Field(default="", max_length=4000)

    @field_validator("profile_id", "ref_embed", "lora_adapter", mode="before")
    @classmethod
    def profile_empty_string_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("drama_voice", mode="before")
    @classmethod
    def normalize_drama_voice(cls, value: Any) -> str:
        if value is None:
            return "none"
        value = str(value).strip()
        if not value or value == "none":
            return "none"
        path = Path(value).expanduser()
        if not path.is_absolute() or not path.name.lower().endswith(".voice.gguf"):
            raise ValueError("Drama3 voice must be 'none' or an absolute .voice.gguf path")
        return str(path)

    @model_validator(mode="before")
    @classmethod
    def normalize_drama_profile_aliases(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        normalized = dict(value)
        refs = normalized.get("drama_references") or normalized.get("reference_wavs")
        if isinstance(refs, list) and refs and all(isinstance(item, dict) for item in refs):
            normalized["drama_references"] = refs
            normalized["ref_wavs"] = [str(item.get("path") or "") for item in refs]
            if not normalized.get("reference_transcripts"):
                normalized["reference_transcripts"] = [str(item.get("transcript") or "") for item in refs]
        if normalized.get("source_type") == "drama3":
            if normalized.get("engine") in {None, ""}:
                normalized["engine"] = "drama3"
            elif normalized.get("engine") == "irodori":
                normalized["source_type"] = "none"
        if normalized.get("engine") == "drama3" and refs and normalized.get("source_type") in {None, "none"}:
            normalized["source_type"] = "drama3"
        if normalized.get("drama_voice_path") and not normalized.get("drama_voice"):
            normalized["drama_voice"] = normalized["drama_voice_path"]
        if normalized.get("drama_ref_transcript") and not normalized.get("reference_transcripts"):
            normalized["reference_transcripts"] = [normalized["drama_ref_transcript"]]
        if normalized.get("drama_temperature") is not None and normalized.get("temperature") is None:
            normalized["temperature"] = normalized["drama_temperature"]
        return normalized

    @model_validator(mode="after")
    def validate_reference_transcripts(self) -> VoiceProfileRequest:
        if self.source_type == "drama3" and self.engine != "drama3":
            object.__setattr__(self, "source_type", "none")
        if self.engine == "drama3" and self.ref_wavs and self.source_type == "none":
            object.__setattr__(self, "source_type", "drama3")
        if self.drama_ref_transcript and not self.reference_transcripts:
            object.__setattr__(self, "reference_transcripts", [self.drama_ref_transcript])
        if self.drama_temperature is not None and self.temperature is None:
            object.__setattr__(self, "temperature", self.drama_temperature)
        if self.drama_references and not self.ref_wavs:
            object.__setattr__(self, "ref_wavs", [item.get("path", "") for item in self.drama_references])
        if self.drama_references and not self.reference_transcripts:
            object.__setattr__(
                self,
                "reference_transcripts",
                [item.get("transcript", "") for item in self.drama_references],
            )
        if self.engine == "drama3" and self.reference_transcripts:
            if len(self.reference_transcripts) > len(self.ref_wavs):
                raise ValueError("Drama3 reference transcript count cannot exceed reference audio count")
            if any(not transcript.strip() for transcript in self.reference_transcripts):
                raise ValueError("Drama3 reference transcripts cannot be empty")
        if self.engine == "drama3" and self.ref_wavs:
            if len(self.reference_transcripts) != len(self.ref_wavs):
                raise ValueError("Drama3 reference audio requires one transcript per WAV")
        return self


class ReaderLineRequest(BaseModel):
    """One browser-reader chunk submitted to the local Reader API.

    ``profile_id`` is the stable Voice Library ID.  ``speaker`` is accepted as
    a compatibility alias for early Reader clients, but the server always
    resolves it to a profile ID before creating an engine job.
    """

    id: str | None = Field(default=None, max_length=128)
    text: str = Field(min_length=1, max_length=4000)
    synthesis_text: str | None = Field(default=None, max_length=4000)
    readings: list[dict[str, Any]] = Field(default_factory=list, max_length=256)
    profile_id: str | None = Field(default=None, max_length=128)
    speaker: str | None = Field(default=None, max_length=128)
    caption: str | None = Field(default=None, max_length=1000)
    speed: float | None = Field(default=None, ge=0.5, le=2.0)
    num_steps: int | None = Field(default=None, ge=1, le=120)
    seed: int | None = None

    @field_validator("id", "profile_id", "speaker", mode="before")
    @classmethod
    def strip_reader_identifier(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @field_validator("text", mode="before")
    @classmethod
    def strip_reader_text(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            raise ValueError("Reader text is required")
        return value

    @field_validator("synthesis_text", mode="before")
    @classmethod
    def empty_reader_synthesis_text_to_none(cls, value: Any) -> Any:
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @field_validator("caption", "synthesis_text", mode="before")
    @classmethod
    def empty_reader_caption_to_none(cls, value: Any) -> Any:
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @model_validator(mode="after")
    def validate_reader_profile_alias(self) -> ReaderLineRequest:
        if self.profile_id and self.speaker and self.profile_id != self.speaker:
            raise ValueError("profile_id and speaker must refer to the same profile")
        return self

    @property
    def resolved_profile_id(self) -> str | None:
        return self.profile_id or self.speaker


class ReaderJobCreateRequest(BaseModel):
    """Create one persistent Reader session containing one job per line."""

    lines: list[ReaderLineRequest] = Field(default_factory=list, max_length=256)
    # A single-line shorthand keeps the API easy to use from a browser
    # extension while ``lines`` is preferred for prefetch batches.
    text: str | None = Field(default=None, max_length=4000)
    synthesis_text: str | None = Field(default=None, max_length=4000)
    readings: list[dict[str, Any]] = Field(default_factory=list, max_length=256)
    profile_id: str | None = Field(default=None, max_length=128)
    speaker: str | None = Field(default=None, max_length=128)
    caption: str | None = Field(default=None, max_length=1000)
    speed: float | None = Field(default=None, ge=0.5, le=2.0)
    num_steps: int | None = Field(default=None, ge=1, le=120)
    seed: int | None = None
    format: Literal["wav"] = "wav"

    @field_validator("profile_id", "speaker", mode="before")
    @classmethod
    def strip_reader_job_identifier(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @field_validator("text", mode="before")
    @classmethod
    def preserve_reader_job_text(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            raise ValueError("Reader text is required")
        return value

    @field_validator("synthesis_text", mode="before")
    @classmethod
    def empty_reader_job_synthesis_text_to_none(cls, value: Any) -> Any:
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @field_validator("caption", mode="before")
    @classmethod
    def empty_reader_job_caption_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def validate_reader_job_request(self) -> ReaderJobCreateRequest:
        if not self.lines and (not self.text or not self.text.strip()):
            raise ValueError("lines or text is required")
        if self.profile_id and self.speaker and self.profile_id != self.speaker:
            raise ValueError("profile_id and speaker must refer to the same profile")
        return self

    def normalized_lines(self) -> list[ReaderLineRequest]:
        if self.lines:
            return self.lines
        return [
            ReaderLineRequest(
                text=self.text or "",
                synthesis_text=self.synthesis_text,
                readings=self.readings,
                profile_id=self.profile_id,
                speaker=self.speaker,
                caption=self.caption,
                speed=self.speed,
                num_steps=self.num_steps,
                seed=self.seed,
            )
        ]


class ReaderConcatRequest(BaseModel):
    line_ids: list[str] | None = Field(default=None, max_length=256)
    gap_ms: int = Field(default=0, ge=0, le=5000)
    # Historical Reader clients used camelCase; retain it as an input alias
    # without changing the server-owned snake_case contract.
    silenceMs: int | None = Field(default=None, ge=0, le=5000)
    format: Literal["wav"] = "wav"

    @field_validator("line_ids", mode="before")
    @classmethod
    def strip_reader_line_ids(cls, value: Any) -> Any:
        if value is None:
            return value
        if not isinstance(value, list):
            return value
        return [item.strip() if isinstance(item, str) else item for item in value]


class ReaderTokenRotateRequest(BaseModel):
    """Optional explicit current token for clients that cannot set headers."""

    current_token: str | None = Field(default=None, min_length=1, max_length=512)


class AnnotationDetectRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    extra_homographs: list[dict[str, Any]] = Field(default_factory=list, max_length=256)
    reading_dict: list[dict[str, Any]] = Field(default_factory=list, max_length=512)

    @field_validator("text", mode="before")
    @classmethod
    def strip_annotation_text(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            raise ValueError("Annotation text is required")
        return value
