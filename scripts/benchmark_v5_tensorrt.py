"""Measure the v5 RF baseline and TensorRT velocity on identical requests."""
import argparse
import json
import sys
import time
from pathlib import Path

import torch
from irodori_tts.inference_runtime import InferenceRuntime, RuntimeKey, SamplingRequest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "studio_backend"))
from irodori_v5_tensorrt import TensorRTVelocity


def main():
    p = argparse.ArgumentParser()
    p.add_argument("checkpoint")
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--reference")
    p.add_argument("--precision", default="bf16")
    args = p.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    runtime = InferenceRuntime.from_key(RuntimeKey(
        checkpoint=args.checkpoint, model_device="cuda", model_precision=args.precision,
        codec_device="cuda", codec_precision="bf16",
    ))
    text = "\u3053\u3093\u306b\u3061\u306f\u3002\u4eca\u65e5\u306f\u3068\u3066\u3082\u3044\u3044\u5929\u6c17\u3067\u3059\u306d\u3002"
    common = dict(text=text, seed=42, style_caption="calm, friendly", context_kv_cache=True)
    if args.reference:
        common["ref_wavs"] = [args.reference]
    else:
        common["voice_caption"] = "young adult female voice"
    def run(label, steps):
        torch.cuda.synchronize()
        start = time.perf_counter()
        result = runtime.synthesize(SamplingRequest(**common, num_steps=steps), log_fn=lambda s: print(s, flush=True))
        torch.cuda.synchronize()
        import soundfile as sf
        a = result.audio.detach().float().cpu().flatten().numpy()
        sf.write(args.output / (label + ".wav"), a, result.sample_rate)
        print("BENCH", json.dumps(dict(label=label, seconds=time.perf_counter()-start, audio_seconds=len(a)/result.sample_rate,
            finite=bool(torch.isfinite(result.audio).all()), peak=float(abs(a).max()), stage_timings=result.stage_timings)), flush=True)
        return result
    try:
        run("warmup", 20)
        run("torch40", 40)
        base = run("torch20", 20)
        accel = TensorRTVelocity(runtime.model, args.checkpoint)
        runtime.model.velocity = accel
        try:
            for label in ("trt20_first", "trt20_warm"):
                accel.reset_request()
                result = run(label, 20)
                print("TRT", json.dumps(dict(calls=accel.calls, fallback=accel.fallback_calls, error=accel.error)), flush=True)
                if not accel.calls or accel.error:
                    raise RuntimeError(accel.error or "No TensorRT execution")
                if result.audio.shape == base.audio.shape:
                    diff = (result.audio.float() - base.audio.float()).square().mean().sqrt().item()
                    print("WAVE_RMSE", diff, flush=True)
        finally:
            runtime.model.velocity = accel.original
            accel.reset_request()
            del accel
    finally:
        runtime.unload()


if __name__ == "__main__":
    main()
