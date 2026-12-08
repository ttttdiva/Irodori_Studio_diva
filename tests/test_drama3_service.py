from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import wave
from pathlib import Path

STUDIO_ROOT = Path(__file__).resolve().parents[1]
if str(STUDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDIO_ROOT))

from tools.drama3.service import (  # noqa: E402
    MODEL_FILENAMES,
    Drama3Service,
    ServiceConfig,
)

MOCK_WORKER = r'''
import base64, json, os, pathlib, sys, time

def emit(obj):
    sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
    sys.stdout.flush()

args = sys.argv[1:]
counter = pathlib.Path(os.environ.get("MOCK_COUNTER", ""))
if counter:
    counter.parent.mkdir(parents=True, exist_ok=True)
    old = int(counter.read_text() or "0") if counter.exists() else 0
    counter.write_text(str(old + 1))
if args and args[0] == "voice":
    out = pathlib.Path(args[-1])
    out.write_bytes(b"mock voice")
    raise SystemExit(0)

emit({"type": "ready", "protocol": 4, "version": "0.11.2", "model": {"sample_rate": 44100}})
for line in sys.stdin:
    request = json.loads(line)
    kind = request.get("type")
    if kind == "add_voice":
        emit({"type": "end", "id": request["id"]})
    elif kind == "cancel":
        emit({"type": "cancelled", "id": request["id"]})
    elif kind == "synthesize":
        if request.get("text") == "wait":
            while True:
                time.sleep(0.02)
        pcm = b"\x01\x00\x02\x00"
        emit({"type": "chunk", "id": request["id"], "seq": 0,
              "pcm": base64.b64encode(pcm).decode("ascii")})
        emit({"type": "end", "id": request["id"], "seed": request.get("seed", 7),
              "samples": 2, "stop": "complete"})
'''


class Drama3ServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.model_root = self.root / "models"
        self.model_root.mkdir()
        for filename in MODEL_FILENAMES.values():
            (self.model_root / filename).write_bytes(b"fake model")
            (self.model_root / (filename + ".json")).write_text("{}", encoding="utf-8")
        self.worker_script = self.root / "mock_worker.py"
        self.worker_script.write_text(MOCK_WORKER, encoding="utf-8")
        self.counter = self.root / "worker-count.txt"
        self.manifest = self.root / "runtime.json"
        self.manifest.write_text(
            json.dumps(
                {
                    "version": 1,
                    "models": {
                        model_id: {
                            "argv": [sys.executable, str(self.worker_script)],
                            "device": "CPU",
                            "path_style": "windows" if os.name == "nt" else "wsl",
                            "env": {"MOCK_COUNTER": str(self.counter)},
                        }
                        for model_id in ("drama3-small", "drama3-q4_k", "drama3-q5_k")
                    },
                }
            ),
            encoding="utf-8",
        )
        self.service = Drama3Service(
            ServiceConfig.from_values(
                runtime_manifest=self.manifest,
                model_root=self.model_root,
                data_root=self.root / "service-data",
                port=0,
                worker_start_timeout=5,
                request_timeout=5,
                cancel_timeout=0.3,
            )
        )
        host, port = self.service.start_background()
        self.base_url = f"http://{host}:{port}"

    def tearDown(self) -> None:
        self.service.stop()
        self.temp.cleanup()

    def request(self, method: str, path: str, body: dict | None = None, **headers):
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(self.base_url + path, data=data, method=method)
        if data is not None:
            request.add_header("Content-Type", "application/json")
        for key, value in headers.items():
            request.add_header(key, value)
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, dict(response.headers), response.read()
        except urllib.error.HTTPError as error:
            return error.code, dict(error.headers), error.read()

    def test_health_and_models_do_not_autoload(self) -> None:
        status, _, body = self.request("GET", "/health")
        self.assertEqual(status, 200)
        health = json.loads(body)
        self.assertEqual(health["service"], "drama3")
        self.assertFalse(health["ready"])

        status, _, body = self.request("GET", "/v1/models")
        self.assertEqual(status, 200)
        self.assertEqual(
            [entry["id"] for entry in json.loads(body)["data"]],
            ["drama3-small", "drama3-q4_k", "drama3-q5_k"],
        )
        self.assertFalse(self.counter.exists())

    def test_pcm_and_wav_output_are_44100_mono(self) -> None:
        payload = {"model": "drama3-small", "input": "こんにちは", "voice": "none", "response_format": "pcm"}
        status, headers, body = self.request("POST", "/v1/audio/speech", payload)
        self.assertEqual(status, 200)
        self.assertEqual(headers["X-Sample-Rate"], "44100")
        self.assertEqual(body, b"\x01\x00\x02\x00")
        self.assertEqual(headers["Content-Type"].split(";", 1)[0], "audio/pcm")

        payload["response_format"] = "wav"
        status, headers, body = self.request("POST", "/v1/audio/speech", payload)
        self.assertEqual(status, 200)
        with wave.open(__import__("io").BytesIO(body), "rb") as wav:
            self.assertEqual(wav.getframerate(), 44100)
            self.assertEqual(wav.getnchannels(), 1)
            self.assertEqual(wav.getsampwidth(), 2)
            self.assertEqual(wav.readframes(2), b"\x01\x00\x02\x00")
        self.assertEqual(int(self.counter.read_text()), 1)

    def test_reference_transcript_build_is_cached_and_safe(self) -> None:
        reference = self.root / "reference.wav"
        reference.write_bytes(b"RIFF mock")
        payload = {
            "model": "drama3-small",
            "input": "声",
            "voice": "none",
            "reference_wavs": [{"path": str(reference), "transcript": "こえ"}],
            "response_format": "pcm",
        }
        self.assertEqual(self.request("POST", "/v1/audio/speech", payload)[0], 200)
        self.assertEqual(self.request("POST", "/v1/audio/speech", payload)[0], 200)
        voice_files = list((self.root / "service-data" / "voices").rglob("*.voice.gguf"))
        self.assertEqual(len(voice_files), 1)
        # One worker process and one separate speech voice process.
        self.assertEqual(int(self.counter.read_text()), 2)

        payload["reference_wavs"][0]["transcript"] = "変更"
        self.assertEqual(self.request("POST", "/v1/audio/speech", payload)[0], 200)
        self.assertEqual(len(list((self.root / "service-data" / "voices").rglob("*.voice.gguf"))), 2)

    def test_invalid_reference_and_origin_are_rejected(self) -> None:
        payload = {
            "model": "drama3-small",
            "input": "声",
            "voice": "none",
            "reference_wavs": [{"path": str(self.root / "missing.wav")}],
        }
        status, _, body = self.request("POST", "/v1/audio/speech", payload)
        self.assertEqual(status, 400)
        self.assertIn("path", json.loads(body)["error"]["message"])

        status, _, _ = self.request("GET", "/health", Origin="https://evil.example")
        self.assertEqual(status, 403)

    def test_load_and_cancel(self) -> None:
        status, _, body = self.request("POST", "/v1/load", {"model": "drama3-small"})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["ready"])

        result: dict[str, object] = {}

        def run_speech() -> None:
            result["value"] = self.request(
                "POST",
                "/v1/audio/speech",
                {"model": "drama3-small", "input": "wait", "voice": "none", "response_format": "pcm"},
                **{"X-Drama3-Request-Id": "cancel-me"},
            )

        thread = threading.Thread(target=run_speech)
        thread.start()
        time.sleep(0.15)
        status, _, _ = self.request("POST", "/v1/cancel", {"id": "cancel-me"})
        self.assertEqual(status, 202)
        thread.join(timeout=3)
        self.assertEqual(result["value"][0], 499)


if __name__ == "__main__":
    unittest.main()
