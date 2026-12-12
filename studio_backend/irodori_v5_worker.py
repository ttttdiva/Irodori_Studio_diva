"""Python 3.12+ process entrypoint for the official v5-only runtime."""
from __future__ import annotations

import base64
import contextlib
import json
import sys


def main():
    protocol = sys.stdout
    # The official runtime and codec emit ordinary progress on stdout.
    with contextlib.redirect_stdout(sys.stderr):
        from irodori_tts.inference_runtime import RuntimeKey, SamplingRequest, InferenceRuntime
        runtime = None
        accelerator = None
        accelerator_error = None
        trt_requested = False
        try:
            for line in sys.stdin:
                try:
                    message = json.loads(line)
                    if message["action"] == "load":
                        runtime = InferenceRuntime.from_key(RuntimeKey(**message["key"]))
                        accelerator = None
                        accelerator_error = None
                        trt_requested = bool(message.get("tensorrt")) and not runtime.is_meanflow
                        defaults = runtime.defaults
                        result = {
                            "is_meanflow": bool(runtime.is_meanflow),
                            "max_ref_seconds": defaults.max_ref_seconds,
                            "max_text_len": defaults.max_text_len,
                            "parameter_count": sum(p.numel() for p in runtime.model.parameters()),
                            "inference_backend": "tensorrt_pending" if trt_requested else "pytorch",
                            "tensorrt_error": None,
                        }
                    elif message["action"] == "synthesize" and runtime is not None:
                        request = SamplingRequest(**message["request"])
                        # Never use serialized base-model weights for an adapter. Once
                        # upstream has wrapped the model with PEFT, keep using PyTorch.
                        eligible = (trt_requested and request.context_kv_cache
                                    and not request.lora_adapter_dir
                                    and not runtime._lora_adapter_names)
                        if eligible and accelerator is None and accelerator_error is None:
                            try:
                                from irodori_v5_tensorrt import TensorRTVelocity
                                accelerator = TensorRTVelocity(runtime.model, runtime.key.checkpoint)
                            except Exception as exc:
                                accelerator_error = f"{type(exc).__name__}: {exc}"
                        active = accelerator if eligible else None
                        if active:
                            active.reset_request()
                            runtime.model.velocity = active
                        try:
                            response = runtime.synthesize(request)
                        finally:
                            if active:
                                runtime.model.velocity = active.original
                                active.packed.clear()
                        calls = active.calls if active else 0
                        fallback = active.fallback_calls if active else 0
                        error = (active.error if active else None) or accelerator_error
                        backend = "tensorrt" if calls and not fallback else "mixed" if calls else "pytorch"
                        if trt_requested:
                            response.messages.append(
                                f"info: v5 inference backend={backend}; TensorRT calls={calls}, "
                                f"PyTorch fallback calls={fallback}" + (f"; {error}" if error else "")
                            )
                        result = {
                            "audio": base64.b64encode(response.audio.detach().cpu().float().contiguous().numpy().tobytes()).decode("ascii"),
                            "sample_rate": response.sample_rate,
                            "used_seed": response.used_seed,
                            "stage_timings": response.stage_timings,
                            "messages": response.messages,
                            "acceleration": {
                                "inference_backend": backend,
                                "tensorrt_calls": calls,
                                "tensorrt_fallback_calls": fallback,
                                "tensorrt_error": error,
                            },
                        }
                    else:
                        raise ValueError("unknown worker action")
                    output = {"ok": True, "result": result}
                except Exception as exc:
                    output = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
                protocol.write(json.dumps(output, ensure_ascii=False) + "\n")
                protocol.flush()
        finally:
            accelerator = None
            if runtime is not None:
                runtime.unload()


if __name__ == "__main__":
    main()
