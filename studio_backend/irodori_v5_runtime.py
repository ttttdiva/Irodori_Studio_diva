"""Isolated, Studio-owned v5 runtime; never replace the legacy v4 backend."""
from __future__ import annotations

import atexit
import base64
import json
import os
import shutil
import struct
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from studio_backend.app_paths import studio_app_data_root

V5_REVISION = "2cb61fbec0594815809cb59ed01487b1c7157060"
V5_REPO = "Aratako/Irodori-TTS-v5-Small"
_SETUP_LOCK = threading.Lock()
_TRT_SETUP_ATTEMPTED = False
_TRT_SETUP_ERROR: str | None = None
TRT_REQUIREMENTS = ("tensorrt-rtx-cu12==1.7.1.116", "onnx==1.23.2")


def ensure_v5_tensorrt(python: Path) -> str | None:
    """Add optional Windows GPU dependencies without replacing the pinned Torch runtime."""
    global _TRT_SETUP_ATTEMPTED, _TRT_SETUP_ERROR
    with _SETUP_LOCK:
        if _TRT_SETUP_ATTEMPTED:
            return _TRT_SETUP_ERROR
        _TRT_SETUP_ATTEMPTED = True
        marker = managed_v5_root() / ".studio-v5-tensorrt-ready"
        version = " ".join(TRT_REQUIREMENTS)
        if marker.is_file() and marker.read_text().strip() == version:
            return None
        try:
            probe = "import tensorrt_rtx, onnx; assert tensorrt_rtx.__version__ == '1.7.1.116' and onnx.__version__ == '1.23.2'"
            if subprocess.run([str(python), "-c", probe], capture_output=True).returncode != 0:
                subprocess.run(["uv", "pip", "install", "--python", str(python), *TRT_REQUIREMENTS],
                               cwd=managed_v5_root(), check=True, timeout=180)
                subprocess.run([str(python), "-c", probe], check=True)
            marker.write_text(version + "\n")
            return None
        except (OSError, subprocess.SubprocessError) as exc:
            _TRT_SETUP_ERROR = f"TensorRT setup unavailable: {exc}"
            return _TRT_SETUP_ERROR


def is_v5_checkpoint(source: str) -> bool:
    if "irodori-tts-v5" in source.casefold():
        return True
    path = Path(source)
    if not path.is_file() or path.suffix.lower() != ".safetensors":
        return False
    try:
        with path.open("rb") as f:
            n = struct.unpack("<Q", f.read(8))[0]
            if not 0 < n <= 64 * 1024 * 1024:
                return False
            cfg = json.loads(json.loads(f.read(n))["__metadata__"]["config_json"])
        return isinstance(cfg, dict) and "prefix_dim" in cfg
    except (OSError, ValueError, TypeError, KeyError, struct.error):
        return False


def managed_v5_root() -> Path:
    return studio_app_data_root() / "backends" / "Irodori-TTS-v5"


def ensure_v5_python() -> Path:
    """Prepare only the separate v5 checkout and pinned inference dependencies."""
    root = managed_v5_root()
    python = root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    marker = root / ".studio-v5-ready"
    with _SETUP_LOCK:
        if python.is_file() and marker.is_file() and marker.read_text().strip() == V5_REVISION:
            return python
        if not shutil.which("git") or not shutil.which("uv"):
            raise RuntimeError("Irodori v5 requires git and uv (Python 3.12+)")
        root.parent.mkdir(parents=True, exist_ok=True)
        if not (root / ".git").exists():
            if root.exists() and any(root.iterdir()):
                raise RuntimeError("v5 backend directory is not an owned Git checkout")
            subprocess.run(["git", "clone", "https://github.com/Aratako/Irodori-TTS.git", str(root)], check=True)
        revision = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
        if revision != V5_REVISION or not (root / "irodori_tts" / "inference_runtime.py").is_file():
            if subprocess.check_output(["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"], text=True).strip():
                raise RuntimeError("v5 backend has local edits")
            subprocess.run(["git", "-C", str(root), "fetch", "origin", V5_REVISION], check=True)
            subprocess.run(["git", "-C", str(root), "checkout", "--detach", V5_REVISION], check=True)
        # v5 upstream locks sentencepiece 0.1.99, which lacks a Windows
        # CPython 3.12 wheel. Use the tested inference dependency set instead
        # of installing the upstream training/Gradio stack.
        if not python.is_file():
            subprocess.run(["uv", "venv", "--python", "3.12", str(python.parent.parent)], cwd=root, check=True)
        pip = ["uv", "pip", "install", "--python", str(python)]
        index = "https://download.pytorch.org/whl/cu128" if os.name == "nt" else "https://download.pytorch.org/whl/cpu"
        suffix = "+cu128" if os.name == "nt" else "+cpu"
        subprocess.run(pip + ["--index", index, "torch==2.10.0" + suffix, "torchaudio==2.10.0" + suffix], cwd=root, check=True)
        subprocess.run(pip + ["-r", str(Path(__file__).with_name("irodori_v5_requirements.txt"))], cwd=root, check=True)
        subprocess.run(pip + ["--no-deps", "dacvae @ git+https://github.com/facebookresearch/dacvae@414c20785fc3a28373073ea8ef7a1316eeeaca6e",
                              "descript-audiotools==0.7.2", "silentcipher @ git+https://github.com/SesameAILabs/silentcipher.git@d46d7d0893a583d8968ab3a6626e2289faec9152"], cwd=root, check=True)
        subprocess.run([str(python), "-c", "from irodori_tts.inference_runtime import RuntimeKey, SamplingRequest"], cwd=root, check=True)
        marker.write_text(V5_REVISION + "\n")
        return python


@dataclass(frozen=True)
class V5RuntimeKey:
    checkpoint: str
    model_device: str
    model_precision: str
    codec_device: str
    codec_precision: str
    compile_model: bool = False
    compile_dynamic: bool = False


class V5Runtime:
    """One resident subprocess. JSON-lines control, float32 audio encoded as base64."""
    def __init__(self, key: V5RuntimeKey):
        python = ensure_v5_python()
        from studio_backend.model_catalog import read_safetensors_metadata
        try:
            config = json.loads(read_safetensors_metadata(Path(key.checkpoint)).get('config_json', '{}'))
            meanflow = config.get('flow_parameterization') == 'meanflow'
        except (OSError, ValueError, TypeError, AttributeError):
            meanflow = 'v5-small-mf' in key.checkpoint.casefold()
        trt_enabled = (not meanflow and os.name == "nt" and key.model_device.startswith("cuda")
                       and key.model_precision == "bf16"
                       and os.environ.get("IRODORI_V5_TENSORRT", "1") != "0")
        trt_error = ensure_v5_tensorrt(python) if trt_enabled else None
        self._tensorrt_setup_error = trt_error
        worker = Path(__file__).with_name("irodori_v5_worker.py")
        self._process = subprocess.Popen(
            [str(python), "-u", str(worker)],
            cwd=managed_v5_root(),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="strict",
            env={**os.environ, "PYTHONPATH": str(managed_v5_root()), "PYTHONUTF8": "1", "HF_HUB_DISABLE_PROGRESS_BARS": "1"},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        atexit.register(self.unload)
        try:
            self.info = self._call({"action": "load", "key": {
                "checkpoint": key.checkpoint, "model_device": key.model_device,
                "model_precision": key.model_precision, "codec_device": key.codec_device,
                "codec_precision": key.codec_precision,
            }, "tensorrt": trt_enabled and trt_error is None})
            if trt_error:
                self.info["tensorrt_error"] = trt_error
        except BaseException:
            self.unload()
            raise

    def _call(self, payload: dict[str, Any]) -> dict[str, Any]:
        proc = self._process
        if proc.poll() is not None or proc.stdin is None or proc.stdout is None:
            raise RuntimeError("Irodori v5 worker is not running")
        proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        proc.stdin.flush()
        line = proc.stdout.readline()
        if not line:
            raise RuntimeError("Irodori v5 worker exited")
        response = json.loads(line)
        if not response.get("ok"):
            raise RuntimeError(str(response.get("error") or "Irodori v5 worker error"))
        return response["result"]

    def synthesize(self, request: dict[str, Any]):
        import torch
        response = self._call({"action": "synthesize", "request": request})
        raw = bytearray(base64.b64decode(response.pop("audio")))
        response["audio"] = torch.frombuffer(raw, dtype=torch.float32).clone().reshape(1, -1)
        self.info.update(response.pop("acceleration", {}))
        if self._tensorrt_setup_error:
            self.info["tensorrt_error"] = self._tensorrt_setup_error
        return SimpleNamespace(**response)

    def unload(self):
        proc = getattr(self, "_process", None)
        if proc is None:
            return
        self._process = None
        try:
            if proc.stdin is not None and not proc.stdin.closed:
                proc.stdin.close()
            proc.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()
            proc.wait(timeout=10)
        finally:
            if proc.stdout is not None:
                proc.stdout.close()
            atexit.unregister(self.unload)
