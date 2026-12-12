from __future__ import annotations

import importlib.util
import io
import json
import queue
import threading
import time
import uuid
import wave
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

try:
    import torch
    from irodori_tts.inference_runtime import (
        RuntimeKey,
        SamplingRequest,
        clear_cached_runtime,
        download_hf_checkpoint,
        get_cached_runtime,
        resolve_runtime_device,
        resolve_runtime_dtype,
        save_wav,
    )
except ModuleNotFoundError as _irodori_import_error:  # Drama3-only startup
    _IRODORI_IMPORT_ERROR = _irodori_import_error
    torch = None  # type: ignore[assignment]
    RuntimeKey = Any  # type: ignore[misc,assignment]

    def _irodori_unavailable(*_args: Any, **_kwargs: Any) -> Any:
        raise ModuleNotFoundError(
            "Irodori-TTS is not installed; load a Drama3 model or configure an Irodori backend"
        ) from _IRODORI_IMPORT_ERROR

    SamplingRequest = _irodori_unavailable  # type: ignore[assignment]
    clear_cached_runtime = _irodori_unavailable
    download_hf_checkpoint = _irodori_unavailable
    get_cached_runtime = _irodori_unavailable
    resolve_runtime_device = _irodori_unavailable
    resolve_runtime_dtype = _irodori_unavailable
    save_wav = _irodori_unavailable

from studio_backend.adapter_compatibility import validate_lora_base
from studio_backend.drama3_service import (
    DRAMA3_MODEL_IDS,
    Drama3ServiceError,
    Drama3ServiceManager,
)
from studio_backend.model_catalog import (
    CATALOG_MODELS,
    QUANTIZATION_TYPES_BY_SUBFOLDER,
    inspect_checkpoint,
    quantization_compatibility,
    supports_official_performance_emoji,
    shared_v5_checkpoint,
)
from studio_backend.models import ModelLoadRequest, SynthesisPayload
from studio_backend.irodori_v5_runtime import V5Runtime, V5RuntimeKey, is_v5_checkpoint
from studio_backend.path_utils import safe_stem
from studio_backend.text_segmentation import split_synthesis_text
from studio_backend.time_utils import utc_now


class ModelOwnershipConflict(RuntimeError):
    pass


class ManagedModelLoadError(RuntimeError):
    def __init__(self, diagnostic: dict[str, str]) -> None:
        super().__init__(diagnostic["message"])
        self.diagnostic = diagnostic


def _managed_load_diagnostic(error: Exception) -> dict[str, str]:
    """Classify chained import failures without exposing exception text or paths."""
    diagnostic = {"code": "model_load_failed", "message": "Model load failed"}
    allowed_modules = {"transformers", "torch", "tokenizers", "safetensors"}
    current: BaseException | None = error
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, ImportError):
            diagnostic = {"code": "dependency_import_unavailable", "message": "dependency import unavailable"}
            name = current.name
            if isinstance(name, str) and name in allowed_modules:
                diagnostic["module"] = name
            return diagnostic
        current = current.__cause__ or (None if current.__suppress_context__ else current.__context__)
    return diagnostic


class _SynthesisCancelled(Exception):
    pass


@dataclass
class SynthesisJob:
    id: str
    payload: dict[str, Any]
    status: str = "queued"
    created_at: str = field(default_factory=utc_now)
    started_at: str | None = None
    finished_at: str | None = None
    progress: float = 0.0
    message: str = "生成待ち"
    error: str | None = None
    audio_file: str | None = None
    sample_rate: int | None = None
    duration: float | None = None
    generation_seconds: float | None = None
    used_seed: int | None = None
    stage_timings: list[tuple[str, float]] = field(default_factory=list)
    runtime_messages: list[str] = field(default_factory=list)
    segment_count: int = 1
    segments: list[dict[str, Any]] = field(default_factory=list)
    cancel_requested: bool = False

    def public_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("payload", None)
        if self.payload.get("operation_id"):
            if data.get("error"):
                data["error"] = "Synthesis failed"
            data["runtime_messages"] = []
        return data


class StudioEngine:
    """One FIFO synthesis queue shared by Irodori and the resident Drama3 service."""

    def __init__(
        self,
        *,
        audio_dir: Path,
        drama3_manager: Drama3ServiceManager | None = None,
    ) -> None:
        self.audio_dir = audio_dir
        self.audio_dir.mkdir(parents=True, exist_ok=True)
        self.jobs: dict[str, SynthesisJob] = {}
        self._jobs_lock = threading.RLock()
        self._runtime_lock = threading.RLock()
        self._model_operation_lock = threading.RLock()
        self._owner_id: str | None = None
        self._owner_loaded = False
        self._owner_request: dict[str, Any] | None = None
        self._owner_previous_request: ModelLoadRequest | None = None
        self._released_operations: set[str] = set()
        self._runtime = None
        self._runtime_key: RuntimeKey | None = None
        self._model_info: dict[str, Any] | None = None
        self._engine_name = "irodori"
        self._irodori_request: ModelLoadRequest | None = None
        self._drama3_manager = drama3_manager or Drama3ServiceManager()
        self._drama_cancel_events: dict[str, threading.Event] = {}
        self.cpu_health_only = False
        self._model_loading = False
        self._model_error: str | None = None
        self._queue: queue.Queue[str] = queue.Queue()
        self._job_condition = threading.Condition(self._jobs_lock)
        self._worker = threading.Thread(target=self._worker_loop, daemon=True)
        self._worker.start()

    def load_model(self, request: ModelLoadRequest) -> dict[str, Any]:
        with self._model_operation_lock:
            operation_id = request.operation_id
            owner = getattr(self, "_owner_id", None)
            clean_request = request.model_copy(update={"operation_id": None})
            identity = clean_request.model_dump()
            if owner:
                if owner == operation_id and self._owner_request == identity:
                    return {"loaded": True, "owned": self._owner_loaded}
                raise ModelOwnershipConflict("Model is reserved by another operation")
            if operation_id:
                allowed = {model.hf_source for model in CATALOG_MODELS if model.id in {"irodori-v4.1-anime", "irodori-v5-small", "irodori-v5-small-mf"}}
                if (operation_id in self._released_operations or request.engine != "irodori"
                        or request.checkpoint not in allowed or request.model != request.checkpoint):
                    raise ModelOwnershipConflict("Operation cannot acquire this model")
                with self._jobs_lock:
                    if any(job.status in {"queued", "running"} for job in self.jobs.values()):
                        raise ModelOwnershipConflict("Synthesis queue is busy")
                loaded = self._runtime is not None or bool(self._model_info)
                previous = getattr(self, "_irodori_request", None)
                if loaded and (previous is None or previous.model_copy(update={"operation_id": None}).model_dump() != identity or getattr(self, "_engine_name", "irodori") != "irodori"):
                    raise ModelOwnershipConflict("A different model is already loaded")
                if not loaded:
                    try:
                        self._load_model(clean_request)
                    except Exception as exc:
                        diagnostic = _managed_load_diagnostic(exc)
                        self._model_error = diagnostic["message"]
                        raise ManagedModelLoadError(diagnostic) from exc
                self._owner_previous_request = previous
                self._owner_id, self._owner_loaded, self._owner_request = operation_id, not loaded, identity
                return {"loaded": True, "owned": not loaded}
            if request.engine == "drama3":
                return self._load_drama3_model(request)
            return self._load_model(request)

    def _drama3(self) -> Drama3ServiceManager:
        manager = getattr(self, "_drama3_manager", None)
        if manager is None:
            manager = Drama3ServiceManager()
            self._drama3_manager = manager
        return manager

    def _release_drama3_runtime(self, *, strict: bool = False) -> None:
        """Unload only the Drama3 model while leaving its shared service alive."""

        manager = self._drama3()
        try:
            manager.client.unload()
        except Exception:
            # A stopped service has already released its model.  The next
            # selection will health-check/start it again through the manager.
            if strict:
                raise

    def _load_drama3_model(self, request: ModelLoadRequest) -> dict[str, Any]:
        self._model_loading = True
        self._model_error = None
        model = str(request.model or request.checkpoint or "").strip()
        if model not in DRAMA3_MODEL_IDS:
            self._model_loading = False
            self._model_error = f"Unsupported Drama3 model: {model}"
            raise ValueError(self._model_error)
        try:
            manager = self._drama3()
            service_status = manager.ensure_running()
            listed = next(
                (item for item in service_status.get("models", []) if item.get("id") == model),
                None,
            )
            if listed is not None and not listed.get("supported", listed.get("available", False)):
                raise Drama3ServiceError(str(listed.get("error") or "Drama3 model unavailable"))
            old_engine = getattr(self, "_engine_name", "irodori")
            old_info = dict(self._model_info or {})
            old_model = old_info.get("model")
            if old_engine == "irodori" and self._runtime is not None:
                # Cross-engine replacement is intentionally release-before-load;
                # the external service may allocate GPU memory while loading.
                with self._runtime_lock:
                    self._clear_irodori_runtime()
                    self._runtime = None
                    self._runtime_key = None
                    self._model_info = None
            elif old_engine == "drama3" and old_model != model and old_info:
                self._release_drama3_runtime(strict=True)
                self._model_info = None
            # Ensure the shared service is healthy before allocating its
            # resident model.  Irodori has already been released above when
            # switching engines, so the two runtimes never overlap.
            manager.client.load(model)

            with self._runtime_lock:
                self._engine_name = "drama3"
                self._model_info = {
                    "loaded": True,
                    "engine": "drama3",
                    "model": model,
                    "name": model,
                    "sample_rate": 44100,
                    "model_device": (listed or {}).get("device"),
                    "model_precision": None,
                    "supports_reference_audio": True,
                    "supports_multiple_reference_audio": True,
                    "supports_lora": False,
                    "reloaded": bool(old_engine == "drama3" and old_model == model),
                    "service_url": manager.config.service_url,
                }
            self._model_loading = False
            return self.status()
        except Exception as exc:
            self._model_error = str(exc)
            self._model_loading = False
            raise

    def _prepare_drama_job_model(self, model: str) -> None:
        """Select Drama3 for a queued job without an uncancellable eager load.

        The service's speech request owns a cancellation event while it starts a
        cold worker.  Explicit model-load UI actions still use
        :meth:`_load_drama3_model`; implicit Reader/Voice Profile jobs only
        release the previous engine and let ``/v1/audio/speech`` perform the
        cancellable worker startup under the job request ID.
        """

        manager = self._drama3()
        service_status = manager.ensure_running()
        selected = next((item for item in service_status.get("models", []) if item.get("id") == model), None)
        if selected is not None and not selected.get("supported", selected.get("available", False)):
            raise Drama3ServiceError(str(selected.get("error") or "Drama3 model unavailable"))
        old_engine = getattr(self, "_engine_name", "irodori")
        old_info = dict(self._model_info or {})
        old_model = old_info.get("model")
        if old_engine == "irodori" and self._runtime is not None:
            with self._runtime_lock:
                self._clear_irodori_runtime()
                self._runtime = None
                self._runtime_key = None
                self._model_info = None
        elif old_engine == "drama3" and old_model != model and old_info:
            self._release_drama3_runtime(strict=True)
            self._model_info = None
        with self._runtime_lock:
            self._engine_name = "drama3"
            self._model_info = {
                "loaded": False,
                "engine": "drama3",
                "model": model,
                "name": model,
                "sample_rate": 44100,
                "supports_reference_audio": True,
                "supports_multiple_reference_audio": True,
                "supports_lora": False,
                "service_url": manager.config.service_url,
            }
            self._model_loading = True

    @staticmethod
    def _validate_quantization(quantization: dict[str, Any] | None, request: ModelLoadRequest) -> None:
        if not quantization:
            return
        if request.model_precision != "bf16":
            raise ValueError("量子化モデルのModel precisionはbf16を選択してください")
        device = request.model_device
        capability = (
            torch.cuda.get_device_capability(torch.device(device))
            if device.startswith("cuda") and torch.cuda.is_available() else None
        )
        supported, message = quantization_compatibility(
            quantization,
            torchao_available=importlib.util.find_spec("torchao") is not None,
            cuda_capability=capability,
        )
        if not supported:
            raise ValueError(message)

    def _clear_irodori_runtime(self):
        if isinstance(self._runtime, V5Runtime):
            self._runtime.unload()
        else:
            clear_cached_runtime()

    def _load_model(self, request: ModelLoadRequest) -> dict[str, Any]:
        self._model_loading = True
        self._model_error = None
        try:
            checkpoint_raw = str(request.checkpoint or request.model or "").strip()
            if not checkpoint_raw:
                raise ValueError("checkpoint is required")
            # Run the same cheap selection checks as upstream from_key before
            # downloads or releasing a working resident runtime.
            model_device = resolve_runtime_device(request.model_device)
            codec_device = resolve_runtime_device(request.codec_device)
            resolve_runtime_dtype(precision=request.model_precision, device=model_device)
            resolve_runtime_dtype(precision=request.codec_precision, device=codec_device)
            catalog_model = next((model for model in CATALOG_MODELS if model.hf_source == checkpoint_raw), None)
            if catalog_model and catalog_model.subfolder:
                self._validate_quantization(
                    {"quantization_type": QUANTIZATION_TYPES_BY_SUBFOLDER[catalog_model.subfolder]},
                    request,
                )
            local_path = Path(checkpoint_raw).expanduser()
            if local_path.suffix.lower() in {".pt", ".safetensors"}:
                if not local_path.is_file():
                    raise FileNotFoundError(f"Checkpoint not found: {local_path}")
                # Preserve a snapshot symlink's suffix and bundled tokenizer
                # location; its resolved HF blob is not a standalone checkpoint.
                checkpoint = str(local_path.absolute())
            else:
                shared = shared_v5_checkpoint(checkpoint_raw)
                checkpoint = str(shared if shared is not None else download_hf_checkpoint(checkpoint_raw))

            checkpoint_info = inspect_checkpoint(Path(checkpoint))
            if checkpoint_info["metadata_error"]:
                raise ValueError(checkpoint_info["metadata_error"])
            self._validate_quantization(checkpoint_info["quantization"], request)

            v5 = is_v5_checkpoint(checkpoint_raw) or is_v5_checkpoint(checkpoint)
            if v5 and (request.compile_model or request.compile_dynamic):
                raise ValueError("Irodori v5 does not support compile_model in Studio")
            key = (V5RuntimeKey if v5 else RuntimeKey)(
                checkpoint=checkpoint,
                model_device=request.model_device,
                model_precision=request.model_precision,
                codec_device=request.codec_device,
                codec_precision=request.codec_precision,
                compile_model=request.compile_model,
                compile_dynamic=request.compile_dynamic,
            )
            started = time.perf_counter()
            with self._runtime_lock:
                if getattr(self, "_engine_name", "irodori") == "drama3":
                    self._release_drama3_runtime(strict=True)
                    self._model_info = None
                    self._engine_name = "irodori"
                # The upstream cache constructs the replacement before unloading
                # its old runtime. Release it first to avoid two models in VRAM.
                if self._runtime is not None and self._runtime_key != key:
                    self._clear_irodori_runtime()
                    self._runtime = None
                    self._runtime_key = None
                    self._model_info = None
                if v5:
                    if self._runtime is not None and self._runtime_key == key:
                        runtime, reloaded = self._runtime, False
                    else:
                        runtime, reloaded = V5Runtime(key), True
                else:
                    runtime, reloaded = get_cached_runtime(key)
                self._runtime = runtime
                self._runtime_key = key
                self._model_info = {
                    "loaded": True,
                    "checkpoint": checkpoint,
                    "source": checkpoint_raw,
                    "name": catalog_model.name if catalog_model else (Path(checkpoint).parent.name or Path(checkpoint).stem),
                    "model_device": key.model_device,
                    "model_precision": key.model_precision,
                    "codec_device": key.codec_device,
                    "codec_precision": key.codec_precision,
                    "irodori_version": 5 if v5 else 4,
                    "is_meanflow": bool(runtime.info.get("is_meanflow")) if v5 else bool(getattr(getattr(runtime, "model_cfg", None), "flow_parameterization", None) == "meanflow"),
                    "director_annotation_format": "v5_tag" if v5 else (
                        "v4_emoji" if supports_official_performance_emoji(checkpoint_raw)
                        or supports_official_performance_emoji(checkpoint) else None
                    ),
                    "use_caption_condition": True if v5 else bool(runtime.model_cfg.use_caption_condition),
                    "use_speaker_condition": True if v5 else bool(runtime.model_cfg.use_speaker_condition_resolved),
                    "use_duration_predictor": True if v5 else bool(runtime.model_cfg.use_duration_predictor),
                    "max_text_len": runtime.info.get("max_text_len") if v5 else runtime.default_text_max_len,
                    "max_caption_len": None if v5 else runtime.default_caption_max_len,
                    "max_ref_seconds": runtime.info.get("max_ref_seconds") if v5 else runtime.default_max_ref_seconds,
                    "supports_reference_audio": float((runtime.info.get("max_ref_seconds") if v5 else runtime.default_max_ref_seconds) or 0) > 0,
                    "supports_multiple_reference_audio": float((runtime.info.get("max_ref_seconds") if v5 else runtime.default_max_ref_seconds) or 0) > 0,
                    "supports_lora": v5 or bool(
                        callable(getattr(runtime, "_prepare_lora_for_request", None))
                        and not key.compile_model
                    ),
                    "parameter_count": runtime.info["parameter_count"] if v5 else sum(
                        parameter.numel() for parameter in runtime.model.parameters()
                    ),
                    "checkpoint_size_bytes": checkpoint_info["size_bytes"],
                    "quantization": checkpoint_info["quantization"],
                    "reloaded": bool(reloaded),
                    "load_seconds": time.perf_counter() - started,
                }
                self._irodori_request = request
            self._model_loading = False
            return self.status()
        except Exception as exc:
            self._model_error = str(exc)
            self._model_loading = False
            raise

    def unload_model(self, operation_id: str | None = None) -> dict[str, Any]:
        with self._model_operation_lock, self._runtime_lock:
            owner = getattr(self, "_owner_id", None)
            if operation_id and operation_id in self._released_operations:
                return {"released": True}
            if owner != operation_id or (operation_id and not owner):
                raise ModelOwnershipConflict("Model ownership does not match")
            if operation_id:
                with self._jobs_lock:
                    if any(job.status in {"queued", "running"} for job in self.jobs.values()):
                        raise ModelOwnershipConflict("Synthesis queue is busy")
                if not self._owner_loaded:
                    self._owner_id = None
                    self._owner_request = None
                    self._owner_previous_request = None
                    self._released_operations.add(operation_id)
                    return {"released": True}
            if getattr(self, "_engine_name", "irodori") == "drama3":
                self._release_drama3_runtime(strict=True)
            else:
                self._clear_irodori_runtime()
            self._runtime = None
            self._runtime_key = None
            self._model_info = None
            self._engine_name = "irodori"
            if operation_id:
                self._irodori_request = self._owner_previous_request
                self._owner_previous_request = None
                self._owner_id = None
                self._owner_request = None
                self._released_operations.add(operation_id)
                return {"released": True}
        return self.status()

    def status(self) -> dict[str, Any]:
        info = dict(self._model_info or {"loaded": False})
        info.setdefault("engine", getattr(self, "_engine_name", "irodori"))
        runtime = getattr(self, "_runtime", None)
        if isinstance(runtime, V5Runtime):
            for field in ("inference_backend", "tensorrt_calls", "tensorrt_fallback_calls", "tensorrt_error"):
                if field in runtime.info:
                    info[field] = runtime.info[field]
        info["loading"] = self._model_loading
        info["load_error"] = self._model_error
        info["queue_depth"] = self._queue.qsize()
        with self._jobs_lock:
            info["running_jobs"] = sum(job.status == "running" for job in self.jobs.values())
        if info.get("engine") == "drama3":
            try:
                info["drama3"] = self._drama3().status()
                health = info["drama3"].get("health") or {}
                info["loaded"] = bool(health.get("ready") and health.get("model") == info.get("model"))
            except Exception as exc:
                info["drama3"] = {"healthy": False, "error": str(exc)}
            info["cuda"] = None
        elif self.cpu_health_only:
            info["cuda"] = None
        elif torch is not None and torch.cuda.is_available():
            properties = torch.cuda.get_device_properties(0)
            info["cuda"] = {
                "name": torch.cuda.get_device_name(0),
                "total_gb": round(properties.total_memory / 1024**3, 2),
                "allocated_gb": round(torch.cuda.memory_allocated(0) / 1024**3, 2),
                "reserved_gb": round(torch.cuda.memory_reserved(0) / 1024**3, 2),
            }
        else:
            info["cuda"] = None
        return info

    def create_job(self, payload: SynthesisPayload) -> dict[str, Any]:
        with self._model_operation_lock, self._jobs_lock:
            owner = getattr(self, "_owner_id", None)
            if owner != payload.operation_id or (payload.operation_id and not owner):
                raise ModelOwnershipConflict("Model ownership does not match")
            if owner and payload.engine != "irodori":
                raise ModelOwnershipConflict("Operation requires the reserved model")
            if payload.job_id and not payload.operation_id:
                raise ModelOwnershipConflict("Caller job ID requires an operation")
            job_id = payload.job_id or uuid.uuid4().hex
            existing = self.jobs.get(job_id)
            if existing:
                if existing.payload != payload.model_dump():
                    raise ModelOwnershipConflict("Job ID already used for another request")
                return existing.public_dict()
            job = SynthesisJob(id=job_id, payload=payload.model_dump())
            self.jobs[job_id] = job
            self._queue.put(job_id)
            return job.public_dict()

    def get_job(self, job_id: str) -> dict[str, Any]:
        with self._jobs_lock:
            job = self.jobs.get(job_id)
            if job is None:
                raise KeyError(job_id)
            return job.public_dict()

    def wait_for_job(self, job_id: str, timeout: float = 300.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        with self._job_condition:
            while True:
                job = self.jobs.get(job_id)
                if job is None:
                    raise KeyError(job_id)
                if job.status in {"completed", "failed", "cancelled"}:
                    return job.public_dict()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"Synthesis timed out: {job_id}")
                self._job_condition.wait(min(remaining, 1.0))

    def list_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._jobs_lock:
            ordered = sorted(self.jobs.values(), key=lambda item: item.created_at, reverse=True)
            return [job.public_dict() for job in ordered[:limit]]

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        drama_request_id: str | None = None
        with self._jobs_lock:
            job = self.jobs.get(job_id)
            if job is None:
                raise KeyError(job_id)
            if job.status in {"completed", "failed", "cancelled"}:
                return job.public_dict()
            job.cancel_requested = True
            event = getattr(self, "_drama_cancel_events", {}).get(job_id)
            if event is not None:
                event.set()
            if job.status == "queued":
                job.status = "cancelled"
                job.message = "キャンセル済み"
                job.finished_at = utc_now()
            elif job.status == "running":
                job.message = "停止要求済み（現在の推論完了後に破棄）"
                if str(job.payload.get("engine") or "irodori") == "drama3":
                    drama_request_id = str(job.payload.get("request_id") or job.id)
            self._job_condition.notify_all()
            result = job.public_dict()
        if drama_request_id:
            try:
                self._drama3().client.cancel(drama_request_id)
            except Exception:
                # The worker still observes cancel_requested and discards any
                # late response; a stopped service need not expose a cancel API.
                pass
        return result

    def cancel_all(self) -> list[dict[str, Any]]:
        with self._jobs_lock:
            ids = [job.id for job in self.jobs.values() if job.status in {"queued", "running"}]
        return [self.cancel_job(job_id) for job_id in ids]

    def _worker_loop(self) -> None:
        while True:
            job_id = self._queue.get()
            try:
                self._run_job(job_id)
            finally:
                self._queue.task_done()

    def _run_job(self, job_id: str) -> None:
        with self._jobs_lock:
            job = self.jobs.get(job_id)
            if job is None or job.status == "cancelled":
                return
            job.status = "running"
            job.started_at = utc_now()
            job.progress = 0.1
            job.message = "音声を生成しています"
            payload = SynthesisPayload.model_validate(job.payload)
            self._job_condition.notify_all()

        started = time.perf_counter()
        try:
            if payload.engine == "drama3":
                self._run_drama_job(job, payload, started)
                return
            with self._model_operation_lock:
                if getattr(self, "_engine_name", "irodori") != "irodori":
                    prior_request = getattr(self, "_irodori_request", None)
                    if prior_request is None:
                        raise RuntimeError("Irodori model is not configured")
                    self._load_model(prior_request)
            synthesis_text = payload.synthesis_text or payload.text
            v5_selected = isinstance(self._runtime, V5Runtime)
            segments = (
                split_synthesis_text(synthesis_text)
                if payload.seconds is None and not v5_selected
                else [synthesis_text.strip()]
            )
            if not segments:
                raise ValueError("読み上げ文章を入力してください")
            with self._jobs_lock:
                job.segment_count = len(segments)
                if len(segments) > 1:
                    job.message = f"音声を生成しています (1/{len(segments)})"
                self._job_condition.notify_all()

            with self._runtime_lock:
                runtime = self._runtime
                if runtime is None:
                    raise RuntimeError("モデルがロードされていません")
                ref_wavs = [
                    self._validated_file(path, "reference audio") for path in payload.ref_wavs
                ]
                ref_embed = (
                    self._validated_file(payload.ref_embed, "speaker embedding")
                    if payload.ref_embed
                    else None
                )
                lora_adapter = (
                    self._validated_directory(payload.lora_adapter, "LoRA adapter")
                    if payload.lora_adapter
                    else None
                )
                v5 = isinstance(runtime, V5Runtime)
                meanflow = bool(runtime.info.get('is_meanflow')) if v5 else getattr(getattr(runtime, 'model_cfg', None), 'flow_parameterization', None) == 'meanflow'
                num_steps = payload.num_steps if payload.num_steps is not None else (4 if meanflow else 20 if v5 else 40)
                if not v5 and payload.seconds and payload.seconds > 30:
                    raise ValueError("Irodori v4 generation is limited to 30 seconds")
                if lora_adapter and not v5:
                    if self._runtime_key and self._runtime_key.compile_model:
                        raise ValueError("LoRAの使用時はcompile_modelを無効にしてください")
                    validate_lora_base(lora_adapter, runtime.model_cfg)
                if ref_wavs and ref_embed:
                    raise ValueError("Reference audio and speaker embedding cannot be combined")
                no_ref = bool(payload.no_ref or (not ref_wavs and ref_embed is None))
                audio_parts: list[torch.Tensor] = []
                segment_records: list[dict[str, Any]] = []
                stage_totals: dict[str, float] = {}
                runtime_messages = (
                    [f"info: split synthesis into {len(segments)} sentence-aware segments."]
                    if len(segments) > 1
                    else []
                )
                sample_rate: int | None = None
                base_seed = int(payload.seed) if payload.seed is not None else None

                for index, segment_text in enumerate(segments):
                    with self._jobs_lock:
                        if job.cancel_requested:
                            raise _SynthesisCancelled
                    segment_seed = (
                        None
                        if base_seed is None
                        else (base_seed + index) % (2**63 - 1)
                    )
                    if v5:
                        if meanflow and payload.voice_caption and payload.voice_caption.strip():
                            raise ValueError("MeanFlow does not support Voice Caption; use reference audio or RF v5")
                        if payload.voice_caption and (ref_wavs or ref_embed):
                            raise ValueError("v5 voice caption and reference audio are mutually exclusive")
                        request = {
                            "text": segment_text, "voice_caption": payload.voice_caption,
                            "style_caption": payload.style_caption if payload.style_caption is not None else payload.caption,
                            "ref_wavs": ref_wavs or None, "ref_embed": ref_embed,
                            "original_text": payload.original_text,
                            "continuation_wav": self._validated_file(payload.continuation_wav, "continuation audio") if payload.continuation_wav else None,
                            "seconds": payload.seconds, "duration_scale": 1.0 / payload.speed,
                            "num_steps": num_steps, "seed": segment_seed,
                            "cfg_guidance_mode": payload.cfg_guidance_mode,
                            "cfg_scale_text": payload.cfg_scale_text, "cfg_scale_speaker": payload.cfg_scale_speaker,
                            "cfg_scale_voice": payload.cfg_scale_voice, "cfg_scale_style": payload.cfg_scale_style,
                            "cfg_min_t": payload.cfg_min_t, "cfg_max_t": payload.cfg_max_t,
                            "t_schedule_mode": payload.t_schedule_mode, "sway_coeff": payload.sway_coeff,
                            "context_kv_cache": payload.context_kv_cache, "trim_tail": payload.trim_tail,
                            "lora_adapter": lora_adapter,
                        }
                        if payload.cfg_scale_tag is not None:
                            request["cfg_scale_tag"] = payload.cfg_scale_tag
                        result = runtime.synthesize(request)
                    else:
                        result = runtime.synthesize(
                            SamplingRequest(
                                text=segment_text,
                                caption=payload.caption,
                                ref_wavs=ref_wavs or None,
                                ref_embed=ref_embed,
                                no_ref=no_ref,
                                num_candidates=1,
                                decode_mode="sequential",
                                seconds=payload.seconds,
                                duration_scale=1.0 / payload.speed,
                                num_steps=num_steps,
                                seed=segment_seed,
                                cfg_guidance_mode=payload.cfg_guidance_mode,
                                cfg_scale_text=payload.cfg_scale_text,
                                cfg_scale_caption=payload.cfg_scale_caption,
                                cfg_scale_speaker=payload.cfg_scale_speaker,
                                cfg_min_t=payload.cfg_min_t,
                                cfg_max_t=payload.cfg_max_t,
                                t_schedule_mode=payload.t_schedule_mode,
                                sway_coeff=payload.sway_coeff,
                                truncation_factor=payload.truncation_factor,
                                rescale_k=payload.rescale_k,
                                rescale_sigma=payload.rescale_sigma,
                                speaker_kv_scale=payload.speaker_kv_scale,
                                speaker_kv_min_t=payload.speaker_kv_min_t,
                                speaker_kv_max_layers=payload.speaker_kv_max_layers,
                                context_kv_cache=payload.context_kv_cache,
                                trim_tail=payload.trim_tail,
                                lora_adapter=lora_adapter,
                            )
                        )
                    if base_seed is None:
                        base_seed = int(result.used_seed)
                    if sample_rate is None:
                        sample_rate = int(result.sample_rate)
                    elif sample_rate != int(result.sample_rate):
                        raise RuntimeError("分割音声のサンプルレートが一致しません")

                    audio = result.audio.float()
                    if audio_parts:
                        gap_samples = max(1, round(sample_rate * 0.16))
                        audio_parts.append(audio.new_zeros((*audio.shape[:-1], gap_samples)))
                    audio_parts.append(audio)
                    segment_duration = audio.shape[-1] / sample_rate
                    segment_records.append(
                        {
                            "index": index + 1,
                            "text": segment_text,
                            "duration": segment_duration,
                            "used_seed": int(result.used_seed),
                        }
                    )
                    for stage, seconds in result.stage_timings:
                        stage_totals[stage] = stage_totals.get(stage, 0.0) + float(seconds)
                    prefix = f"[segment {index + 1}/{len(segments)}] " if len(segments) > 1 else ""
                    runtime_messages.extend(f"{prefix}{message}" for message in result.messages)
                    with self._jobs_lock:
                        if job.cancel_requested:
                            raise _SynthesisCancelled
                        job.progress = 0.1 + 0.8 * ((index + 1) / len(segments))
                        job.message = (
                            f"音声を生成しています ({index + 1}/{len(segments)})"
                            if len(segments) > 1
                            else "音声を生成しています"
                        )
                        self._job_condition.notify_all()

                if sample_rate is None or not audio_parts:
                    raise RuntimeError("生成された音声がありません")
                combined_audio = torch.cat(audio_parts, dim=-1)
                stage_timings = list(stage_totals.items())

            line_stem = safe_stem(str(payload.line_id or "line"), fallback="line")
            audio_name = f"{line_stem[:48]}-{job_id[:10]}.wav"
            output_path = self.audio_dir / audio_name
            duration = combined_audio.shape[-1] / sample_rate
            metadata = {
                "job_id": job_id,
                "line_id": payload.line_id,
                "text": payload.text,
                "synthesis_text": synthesis_text,
                "caption": payload.caption,
                "audio_file": output_path.name,
                "sample_rate": sample_rate,
                "duration": duration,
                "used_seed": base_seed,
                "segment_count": len(segment_records),
                "segments": segment_records,
                "stage_timings": stage_timings,
                "runtime_messages": runtime_messages,
                "created_at": utc_now(),
            }
            metadata_path = output_path.with_suffix(".json")
            temporary_audio = output_path.with_suffix(".tmp.wav")
            temporary_metadata = metadata_path.with_suffix(".tmp")
            try:
                save_wav(temporary_audio, combined_audio, sample_rate)
                temporary_metadata.write_text(
                    json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                temporary_audio.replace(output_path)
                temporary_metadata.replace(metadata_path)
            except Exception:
                temporary_audio.unlink(missing_ok=True)
                temporary_metadata.unlink(missing_ok=True)
                output_path.unlink(missing_ok=True)
                metadata_path.unlink(missing_ok=True)
                raise
            with self._jobs_lock:
                if job.cancel_requested:
                    output_path.unlink(missing_ok=True)
                    metadata_path.unlink(missing_ok=True)
                    job.status = "cancelled"
                    job.message = "生成完了後に破棄しました"
                else:
                    job.status = "completed"
                    job.progress = 1.0
                    job.message = "生成完了"
                    job.audio_file = output_path.name
                    job.sample_rate = sample_rate
                    job.duration = duration
                    job.used_seed = base_seed
                    job.segments = segment_records
                    job.stage_timings = stage_timings
                    job.runtime_messages = runtime_messages
                job.generation_seconds = time.perf_counter() - started
                job.finished_at = utc_now()
                self._job_condition.notify_all()
        except _SynthesisCancelled:
            with self._jobs_lock:
                job.status = "cancelled"
                job.message = "生成を停止しました"
                job.finished_at = utc_now()
                job.generation_seconds = time.perf_counter() - started
                self._job_condition.notify_all()
        except Exception as exc:
            with self._jobs_lock:
                if job.cancel_requested:
                    job.status = "cancelled"
                    job.message = "生成を停止しました"
                else:
                    job.status = "failed"
                    job.error = str(exc)
                    job.message = "生成に失敗しました"
                job.finished_at = utc_now()
                job.generation_seconds = time.perf_counter() - started
                self._job_condition.notify_all()

    def _run_drama_job(
        self,
        job: SynthesisJob,
        payload: SynthesisPayload,
        started: float,
    ) -> None:
        """Generate one 44.1 kHz mono WAV through the resident service."""

        cancel_event = threading.Event()
        with self._jobs_lock:
            self._drama_cancel_events[job.id] = cancel_event
            if job.cancel_requested:
                cancel_event.set()
        try:
            manager = self._drama3()
            model = str(
                payload.drama_model
                or payload.model
                or (self._model_info or {}).get("model")
                or "drama3-small"
            )
            with self._model_operation_lock:
                active_engine = getattr(self, "_engine_name", "irodori")
                active_model = (self._model_info or {}).get("model")
                if active_engine != "drama3" or active_model != model:
                    self._prepare_drama_job_model(model)
            if not manager.status().get("healthy"):
                manager.ensure_running()
            synthesis_text = payload.synthesis_text or payload.text
            references: list[dict[str, str]] = []
            raw_references = payload.drama_references or payload.reference_wavs
            for item in raw_references:
                path = self._validated_file(str(item.get("path") or ""), "Drama3 reference audio")
                transcript = str(item.get("transcript") or "").strip()
                if not transcript:
                    raise ValueError("Drama3 reference audio requires a transcript")
                references.append({"path": path, "transcript": transcript})
            voice = payload.drama_voice or "none"
            if voice != "none" and not Path(voice).expanduser().is_file():
                raise FileNotFoundError(f"Drama3 voice not found: {voice}")
            request_id = str(payload.request_id or job.id)
            service_text = synthesis_text
            if payload.drama_tags.strip():
                service_text = f"{payload.drama_tags.strip()}\n{synthesis_text}"
            with self._jobs_lock:
                if job.cancel_requested:
                    raise _SynthesisCancelled
                job.progress = 0.2
                job.message = "Drama3で音声を生成しています"
                self._job_condition.notify_all()
            wav_bytes = manager.client.synthesize(
                model=model,
                text=service_text,
                voice=voice,
                reference_wavs=references,
                seed=payload.seed,
                temperature=payload.temperature,
                top_k=payload.top_k,
                top_p=payload.top_p,
                request_id=request_id,
                cancel_event=cancel_event,
            )
            with self._jobs_lock:
                cancelled = job.cancel_requested
            if cancelled:
                raise _SynthesisCancelled
            with self._runtime_lock:
                if self._model_info and self._model_info.get("model") == model:
                    self._model_info["loaded"] = True
                self._model_loading = False
            try:
                with wave.open(io.BytesIO(wav_bytes), "rb") as reader:
                    channels = reader.getnchannels()
                    sample_rate = reader.getframerate()
                    frames = reader.getnframes()
                    sample_width = reader.getsampwidth()
                    pcm = reader.readframes(frames)
            except (wave.Error, EOFError) as exc:
                raise ValueError(f"Drama3 service returned invalid WAV: {exc}") from exc
            if channels != 1 or sample_rate != 44100:
                raise ValueError(
                    f"Drama3 service must return 44100 Hz mono WAV (got {sample_rate} Hz/{channels} ch)"
                )
            if frames <= 0 or sample_width != 2 or len(pcm) != frames * channels * sample_width:
                raise ValueError("Drama3 service returned empty, truncated or non-PCM16 WAV audio")
            line_stem = safe_stem(str(payload.line_id or "line"), fallback="line")
            audio_name = f"{line_stem[:48]}-{job.id[:10]}.wav"
            output_path = self.audio_dir / audio_name
            temporary = output_path.with_suffix(".tmp")
            duration = frames / sample_rate
            metadata = {
                "job_id": job.id,
                "engine": "drama3",
                "model": model,
                "voice": voice,
                "reference_wavs": references,
                "drama_tags": payload.drama_tags,
                "text": payload.text,
                "synthesis_text": synthesis_text,
                "audio_file": output_path.name,
                "sample_rate": sample_rate,
                "duration": duration,
                "used_seed": payload.seed,
                "segment_count": 1,
                "segments": [{"index": 1, "text": synthesis_text, "duration": duration}],
                "runtime_messages": ["Drama3 service synthesis"],
                "created_at": utc_now(),
            }
            with self._jobs_lock:
                if job.cancel_requested:
                    raise _SynthesisCancelled
                metadata_path = output_path.with_suffix(".json")
                metadata_temporary = metadata_path.with_name(metadata_path.name + ".tmp")
                try:
                    temporary.write_bytes(wav_bytes)
                    temporary.replace(output_path)
                    metadata_temporary.write_text(
                        json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
                    )
                    metadata_temporary.replace(metadata_path)
                except Exception:
                    temporary.unlink(missing_ok=True)
                    output_path.unlink(missing_ok=True)
                    metadata_path.unlink(missing_ok=True)
                    metadata_temporary.unlink(missing_ok=True)
                    raise
                job.status = "completed"
                job.progress = 1.0
                job.message = "生成完了"
                job.audio_file = output_path.name
                job.sample_rate = sample_rate
                job.duration = duration
                job.used_seed = payload.seed
                job.segments = metadata["segments"]
                job.runtime_messages = metadata["runtime_messages"]
                job.generation_seconds = time.perf_counter() - started
                job.finished_at = utc_now()
                self._job_condition.notify_all()

        except _SynthesisCancelled:
            self._model_loading = False
            with self._jobs_lock:
                job.status = "cancelled"
                job.message = "生成を停止しました"
                job.finished_at = utc_now()
                job.generation_seconds = time.perf_counter() - started
                self._job_condition.notify_all()
        except Exception as exc:
            self._model_loading = False
            with self._jobs_lock:
                if job.cancel_requested:
                    job.status = "cancelled"
                    job.message = "生成を停止しました"
                else:
                    job.status = "failed"
                    job.error = str(exc)
                    job.message = "生成に失敗しました"
                job.finished_at = utc_now()
                job.generation_seconds = time.perf_counter() - started
                self._job_condition.notify_all()

        finally:
            with self._jobs_lock:
                self._drama_cancel_events.pop(job.id, None)

    @staticmethod
    def _validated_file(raw_path: str, label: str) -> str:
        path = Path(raw_path).expanduser()
        if not path.is_file():
            raise FileNotFoundError(f"{label} not found: {path}")
        return str(path.resolve())

    @staticmethod
    def _validated_directory(raw_path: str, label: str) -> str:
        path = Path(raw_path).expanduser()
        if not path.is_dir():
            raise FileNotFoundError(f"{label} not found: {path}")
        return str(path.resolve())
