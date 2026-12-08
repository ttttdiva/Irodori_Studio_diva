"""Tests for Windows torch backend enforcement in start-studio.ps1."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

STUDIO_ROOT = Path(__file__).resolve().parents[1]


def _prepare_studio_root(parent: Path) -> Path:
    studio_root = parent / "studio"
    studio_root.mkdir()
    shutil.copy(STUDIO_ROOT / "start-studio.ps1", studio_root / "start-studio.ps1")
    runtime_scripts = studio_root / "scripts"
    runtime_scripts.mkdir()
    # This fixture tests startup configuration and deliberately has no installed repo runtime.
    (runtime_scripts / "python-runtime.ps1").write_text(
        "[CmdletBinding()]\n"
        "param([ValidateSet('Module','Setup','Inspect','Run')][string]$Action = 'Inspect')\n"
        "function Invoke-IrodoriStudioPythonSetup {\n"
        "    param([string]$RepositoryRoot)\n"
        "    return [pscustomobject]@{ EnvironmentPython = (Join-Path $RepositoryRoot '.runtime\\venvs\\studio-py31317\\Scripts\\python.exe') }\n"
        "}\n",
        encoding="utf-8",
    )
    client_dir = studio_root / "dist" / "client"
    client_dir.mkdir(parents=True)
    (client_dir / "index.html").write_text("<!doctype html><html></html>", encoding="utf-8")
    return studio_root


def _create_fake_irodori(root: Path, *, with_python: bool = False, python_prints: str | None = None) -> Path:
    irodori = root / "Irodori-TTS"
    irodori.mkdir()
    (irodori / "pyproject.toml").write_text("name='x'", encoding="utf-8")
    (irodori / "irodori_tts").mkdir()
    (irodori / "irodori_tts" / "inference_runtime.py").write_text("", encoding="utf-8")
    if with_python and python_prints is not None:
        scripts = irodori / ".venv" / "Scripts"
        scripts.mkdir(parents=True)
        _create_fake_python_exe(scripts / "python.exe", python_prints)
    return irodori


def _create_fake_python_exe(target: Path, backend: str) -> None:
    source_file = target.with_suffix(".cs")
    source_file.write_text(
        f"""
using System;
public class FakePython {{
    public static int Main(string[] args) {{
        for (int i = 0; i < args.Length; i++) {{
            if (args[i] == "-c") {{
                Console.WriteLine("{backend}");
                return 0;
            }}
        }}
        return 1;
    }}
}}
""",
        encoding="utf-8",
    )
    subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            f"Add-Type -TypeDefinition (Get-Content -Raw -LiteralPath '{source_file}') -OutputAssembly '{target}'",
        ],
        check=True,
        capture_output=True,
        text=True,
    )


def _write_studio_config(studio_root: Path, irodori_path: Path, torch_backend: str) -> None:
    config_dir = studio_root / ".studio"
    config_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "schemaVersion": 2,
        "backendMode": "external",
        "irodoriTtsPath": str(irodori_path.resolve()),
        "torchBackend": torch_backend,
        "modelSelection": {
            "source": "huggingface",
            "repoId": "Aratako/Irodori-TTS-v4.1-Small",
            "resolvedCheckpoint": None,
            "revision": None,
        },
    }
    (config_dir / "config.json").write_text(json.dumps(payload), encoding="utf-8")


def _run_start_studio_setup_only(
    studio_root: Path, *extra_args: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(studio_root / "start-studio.ps1"),
            "-SetupOnly",
            *extra_args,
        ],
        cwd=str(studio_root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


class StartStudioTorchBackendTests(unittest.TestCase):
    def setUp(self) -> None:
        if sys.platform != "win32":
            self.skipTest("Windows-only test")

    def test_rejects_persisted_rocm_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = _prepare_studio_root(Path(tmp))
            irodori = _create_fake_irodori(Path(tmp))
            _write_studio_config(studio_root, irodori, "rocm")

            result = _run_start_studio_setup_only(studio_root)
            self.assertNotEqual(result.returncode, 0)
            combined = f"{result.stdout}\n{result.stderr}"
            self.assertIn("rocm", combined.lower())

    def test_rejects_detected_rocm_environment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = _prepare_studio_root(Path(tmp))
            irodori = _create_fake_irodori(Path(tmp), with_python=True, python_prints="rocm")
            _write_studio_config(studio_root, irodori, "cpu")

            result = _run_start_studio_setup_only(studio_root)
            self.assertNotEqual(result.returncode, 0)
            combined = f"{result.stdout}\n{result.stderr}"
            self.assertIn("rocm", combined.lower())

    def test_rewrites_studio_config_without_utf8_bom(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = _prepare_studio_root(Path(tmp))
            (studio_root / "pyproject.toml").write_text(
                '[project]\nname = "test-studio"\nversion = "0.0.0"\nrequires-python = ">=3.10"\n',
                encoding="utf-8",
            )
            config_dir = studio_root / ".studio"
            config_dir.mkdir()
            config_path = config_dir / "config.json"
            config_path.write_text(
                '{"backendMode":"external","torchBackend":"cu128"}',
                encoding="utf-8-sig",
            )
            self.assertTrue(config_path.read_bytes().startswith(b"\xef\xbb\xbf"))

            result = _run_start_studio_setup_only(studio_root, "-TorchBackend", "cpu")
            self.assertEqual(result.returncode, 0, f"{result.stdout}\n{result.stderr}")

            raw = config_path.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
            payload = json.loads(raw.decode("utf-8"))
            self.assertEqual(payload["backendMode"], "external")
            self.assertEqual(payload["torchBackend"], "cpu")

    def test_preserves_japanese_config_from_utf8_without_bom(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            studio_root = _prepare_studio_root(Path(tmp))
            (studio_root / "pyproject.toml").write_text(
                '[project]\nname = "test-studio"\nversion = "0.0.0"\nrequires-python = ">=3.10"\n',
                encoding="utf-8",
            )
            config_dir = studio_root / ".studio"
            config_dir.mkdir()
            config_path = config_dir / "config.json"
            config_path.write_text(
                json.dumps(
                    {
                        "backendMode": "external",
                        "torchBackend": "cu128",
                        "huggingFaceHomePath": "C:/モデル/彩り",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            self.assertFalse(config_path.read_bytes().startswith(b"\xef\xbb\xbf"))

            result = _run_start_studio_setup_only(studio_root, "-TorchBackend", "cpu")
            self.assertEqual(result.returncode, 0, f"{result.stdout}\n{result.stderr}")

            raw = config_path.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
            payload = json.loads(raw.decode("utf-8"))
            self.assertEqual(payload["huggingFaceHomePath"], "C:/モデル/彩り")
            self.assertEqual(payload["torchBackend"], "cpu")


if __name__ == "__main__":
    unittest.main()
