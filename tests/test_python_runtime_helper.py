"""Helper-only compatibility checks for the repo-owned bootstrap Python runtime."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

STUDIO_ROOT = Path(__file__).resolve().parents[1]
CHECK_SCRIPT = STUDIO_ROOT / "tests" / "fixtures" / "python_runtime_helper_checks.ps1"
MANAGED_CHECK_SCRIPT = STUDIO_ROOT / "tests" / "fixtures" / "managed_runtime_helper_checks.ps1"
HELPER_SCRIPT = STUDIO_ROOT / "scripts" / "python-runtime.ps1"


class PythonRuntimeHelperTests(unittest.TestCase):
    def setUp(self) -> None:
        if sys.platform != "win32":
            self.skipTest("Windows PowerShell compatibility test")

    def test_helper_contract_in_windows_powershell_51_and_pwsh_7(self) -> None:
        shells = [shutil.which("powershell.exe"), shutil.which("pwsh.exe")]
        missing = [name for name, path in zip(("powershell.exe", "pwsh.exe"), shells) if path is None]
        self.assertFalse(missing, f"Missing required PowerShell hosts: {missing}")

        for shell in shells:
            with self.subTest(shell=shell), tempfile.TemporaryDirectory(prefix="irodori runtime helper ") as temp:
                env = os.environ.copy()
                env["PYTHON_RUNTIME_TEST_WORKSPACE"] = temp
                env["PYTHON_RUNTIME_TEST_HELPER"] = str(HELPER_SCRIPT)
                env.pop("UV_PYTHON_CPYTHON_BUILD", None)
                result = subprocess.run(
                    [
                        str(shell),
                        "-NoProfile",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-File",
                        str(CHECK_SCRIPT),
                    ],
                    cwd=str(STUDIO_ROOT),
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=120,
                )
                self.assertEqual(result.returncode, 0, f"{shell}\n{result.stdout}\n{result.stderr}")
                self.assertIn("Helper-only checks passed", result.stdout)

    def test_managed_runtime_selector_in_windows_powershell_51_and_pwsh_7(self) -> None:
        shells = [shutil.which("powershell.exe"), shutil.which("pwsh.exe")]
        missing = [name for name, path in zip(("powershell.exe", "pwsh.exe"), shells) if path is None]
        self.assertFalse(missing, f"Missing required PowerShell hosts: {missing}")

        for shell in shells:
            with self.subTest(shell=shell), tempfile.TemporaryDirectory(prefix="irodori managed selector ") as temp:
                env = os.environ.copy()
                env["MANAGED_RUNTIME_TEST_WORKSPACE"] = temp
                env["MANAGED_RUNTIME_TEST_HELPER"] = str(HELPER_SCRIPT)
                env["MANAGED_RUNTIME_TEST_MANIFEST"] = str(STUDIO_ROOT / "studio_backend" / "managed_runtime_artifacts.json")
                result = subprocess.run(
                    [
                        str(shell),
                        "-NoProfile",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-File",
                        str(MANAGED_CHECK_SCRIPT),
                    ],
                    cwd=str(STUDIO_ROOT),
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=120,
                )
                self.assertEqual(result.returncode, 0, f"{shell}\n{result.stdout}\n{result.stderr}")
                self.assertIn("Managed runtime selector fixture passed", result.stdout)


if __name__ == "__main__":
    unittest.main()
