"""Bounded allow-list and copy-function regression for Windows release packaging."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

STUDIO_ROOT = Path(__file__).resolve().parents[1]
CHECK_SCRIPT = STUDIO_ROOT / "tests" / "fixtures" / "release_packaging_copy_check.ps1"
BUILDER_SCRIPT = STUDIO_ROOT / "build-release.ps1"


class ReleasePackagingTests(unittest.TestCase):
    def setUp(self) -> None:
        if sys.platform != "win32":
            self.skipTest("Windows release packaging fixture")

    def test_python_runtime_helper_is_copied_by_the_exact_allow_list(self) -> None:
        shells = [shutil.which("powershell.exe"), shutil.which("pwsh.exe")]
        missing = [name for name, path in zip(("powershell.exe", "pwsh.exe"), shells) if path is None]
        self.assertFalse(missing, f"Missing required PowerShell hosts: {missing}")

        for shell in shells:
            with self.subTest(shell=shell), tempfile.TemporaryDirectory(prefix="irodori release fixture ") as temp:
                result = subprocess.run(
                    [
                        str(shell),
                        "-NoProfile",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-File",
                        str(CHECK_SCRIPT),
                        "-BuilderPath",
                        str(BUILDER_SCRIPT),
                        "-Workspace",
                        temp,
                    ],
                    cwd=str(STUDIO_ROOT),
                    env=os.environ.copy(),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=60,
                )
                self.assertEqual(result.returncode, 0, f"{shell}\n{result.stdout}\n{result.stderr}")
                self.assertIn("Bounded release copy fixture passed", result.stdout)

    def test_managed_runtime_manifest_is_in_portable_tree_and_readme_doc_link_is_rewritten(self) -> None:
        builder = BUILDER_SCRIPT.read_text(encoding="utf-8")
        directories = builder.split("$releaseDirectories = @(", 1)[1].split(")", 1)[0]
        online_docs = builder.split("$onlineDocuments = @(", 1)[1].split(")", 1)[0]
        self.assertIn('"studio_backend"', directories)
        self.assertIn('"docs/MANAGED_PYTHON_MIGRATION.md"', online_docs)
        readme = (STUDIO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("](docs/MANAGED_PYTHON_MIGRATION.md)", readme)

    def test_drama3_service_source_is_allowlisted_without_runtime_or_model_payloads(self) -> None:
        builder = BUILDER_SCRIPT.read_text(encoding="utf-8")
        self.assertIn("Copy-Drama3ServiceAssets", builder)
        self.assertIn('"tools\\drama3"', builder)
        self.assertIn('"start-service.ps1"', builder)
        self.assertNotIn('".gguf"', builder)
        self.assertNotIn('".dll"', builder)
        self.assertNotIn('".exe"', builder)


if __name__ == "__main__":
    unittest.main()
