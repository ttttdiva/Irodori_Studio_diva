"""Security lower bounds for managed-backend `uv sync` (fixtures only; nothing is launched)."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

STUDIO_ROOT = Path(__file__).resolve().parents[1]
if str(STUDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDIO_ROOT))

from studio_backend import (  # noqa: E402
    backend_manager,  # noqa: E402
    managed_runtime,  # noqa: E402
)
from studio_backend.backend_manager import BackendManager  # noqa: E402
from studio_backend.studio_config import load_config, save_config  # noqa: E402

FLOORS = ["--upgrade-package", "certifi>=2026.10.19", "--upgrade-package", "Brotli>=1.2.1"]
try:
    from packaging.requirements import Requirement
    from packaging.specifiers import SpecifierSet
    from packaging.version import Version
except ImportError:  # packaging is only a test aid
    Requirement = None

UV = "uv-fixture"
REV_OLD = "a" * 40
REV_NEW = "b" * 40


class _Recorder:
    def __init__(self, fail_sync_calls: set[int] | None = None) -> None:
        self.commands: list[list[str]] = []
        self.environments: list[dict[str, str] | None] = []
        self.fail_sync_calls = fail_sync_calls or set()
        self._sync_count = 0

    def __call__(self, command, *, cwd=None, timeout=3600.0, env=None):
        self.commands.append(list(command))
        self.environments.append(env)
        if command[:2] == [UV, "sync"]:
            self._sync_count += 1
            if self._sync_count in self.fail_sync_calls:
                raise subprocess.CalledProcessError(2, command, stderr="No solution found")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    @property
    def syncs(self) -> list[list[str]]:
        return [c for c in self.commands if c[:2] == [UV, "sync"]]


class ManagedSecurityFloorTests(unittest.TestCase):
    def _manager(self, tmp: str, backend: str = "cu128") -> BackendManager:
        studio_root = Path(tmp) / "studio"
        studio_root.mkdir()
        managed = Path(tmp) / "managed"
        for python in (managed / ".venv" / "Scripts" / "python.exe", managed / ".venv" / "bin" / "python"):
            python.parent.mkdir(parents=True)
            python.write_text("")
        (managed / ".git").mkdir()
        save_config(studio_root, {"backendMode": "managed", "torchBackend": backend})
        with patch.object(backend_manager, "managed_backend_root", return_value=managed):
            return BackendManager(studio_root, bootstrap_only=True)

    def _run_with(self, manager, recorder, revisions, action):
        tools = {
            "git": {"available": True, "path": "git-fixture"},
            "uv": {"available": True, "path": UV},
        }
        revs = iter(revisions)
        state: dict[str, str | None] = {"revision": None}

        def fake_revision(_root):
            if state["revision"]:
                return state["revision"]
            state["revision"] = next(revs, REV_NEW)
            return state["revision"]

        def run(command, *, cwd=None, timeout=3600.0, env=None):
            if command and command[0] == "git-fixture" and len(command) > 2 and command[1] == "checkout":
                state["revision"] = command[2]
            return recorder(command, cwd=cwd, timeout=timeout, env=env)

        patches = (
            patch.object(backend_manager, "_run", run),
            patch.object(managed_runtime, "studio_app_data_root", return_value=manager.studio_root / "appdata"),
            patch.object(backend_manager, "environment_tools", return_value=tools),
            patch.object(
                backend_manager,
                "_find_executable",
                side_effect=lambda name: {"git": "git-fixture", "uv": UV}.get(name),
            ),
            patch.object(backend_manager, "supported_torch_backends", return_value=["cpu", "cu128"]),
            patch.object(backend_manager, "is_irodori_root", return_value=True),
            patch.object(backend_manager, "_git_revision", side_effect=fake_revision),
            patch.object(backend_manager, "_resolve_update_revision", return_value=REV_NEW),
        )
        for item in patches:
            item.start()
        try:
            return action()
        finally:
            for item in reversed(patches):
                item.stop()

    def test_helper_appends_floors_after_existing_argv(self) -> None:
        self.assertEqual(
            backend_manager._managed_uv_sync_command(UV, "cpu"),
            [UV, "sync", "--extra", "cpu", *FLOORS],
        )

    def test_uv_sync_refuses_legacy_venv_resolving_outside_checkout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager(tmp)
            environment = manager.managed_root / ".venv"
            escaped_target = Path(tmp) / "appdata" / "managed-runtimes" / "candidate"
            original_resolve = type(manager.managed_root).resolve

            def resolve_with_venv_escape(path, strict=False):
                if path == environment:
                    return escaped_target
                return original_resolve(path, strict=strict)

            with (
                patch.object(type(manager.managed_root), "resolve", autospec=True, side_effect=resolve_with_venv_escape),
                patch.object(backend_manager, "_run") as run,
            ):
                with self.assertRaisesRegex(RuntimeError, "resolves outside the checkout"):
                    backend_manager._run_managed_uv_sync(UV, manager.managed_root, "cu128")
            run.assert_not_called()

    def test_sync_verification_treats_legacy_venv_escape_as_failed_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager(tmp)
            with (
                patch.object(backend_manager, "_git_revision", return_value=REV_OLD),
                patch.object(backend_manager, "_find_executable", return_value=UV),
                patch.object(
                    backend_manager,
                    "_managed_legacy_venv_path",
                    side_effect=RuntimeError("legacy .venv resolves outside checkout"),
                ),
            ):
                self.assertFalse(
                    backend_manager._sync_and_verify_managed_runtime(
                        manager.managed_root,
                        "cu128",
                        REV_OLD,
                    )
                )

    def test_install_preflights_legacy_venv_escape_before_checkout_or_sync(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager(tmp)
            recorder = _Recorder()
            with (
                patch.object(backend_manager, "_managed_legacy_venv_path", side_effect=RuntimeError("escaped .venv")),
                patch.object(backend_manager, "environment_tools", return_value={
                    "git": {"available": True, "path": "git-fixture"},
                    "uv": {"available": True, "path": UV},
                }),
                patch.object(backend_manager, "_run", recorder),
            ):
                with self.assertRaisesRegex(RuntimeError, "escaped .venv"):
                    self._run_with(manager, recorder, [REV_OLD], lambda: manager.install(torch_backend="cu128"))
            self.assertEqual(recorder.commands, [])

    def test_install_sync_argv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager(tmp, "cpu")
            rec = _Recorder()
            self._run_with(manager, rec, [REV_OLD], lambda: manager.install(torch_backend="cpu"))
            self.assertEqual(
                rec.syncs,
                [[UV, "sync", "--project", str(manager.managed_root.resolve()), "--extra", "cpu", *FLOORS]],
            )
            sync_environment = next(
                env for command, env in zip(rec.commands, rec.environments, strict=True) if command[:2] == [UV, "sync"]
            )
            self.assertEqual(
                sync_environment["UV_PROJECT_ENVIRONMENT"],
                str((manager.managed_root / ".venv").resolve()),
            )

    def test_update_delegates_to_install_with_floors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager(tmp)
            rec = _Recorder()
            original = BackendManager._install_unlocked
            calls: list[dict[str, str | None]] = []

            def spy(instance, **kwargs):
                calls.append(kwargs)
                return original(instance, **kwargs)

            with patch.object(BackendManager, "_install_unlocked", spy):
                self._run_with(
                    manager, rec, [REV_OLD], lambda: manager.update(target_revision=REV_NEW, inline=True)
                )
            self.assertEqual(calls[0]["checkout_revision"], REV_NEW)
            self.assertEqual(
                rec.syncs,
                [[UV, "sync", "--project", str(manager.managed_root.resolve()), "--extra", "cu128", *FLOORS]],
            )

    def test_update_failure_rollback_sync_keeps_floors_and_reraises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager(tmp)
            rec = _Recorder(fail_sync_calls={1})
            with self.assertRaises(RuntimeError) as ctx:
                self._run_with(
                    manager, rec, [REV_OLD], lambda: manager.update(target_revision=REV_NEW, inline=True)
                )
            self.assertIn("No solution found", str(ctx.exception))
            self.assertEqual(len(rec.syncs), 2)  # first attempt + rollback re-sync
            for sync in rec.syncs:
                self.assertEqual(
                    sync,
                    [UV, "sync", "--project", str(manager.managed_root.resolve()), "--extra", "cu128", *FLOORS],
                )

    def test_failed_profile_change_rolls_back_using_previous_configured_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager(tmp, "cu128")
            rec = _Recorder(fail_sync_calls={1})
            with self.assertRaises(RuntimeError) as ctx:
                self._run_with(
                    manager,
                    rec,
                    [REV_OLD],
                    lambda: manager.install(torch_backend="cpu"),
                )
            self.assertTrue(getattr(ctx.exception, "rollback_succeeded", False))
            self.assertEqual(len(rec.syncs), 2)
            profiles = [command[command.index("--extra") + 1] for command in rec.syncs]
            self.assertEqual(profiles, ["cpu", "cu128"])
            self.assertEqual(load_config(manager.studio_root)["torchBackend"], "cu128")

    def test_constraint_conflict_is_not_success_and_no_escape_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager(tmp)
            rec = _Recorder(fail_sync_calls={1})
            with self.assertRaises(RuntimeError):
                self._run_with(manager, rec, [REV_OLD], lambda: manager.install(torch_backend="cu128"))
            forbidden = {"--override", "--no-sources", "--upgrade", "--no-config", "--frozen", "--offline"}
            for command in rec.commands:
                self.assertFalse(forbidden & set(command))
            self.assertEqual(len(rec.syncs), 2)  # one failed attempt plus one exact-profile rollback sync

    def test_rollback_environment_sync_argv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager = self._manager(tmp)
            rec = _Recorder()
            ok = self._run_with(
                manager,
                rec,
                [REV_OLD],
                lambda: backend_manager._rollback_managed_environment(
                    manager.studio_root, manager.managed_root, REV_OLD, torch_backend="cpu"
                ),
            )
            self.assertTrue(ok)
            self.assertEqual(
                rec.syncs,
                [[UV, "sync", "--project", str(manager.managed_root.resolve()), "--extra", "cpu", *FLOORS]],
            )

    def test_powershell_literals_match_python_constants(self) -> None:
        text = (STUDIO_ROOT / "start-studio.ps1").read_text(encoding="utf-8")
        match = re.search(r"function Get-ManagedSecurityUpgradeArguments \{\s*return @\(([^)]*)\)", text)
        self.assertIsNotNone(match)
        self.assertEqual(re.findall(r'"([^"]+)"', match.group(1)), FLOORS)
        self.assertEqual(list(backend_manager.MANAGED_UV_SECURITY_FLOORS), FLOORS[1::2])

    def test_powershell_floors_only_on_guarded_backend_sync(self) -> None:
        text = (STUDIO_ROOT / "start-studio.ps1").read_text(encoding="utf-8")
        self.assertEqual(text.count("Get-ManagedSecurityUpgradeArguments"), 2)  # definition + one call
        self.assertIn('@("sync", "--project", $resolvedIrodoriPath, "--extra", $TorchBackend)', text)
        self.assertIn("if (Test-ManagedBackendSyncTarget $config $resolvedIrodoriPath", text)
        self.assertIn('Invoke-Checked "uv" $irodoriSyncArguments $resolvedIrodoriPath', text)
        self.assertEqual(text.count("Invoke-IrodoriStudioPythonSetup -RepositoryRoot $studioRoot"), 1)
        self.assertEqual(text.count("$studioBootstrapPython = Ensure-StudioBootstrapPython"), 1)
        self.assertEqual(text.count("$studioPython = Ensure-StudioBootstrapPython"), 1)
        self.assertNotIn('Join-Path $studioRoot ".venv\\Scripts\\python.exe"', text)
        self.assertIn('$irodoriPython = Join-Path $resolvedIrodoriPath ".venv\\Scripts\\python.exe"', text)


@unittest.skipIf(Requirement is None, "packaging is not installed")
class DeclaredSpecifierFixtureTests(unittest.TestCase):
    """Declared-specifier contract only; this does NOT run or prove uv's resolver."""

    CANDIDATES = {
        "certifi": ["2026.1.4", "2026.10.18", "2026.10.19", "2026.10.23", "2027.1.1"],
        "Brotli": ["1.1.0", "1.2.0", "1.2.1", "1.3.0"],
    }

    def _floor(self, name: str) -> Requirement:
        for text in backend_manager.MANAGED_UV_SECURITY_FLOORS:
            requirement = Requirement(text)
            if requirement.name == name:
                return requirement
        raise AssertionError(name)

    def _allowed(self, name: str, *manifest: str) -> list[str]:
        spec = self._floor(name).specifier & SpecifierSet(",".join(manifest))
        return [v for v in self.CANDIDATES[name] if Version(v) in spec]

    def test_floors_are_lower_bounds_not_fixed_pins(self) -> None:
        for text in backend_manager.MANAGED_UV_SECURITY_FLOORS:
            operators = {s.operator for s in Requirement(text).specifier}
            self.assertEqual(operators, {">="}, text)

    def test_future_compatible_versions_satisfy_floors(self) -> None:
        self.assertIn("2027.1.1", self._allowed("certifi"))
        self.assertIn("1.3.0", self._allowed("Brotli"))
        self.assertNotIn("2026.10.18", self._allowed("certifi"))
        self.assertNotIn("1.2.0", self._allowed("Brotli"))

    def test_empty_intersection_with_manifest_upper_bound_means_no_candidate(self) -> None:
        self.assertEqual(self._allowed("certifi", "<2026.10.19"), [])
        self.assertEqual(self._allowed("Brotli", "<1.2.1"), [])

    def test_unchanged_upper_bound_still_allows_original_future_version(self) -> None:
        self.assertEqual(self._allowed("certifi", "<2028"), self._allowed("certifi"))
        self.assertIn("2027.1.1", self._allowed("certifi", "<2028"))
        self.assertIn("1.3.0", self._allowed("Brotli", "<2.0"))


class PowerShellHelperFixtureTests(unittest.TestCase):
    """Runs the two start-studio.ps1 helpers (AST-extracted; the script itself never executes)."""

    SCRIPT = STUDIO_ROOT / "start-studio.ps1"
    FIXTURE = STUDIO_ROOT / "tests" / "fixtures" / "managed_sync_target_fixture.ps1"

    def _pwsh(self) -> str:
        if sys.platform != "win32":
            self.skipTest("fixture uses Windows path semantics")
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("pwsh is not available")
        return pwsh

    def _run(self, script: Path) -> subprocess.CompletedProcess:
        return subprocess.run(
            [self._pwsh(), "-NoProfile", "-NonInteractive", "-File", str(self.FIXTURE), str(script)],
            capture_output=True,
            text=True,
            timeout=120,
        )

    def test_four_entry_points_only_managed_target_gets_floors(self) -> None:
        result = self._run(self.SCRIPT)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Cases=9 Failures=0", result.stdout)

    def test_parse_error_and_missing_helper_are_nonzero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            broken = Path(tmp) / "broken.ps1"
            broken.write_text("function Get-ManagedSecurityUpgradeArguments { @(", encoding="utf-8")
            self.assertEqual(self._run(broken).returncode, 2)
            missing = Path(tmp) / "missing.ps1"
            missing.write_text("function Unrelated { 1 }\n", encoding="utf-8")
            self.assertEqual(self._run(missing).returncode, 3)

    def test_fixture_mismatch_is_nonzero(self) -> None:
        text = self.SCRIPT.read_text(encoding="utf-8")
        guard = '[string]$Config.backendMode -ne "managed"'
        self.assertIn(guard, text)
        with tempfile.TemporaryDirectory() as tmp:
            changed = Path(tmp) / "changed.ps1"
            changed.write_text(text.replace("Brotli>=1.2.1", "Brotli>=1.2.0"), encoding="utf-8")
            self.assertEqual(self._run(changed).returncode, 4)
            loose = Path(tmp) / "loose.ps1"
            loose.write_text(text.replace(guard, '[string]$Config.backendMode -ne "other"'), encoding="utf-8")
            self.assertEqual(self._run(loose).returncode, 5)


if __name__ == "__main__":
    unittest.main()
