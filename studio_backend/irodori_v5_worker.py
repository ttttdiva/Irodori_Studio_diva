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
        try:
            for line in sys.stdin:
                try:
                    message = json.loads(line)
                    if message["action"] == "load":
                        runtime = InferenceRuntime.from_key(RuntimeKey(**message["key"]))
                        defaults = runtime.defaults
                        result = {
                            "max_ref_seconds": defaults.max_ref_seconds,
                            "max_text_len": defaults.max_text_len,
                            "parameter_count": sum(p.numel() for p in runtime.model.parameters()),
                        }
                    elif message["action"] == "synthesize" and runtime is not None:
                        response = runtime.synthesize(SamplingRequest(**message["request"]))
                        result = {
                            "audio": base64.b64encode(response.audio.detach().cpu().float().contiguous().numpy().tobytes()).decode("ascii"),
                            "sample_rate": response.sample_rate,
                            "used_seed": response.used_seed,
                            "stage_timings": response.stage_timings,
                            "messages": response.messages,
                        }
                    else:
                        raise ValueError("unknown worker action")
                    output = {"ok": True, "result": result}
                except Exception as exc:
                    output = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
                protocol.write(json.dumps(output, ensure_ascii=False) + "\n")
                protocol.flush()
        finally:
            if runtime is not None:
                runtime.unload()


if __name__ == "__main__":
    main()
