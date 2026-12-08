"""CPU-only protocol tests: no torch, model weights, network, or worker threads."""
from __future__ import annotations

import importlib.util
import json
import queue
import sys
import tempfile
import threading
import unittest
import wave
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from studio_backend.models import ModelLoadRequest, SynthesisPayload


@dataclass(frozen=True)
class FakeRuntimeKey:
    checkpoint: str
    model_device: str
    model_precision: str
    codec_device: str
    codec_precision: str
    compile_model: bool
    compile_dynamic: bool


def fake_runtime() -> SimpleNamespace:
    return SimpleNamespace(
        model_cfg=SimpleNamespace(
            use_caption_condition=True, use_speaker_condition_resolved=True,
            use_duration_predictor=True,
        ),
        default_text_max_len=512, default_caption_max_len=512,
        default_max_ref_seconds=120,
        model=SimpleNamespace(parameters=lambda: [SimpleNamespace(numel=lambda: 3290000000)]),
        _prepare_lora_for_request=lambda *args, **kwargs: None,
    )


class EngineModelLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        torch = ModuleType("torch")
        torch.cuda = SimpleNamespace(is_available=lambda: False)
        upstream = ModuleType("irodori_tts.inference_runtime")
        upstream.RuntimeKey = FakeRuntimeKey
        upstream.SamplingRequest = SimpleNamespace
        upstream.clear_cached_runtime = Mock()
        upstream.download_hf_checkpoint = Mock()
        upstream.get_cached_runtime = Mock(return_value=(fake_runtime(), True))
        upstream.save_wav = Mock()

        def resolve_device(device):
            if device != "cpu":
                raise ValueError(f"{device} is unavailable")
            return SimpleNamespace(type="cpu")

        def resolve_dtype(*, precision, device):
            if precision == "bf16" and device.type not in ("cuda", "xpu"):
                raise ValueError("precision='bf16' currently requires CUDA or XPU device.")
            return precision

        upstream.resolve_runtime_device = Mock(side_effect=resolve_device)
        upstream.resolve_runtime_dtype = Mock(side_effect=resolve_dtype)
        self.modules = patch.dict(sys.modules, {
            "torch": torch, "irodori_tts": ModuleType("irodori_tts"),
            "irodori_tts.inference_runtime": upstream,
        })
        self.modules.start()
        self.addCleanup(self.modules.stop)
        spec = importlib.util.spec_from_file_location(
            "_studio_engine_lifecycle_test", Path(__file__).parents[1] / "studio_backend/engine.py"
        )
        self.module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = self.module
        self.addCleanup(sys.modules.pop, spec.name, None)
        spec.loader.exec_module(self.module)
        self.engine = self.module.StudioEngine.__new__(self.module.StudioEngine)
        for name in ("_runtime_lock", "_jobs_lock", "_model_operation_lock"):
            setattr(self.engine, name, threading.RLock())
        self.engine._runtime = None
        self.engine._runtime_key = None
        self.engine._model_info = None
        self.engine.cpu_health_only = False
        self.engine._model_loading = False
        self.engine._model_error = None
        self.engine.jobs = {}
        self.engine._queue = queue.Queue()
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.checkpoint = Path(self.temporary.name) / "model.safetensors"
        header = json.dumps({"__metadata__": {"config_json": "{}"}}).encode()
        self.checkpoint.write_bytes(len(header).to_bytes(8, "little") + header)
        self.request = ModelLoadRequest(
            checkpoint=str(self.checkpoint), model_device="cpu", model_precision="fp32",
            codec_device="cpu", codec_precision="fp32",
        )

    def test_segment_failure_and_output_failure_can_retry_cleanly(self) -> None:
        engine = self.engine
        engine.audio_dir = Path(self.temporary.name) / "audio"
        engine.audio_dir.mkdir()
        engine._job_condition = threading.Condition(engine._jobs_lock)

        class Audio:
            def __init__(self, length):
                self.shape = (1, length)

            def float(self):
                return self

            def new_zeros(self, shape):
                return Audio(shape[-1])

        self.module.torch.cat = lambda parts, *, dim: Audio(sum(p.shape[dim] for p in parts))

        def save_wav(path, audio, sample_rate):
            with wave.open(str(path), "wb") as output:
                output.setparams((1, 2, sample_rate, 0, "NONE", ""))
                output.writeframes(b"\0\0" * audio.shape[-1])
            return path

        def result(seed):
            return SimpleNamespace(
                audio=Audio(80), used_seed=seed, sample_rate=8000, stage_timings=[], messages=[],
            )

        sampling = Mock(side_effect=[result(17), RuntimeError("segment error")])
        engine._runtime = SimpleNamespace(synthesize=sampling)
        self.module.save_wav = Mock(side_effect=save_wav)
        payload = SynthesisPayload(text="あ" * 120, line_id="line", seed=17)

        def run():
            job_id = engine.create_job(payload)["id"]
            engine._run_job(job_id)
            return engine.get_job(job_id)

        failed = run()
        self.assertEqual((failed["status"], failed["error"]), ("failed", "segment error"))
        self.assertEqual(list(engine.audio_dir.iterdir()), [])

        sampling.side_effect = [result(17), result(18)]
        real_replace = Path.replace

        def fail_metadata_publish(path, target):
            if Path(target).suffix == ".json":
                raise OSError("metadata write failure")
            return real_replace(path, target)

        with patch.object(Path, "replace", fail_metadata_publish):
            failed = run()
        self.assertEqual((failed["status"], failed["error"]), ("failed", "metadata write failure"))
        self.assertEqual(list(engine.audio_dir.iterdir()), [])

        sampling.side_effect = [result(17), result(18)]
        completed = run()
        self.assertEqual(completed["status"], "completed")
        self.assertEqual([part["used_seed"] for part in completed["segments"]], [17, 18])
        self.assertEqual([call.args[0].seed for call in sampling.call_args_list[-2:]], [17, 18])
        wav = engine.audio_dir / completed["audio_file"]
        self.assertEqual(set(engine.audio_dir.iterdir()), {wav, wav.with_suffix(".json")})
        with wave.open(str(wav), "rb") as output:
            self.assertEqual(output.getnframes(), 80 * 2 + 1280)

    def test_cpu_health_status_does_not_touch_cuda(self) -> None:
        class ForbiddenCuda:
            def __getattr__(self, name):
                raise AssertionError(f"Unexpected CUDA probe: {name}")

        self.engine.cpu_health_only = True
        self.module.torch.cuda = ForbiddenCuda()

        status = self.engine.status()

        self.assertIsNone(status["cuda"])
        self.assertFalse(status["loaded"])

    def test_large_switch_releases_old_runtime_before_allocation(self) -> None:
        self.engine._runtime = fake_runtime()
        self.engine._runtime_key = "old-key"
        self.engine._model_info = {"loaded": True, "name": "Old Small"}
        calls = []
        self.module.clear_cached_runtime.side_effect = lambda: calls.append("unload")

        def load(key):
            calls.append("load")
            self.assertIsNone(self.engine._runtime)
            self.assertIsNone(self.engine._model_info)
            return fake_runtime(), True

        self.module.get_cached_runtime.side_effect = load
        status = self.engine.load_model(self.request)
        self.assertEqual(calls, ["unload", "load"])
        self.assertTrue(status["loaded"])
        self.assertEqual(status["max_ref_seconds"], 120)
        self.assertTrue(status["supports_lora"])
        self.assertFalse(status["loading"])

    def test_failed_replacement_never_reports_unloaded_old_model_as_loaded(self) -> None:
        self.engine.load_model(self.request)
        self.module.get_cached_runtime.side_effect = RuntimeError("out of memory")
        changed = self.request.model_copy(update={"compile_model": True})
        with self.assertRaisesRegex(RuntimeError, "out of memory"):
            self.engine.load_model(changed)
        self.assertFalse(self.engine.status()["loaded"])
        self.assertFalse(self.engine.status()["loading"])
        self.assertEqual(self.engine.status()["load_error"], "out of memory")

    def test_invalid_model_and_codec_selections_preserve_resident_runtime(self) -> None:
        self.engine.load_model(self.request)
        resident = self.engine._runtime
        resident_key = self.engine._runtime_key
        resident_info = dict(self.engine._model_info)
        self.module.get_cached_runtime.reset_mock()
        for patch_values in (
            {"model_device": "cpu", "model_precision": "bf16"},
            {"codec_device": "cpu", "codec_precision": "bf16"},
            {"model_device": "cuda", "model_precision": "fp32"},
            {"codec_device": "cuda", "codec_precision": "fp32"},
        ):
            with self.subTest(selection=patch_values):
                request = self.request.model_copy(update={
                    "checkpoint": "Aratako/Irodori-TTS-v4-Large", **patch_values,
                })
                with self.assertRaises(ValueError):
                    self.engine.load_model(request)
                self.assertIs(self.engine._runtime, resident)
                self.assertEqual(self.engine._runtime_key, resident_key)
                self.assertEqual(self.engine._model_info, resident_info)
                self.assertTrue(self.engine.status()["loaded"])
                self.assertFalse(self.engine.status()["loading"])
                self.assertTrue(self.engine.status()["load_error"])
        self.module.clear_cached_runtime.assert_not_called()
        self.module.get_cached_runtime.assert_not_called()
        self.module.download_hf_checkpoint.assert_not_called()

    def test_same_runtime_key_is_reused_without_unloading(self) -> None:
        self.engine.load_model(self.request)
        self.engine.load_model(self.request)
        self.module.clear_cached_runtime.assert_not_called()

    def test_local_snapshot_symlink_keeps_safetensors_and_tokenizer_location(self) -> None:
        blob = self.checkpoint.parent / "blobs" / "extensionless"
        blob.parent.mkdir()
        self.checkpoint.rename(blob)
        snapshot = self.checkpoint.parent / "snapshots" / "revision"
        checkpoint = snapshot / "variant" / "model.safetensors"
        checkpoint.parent.mkdir(parents=True)
        try:
            checkpoint.symlink_to(blob)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"File symlinks unavailable: {exc}")
        tokenizer = snapshot / "tokenizer" / "tokenizer_config.json"
        tokenizer.parent.mkdir()
        tokenizer.write_text("{}")
        status = self.engine.load_model(self.request.model_copy(update={"checkpoint": str(checkpoint)}))
        key = self.module.get_cached_runtime.call_args.args[0]
        self.assertEqual(key.checkpoint, str(checkpoint))
        self.assertEqual(Path(key.checkpoint).suffix, ".safetensors")
        self.assertTrue((Path(key.checkpoint).parent.parent / "tokenizer" / "tokenizer_config.json").is_file())
        self.assertEqual(status["checkpoint"], str(checkpoint))
        self.module.download_hf_checkpoint.assert_not_called()

    def test_compile_disables_dynamic_lora_capability(self) -> None:
        status = self.engine.load_model(self.request.model_copy(update={"compile_model": True}))
        self.assertFalse(status["supports_lora"])

    def test_corrupt_header_is_rejected_before_runtime_load(self) -> None:
        self.checkpoint.write_bytes(b"broken")
        with self.assertRaises(ValueError):
            self.engine.load_model(self.request)
        self.module.get_cached_runtime.assert_not_called()

    def test_quantized_precision_is_rejected_before_large_download(self) -> None:
        request = self.request.model_copy(update={
            "checkpoint": "Aratako/Irodori-TTS-v4-Large-Quantized/int8-weight-only",
        })
        with self.assertRaisesRegex(ValueError, "bf16"):
            self.engine.load_model(request)
        self.module.download_hf_checkpoint.assert_not_called()

    def test_int4_cannot_use_cpu_even_when_cuda_exists_elsewhere(self) -> None:
        request = self.request.model_copy(update={
            "checkpoint": "Aratako/Irodori-TTS-v4-Large-Quantized/int4-weight-only",
            "model_precision": "bf16",
        })
        with patch.object(self.module.importlib.util, "find_spec", return_value=object()):
            with self.assertRaisesRegex(ValueError, "requires CUDA"):
                self.engine.load_model(request)
        self.module.download_hf_checkpoint.assert_not_called()


if __name__ == "__main__":
    unittest.main()
