"""Contract tests for the native WebView2 Windows launcher.

The UI itself is intentionally not automated here. The tests exercise the
argument plan and backend process lifecycle through a tiny .NET harness, while
the project/build assertions protect the release contract.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import textwrap
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
LAUNCHER_DIRECTORY = REPOSITORY_ROOT / "tools" / "windows-launcher"
LAUNCHER_PROJECT = LAUNCHER_DIRECTORY / "IrodoriStudio.Launcher.csproj"
SERVER_SOURCE = REPOSITORY_ROOT / "server.py"
BOOTSTRAP_SOURCE = REPOSITORY_ROOT / "studio_backend" / "bootstrap_app.py"
POWERSHELL_LAUNCHER_SOURCE = REPOSITORY_ROOT / "start-studio.ps1"


def _run(
    command: list[str],
    *,
    cwd: Path,
    env: dict[str, str] | None = None,
    timeout: float = 120,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def test_project_is_native_winforms_webview2_app() -> None:
    root = ET.parse(LAUNCHER_PROJECT).getroot()
    properties = {
        child.tag.rsplit("}", 1)[-1]: child.text
        for group in root.findall("PropertyGroup")
        for child in group
    }
    references = {
        child.attrib.get("Include"): child.attrib.get("Version")
        for group in root.findall("ItemGroup")
        for child in group.findall("PackageReference")
    }

    assert properties["TargetFramework"] == "net8.0-windows"
    assert properties["OutputType"] == "WinExe"
    assert properties["UseWindowsForms"] == "true"
    assert references["Microsoft.Web.WebView2"] == "1.0.4129.50"
    for source in (
        "LauncherOptions.cs",
        "LauncherInstanceGuard.cs",
        "StudioPortSelector.cs",
        "StudioBackendProcess.cs",
        "StudioMainForm.cs",
    ):
        assert (LAUNCHER_DIRECTORY / source).is_file()


def test_native_shell_contract_is_not_a_browser_launcher() -> None:
    program = (LAUNCHER_DIRECTORY / "Program.cs").read_text(encoding="utf-8")
    backend = (LAUNCHER_DIRECTORY / "StudioBackendProcess.cs").read_text(encoding="utf-8")
    form = (LAUNCHER_DIRECTORY / "StudioMainForm.cs").read_text(encoding="utf-8")

    assert "StudioMainForm" in program
    assert "-NoOpen" in (LAUNCHER_DIRECTORY / "LauncherOptions.cs").read_text(encoding="utf-8")
    assert "Kill(entireProcessTree: true)" in backend
    assert "WaitUntilListeningAsync" in backend
    assert "/api/health" in backend
    assert '"irodori-studio"' in backend
    assert '"ready"' in backend
    assert "StudioPortSelector.ResolveForLaunch" in program
    assert "LOCALAPPDATA" not in backend
    assert 'Path.Combine(Path.GetFullPath(workingDirectory), "logs")' in backend
    assert "EnsureCoreWebView2Async" in form
    assert "127.0.0.1" in form
    assert "uri.Port != _options.Port" in form
    assert 'uri.Scheme is not "http"' in form
    assert "IsStudioOrigin" in form
    assert '"blob:"' in form
    assert "CoreWebView2PermissionState.Deny" in form
    assert "CoreWebView2PermissionState.Allow" not in form
    assert "localhost" not in form
    assert "UseShellExecute = true" in form
    assert "SetupOnly" in form


def test_health_readiness_contract_covers_voicevox_startup_modes() -> None:
    server = SERVER_SOURCE.read_text(encoding="utf-8")
    bootstrap = BOOTSTRAP_SOURCE.read_text(encoding="utf-8")
    assert '"ready": bool(voicevox_runtime.get("ready"))' in server
    assert 'ready=not args.voicevox_api' in server
    assert "_watch_voicevox_startup" in server
    assert 'getattr(server, "started"' in server
    assert '"ready": True' in bootstrap


def test_managed_candidate_launcher_is_read_only_and_metadata_only() -> None:
    launcher = POWERSHELL_LAUNCHER_SOURCE.read_text(encoding="utf-8")
    metadata_probe = launcher.split("function Test-StudioPythonDistributions", 1)[1].split(
        "function Test-HasPendingBackendOperation", 1
    )[0]
    assert "from importlib.metadata import PackageNotFoundError, version" in metadata_probe
    assert "version(distribution)" in metadata_probe
    assert "-I -B -c $probe" in metadata_probe
    assert "import fastapi" not in metadata_probe
    assert "import faster_whisper" not in metadata_probe
    assert "import torch" not in metadata_probe

    candidate_flow = launcher.split("$managedCandidateActive =", 1)[1].split(
        "if ($ForceSync -or -not $backendMatches)", 1
    )[0]
    assert "if ($managedCandidateActive)" in candidate_flow
    assert "if ($ForceSync)" in candidate_flow
    assert candidate_flow.index('throw "The active staged managed Python candidate is immutable;') < candidate_flow.index(
        "Write-StudioConfig"
    )
    assert "Write-StudioConfig" in candidate_flow  # guarded by !candidate
    assert "if (-not $managedCandidateActive)" in candidate_flow
    assert "if ($managedCandidateActive) {\n        $backendMatches = $true" in candidate_flow
    candidate_selection = candidate_flow.split("if ($managedCandidateActive) {", 1)[1].split(
        "elseif (", 1
    )[0]
    assert "Get-IrodoriTorchBackend" not in candidate_selection

    distribution_flow = launcher.split("if ($managedCandidateActive) {\n        if (-not (Test-StudioPythonDistributions", 1)[1].split(
        "    $studioPython = $irodoriPython", 1
    )[0]
    candidate_distribution_flow = distribution_flow.split("\n    else {", 1)[0]
    assert "if (-not (Test-StudioPythonDistributions $irodoriPython))" in launcher
    assert "Invoke-Checked \"uv\"" not in candidate_distribution_flow
    assert "Set-Content -LiteralPath $studioPythonMarkerPath" not in candidate_distribution_flow
    assert "import fastapi, faster_whisper" not in candidate_distribution_flow
    assert "import fastapi, faster_whisper" in distribution_flow  # legacy-only else branch

    assert (
        'if ($NoVoicevoxApi) {\n'
        '        Write-Host "[studio] Starting the Studio API and Irodori runtime (VOICEVOX compatibility API disabled)"'
    ) in launcher


def test_packaged_drama3_service_path_is_opt_in_and_environment_overridable() -> None:
    launcher = POWERSHELL_LAUNCHER_SOURCE.read_text(encoding="utf-8")
    assert "Set-PackagedDrama3ServiceEnvironment" in launcher
    assert 'tools\\drama3\\start-service.ps1' in launcher
    assert "$env:IRODORI_DRAMA3_SERVICE" in launcher
    assert "not start Drama3" in launcher
    assert "if (-not [string]::IsNullOrWhiteSpace($env:IRODORI_DRAMA3_SERVICE)) { return }" in launcher


@pytest.fixture(scope="module")
def launcher_binary(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if sys.platform != "win32":
        pytest.skip("The launcher contract is Windows-only.")
    if shutil.which("dotnet") is None:
        pytest.skip("dotnet SDK is required to build the launcher contract fixture.")

    root = tmp_path_factory.mktemp("windows-launcher")
    output = root / "publish"
    intermediate = root / "obj"
    result = _run(
        [
            "dotnet",
            "publish",
            str(LAUNCHER_PROJECT),
            "--configuration",
            "Release",
            "--runtime",
            "win-x64",
            "--self-contained",
            "true",
            "--output",
            str(output),
            f"/p:BaseIntermediateOutputPath={intermediate}{os.sep}",
            "/p:LauncherVersion=9.8.7-test",
        ],
        cwd=REPOSITORY_ROOT,
        timeout=240,
    )
    assert result.returncode == 0, f"dotnet publish failed:\n{result.stdout}\n{result.stderr}"
    launcher = output / "IrodoriStudio.exe"
    assert launcher.is_file()
    return launcher


@pytest.fixture(scope="module")
def harness_project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Build a small process-only harness against the launcher classes."""

    if sys.platform != "win32":
        pytest.skip("The launcher lifecycle is Windows-only.")
    root = tmp_path_factory.mktemp("launcher-harness")
    (root / "Harness.csproj").write_text(
        textwrap.dedent(
            f"""
            <Project Sdk="Microsoft.NET.Sdk">
              <PropertyGroup>
                <OutputType>Exe</OutputType>
                <TargetFramework>net8.0-windows</TargetFramework>
                <EnableWindowsTargeting>true</EnableWindowsTargeting>
                <UseWindowsForms>true</UseWindowsForms>
                <ImplicitUsings>enable</ImplicitUsings>
                <Nullable>enable</Nullable>
              </PropertyGroup>
              <ItemGroup>
                <Compile Include="{LAUNCHER_DIRECTORY / 'LauncherOptions.cs'}" Link="LauncherOptions.cs" />
                <Compile Include="{LAUNCHER_DIRECTORY / 'LauncherInstanceGuard.cs'}" Link="LauncherInstanceGuard.cs" />
                <Compile Include="{LAUNCHER_DIRECTORY / 'StudioPortSelector.cs'}" Link="StudioPortSelector.cs" />
                <Compile Include="{LAUNCHER_DIRECTORY / 'StudioBackendProcess.cs'}" Link="StudioBackendProcess.cs" />
              </ItemGroup>
            </Project>
            """
        ).strip(),
        encoding="utf-8",
    )
    (root / "Program.cs").write_text(
        textwrap.dedent(
            """
            using System.Text.Json;
            using IrodoriStudio.Launcher;

            if (args.Length == 0) return 2;
            if (args[0] == "plan")
            {
                try
                {
                    var plan = LauncherOptions.Parse(args.Skip(1));
                    Console.WriteLine(JsonSerializer.Serialize(new {
                        raw = plan.RawArguments,
                        forwarded = plan.ForwardedArguments,
                        port = plan.Port,
                        setupOnly = plan.SetupOnly,
                        usesWebView = plan.UsesWebView,
                    }));
                    return 0;
                }
                catch (ArgumentException error)
                {
                    Console.WriteLine($"argument-error|{error.Message}");
                    return 19;
                }
            }

            if (args[0] == "instance")
            {
                var first = LauncherInstanceGuard.TryAcquire(args[1], 8765, out var firstGuard);
                var second = LauncherInstanceGuard.TryAcquire(args[1], 8765, out var secondGuard);
                firstGuard?.Dispose();
                var third = LauncherInstanceGuard.TryAcquire(args[1], 8765, out var thirdGuard);
                secondGuard?.Dispose();
                thirdGuard?.Dispose();
                Console.WriteLine($"{first}|{second}|{third}");
                return first && !second && third ? 0 : 23;
            }

            if (args[0] == "select-default-port")
            {
                Console.WriteLine(StudioPortSelector.SelectAvailableDefaultPort(int.Parse(args[1])));
                return 0;
            }

            if (args[0] == "resolve-port")
            {
                try
                {
                    var options = StudioPortSelector.ResolveForLaunch(LauncherOptions.Parse(args.Skip(1)));
                    Console.WriteLine(JsonSerializer.Serialize(new {
                        port = options.Port,
                        forwarded = options.ForwardedArguments,
                        wasExplicit = options.PortWasProvided,
                    }));
                    return 0;
                }
                catch (ArgumentException error)
                {
                    Console.WriteLine($"port-error|{error.Message}");
                    return 21;
                }
            }

            if (args[0] == "backend")
            {
                await using var backend = new StudioBackendProcess();
                try
                {
                    var powershell = args[1];
                    var script = args[2];
                    var port = int.Parse(args[3]);
                    backend.Start(powershell, script, Array.Empty<string>(), Path.GetDirectoryName(script)!);
                    await backend.WaitUntilListeningAsync(port);
                    Console.WriteLine($"ready|{backend.ProcessId}|{backend.LogPath}");
                    await Task.Delay(150);
                    await backend.StopAsync();
                    Console.WriteLine("stopped");
                    return 0;
                }
                catch (StudioBackendStartupException error)
                {
                    Console.WriteLine($"startup-failed|{error.ExitCode}|{error.LogPath}");
                    return 17;
                }
            }

            if (args[0] == "backend-cancel")
            {
                await using var backend = new StudioBackendProcess();
                using var cancellation = new CancellationTokenSource(TimeSpan.FromSeconds(3));
                try
                {
                    var powershell = args[1];
                    var script = args[2];
                    var port = int.Parse(args[3]);
                    backend.Start(powershell, script, Array.Empty<string>(), Path.GetDirectoryName(script)!);
                    await backend.WaitUntilListeningAsync(port, cancellation.Token);
                    Console.WriteLine("unexpected-ready");
                    return 18;
                }
                catch (OperationCanceledException) when (cancellation.IsCancellationRequested)
                {
                    await backend.StopAsync();
                    Console.WriteLine("cancelled");
                    return 0;
                }
            }

            return 2;
            """
        ).strip(),
        encoding="utf-8",
    )
    output = root / "publish"
    result = _run(
        [
            "dotnet",
            "publish",
            str(root / "Harness.csproj"),
            "-c",
            "Release",
            "-r",
            "win-x64",
            "--self-contained",
            "true",
            "--output",
            str(output),
        ],
        cwd=root,
        timeout=240,
    )
    assert result.returncode == 0, f"harness build failed:\n{result.stdout}\n{result.stderr}"
    return output / "Harness.exe"


def _run_harness(project: Path, args: list[str], *, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return _run(
        [str(project), *args],
        cwd=cwd or project.parent.parent,
        timeout=90,
    )


def test_argument_plan_preserves_order_and_adds_one_no_open(harness_project: Path) -> None:
    user_args = [
        "-IrodoriPath",
        r"C:\backend with spaces",
        "日本語 value",
        'quote"value',
        "-Port",
        "8876",
        "-SetupOnly",
    ]
    result = _run_harness(harness_project, ["plan", *user_args])
    assert result.returncode == 0, result.stderr
    plan = json.loads(result.stdout)
    assert plan["raw"] == user_args
    assert plan["forwarded"] == [*user_args, "-NoOpen"]
    assert plan["forwarded"].count("-NoOpen") == 1
    assert plan["port"] == 8876
    assert plan["setupOnly"] is True
    assert plan["usesWebView"] is False


def test_default_instance_guard_blocks_duplicates_and_releases_on_close(harness_project: Path, tmp_path: Path) -> None:
    result = _run_harness(harness_project, ["instance", str(tmp_path)])
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "True|False|True"


def test_argument_plan_does_not_duplicate_existing_no_open(harness_project: Path) -> None:
    result = _run_harness(harness_project, ["plan", "-Port=8877", "-NoOpen"])
    assert result.returncode == 0, result.stderr
    plan = json.loads(result.stdout)
    assert plan["forwarded"] == ["-Port=8877", "-NoOpen"]
    assert plan["port"] == 8877


@pytest.mark.parametrize("false_form", ["-NoOpen:$false", "-NoOpen:false"])
def test_argument_plan_rejects_false_no_open_forms(harness_project: Path, false_form: str) -> None:
    result = _run_harness(harness_project, ["plan", false_form])
    assert result.returncode == 19
    assert "argument-error|" in result.stdout
    assert "NoOpen" in result.stdout


def test_automatic_port_fallback_and_forwarding(harness_project: Path) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen(1)
        occupied_port = occupied.getsockname()[1]

        result = _run_harness(harness_project, ["select-default-port", str(occupied_port)])
        assert result.returncode == 0, result.stderr
        fallback_port = int(result.stdout.strip())
        assert fallback_port != occupied_port
        assert 1 <= fallback_port <= 65535
        # The predictable fallback keeps external clients' base URLs stable.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as candidate:
            try:
                candidate.bind(("127.0.0.1", 18765))
            except OSError:
                pass  # A different process owns the first fallback port.
            else:
                assert fallback_port == 18765

        # Explicit port ownership must never be silently overridden.
        explicit = _run_harness(harness_project, ["resolve-port", "-Port", str(occupied_port)])
        assert explicit.returncode == 21
        assert f"127.0.0.1:{occupied_port} is already in use" in explicit.stdout

    # A default-port fallback is propagated as an explicit -Port to PowerShell.
    # The actual shell code always performs this resolution before opening WebView2.
    auto = _run_harness(harness_project, ["resolve-port"])
    assert auto.returncode == 0, auto.stderr
    plan = json.loads(auto.stdout)
    assert plan["wasExplicit"] is False
    if plan["port"] == 8765:
        assert plan["forwarded"] == ["-NoOpen"]
    else:
        assert plan["forwarded"] == ["-NoOpen", "-Port", str(plan["port"])]


def test_default_fallback_reserves_drama3_service_port(harness_project: Path) -> None:
    listeners: list[socket.socket] = []
    try:
        for port in (8765, 18765, 18766):
            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                listener.bind(("127.0.0.1", port))
                listener.listen(1)
            except OSError:
                listener.close()
                pytest.skip(f"loopback port {port} is already occupied")
            listeners.append(listener)

        result = _run_harness(harness_project, ["select-default-port", "8765"])
        assert result.returncode == 0, result.stderr
        fallback_port = int(result.stdout.strip())
        assert fallback_port not in {8765, 18765, 18766, 18767}
        assert fallback_port >= 18768
    finally:
        for listener in listeners:
            listener.close()


def test_explicit_available_port_and_setup_only_bypass(harness_project: Path) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reserved:
        reserved.bind(("127.0.0.1", 0))
        explicit_port = reserved.getsockname()[1]
    result = _run_harness(harness_project, ["resolve-port", "-Port", str(explicit_port)])
    assert result.returncode == 0, result.stdout
    plan = json.loads(result.stdout)
    assert plan["port"] == explicit_port
    assert plan["wasExplicit"] is True
    assert plan["forwarded"] == ["-Port", str(explicit_port), "-NoOpen"]

    # Setup-only never binds ports or needs port availability.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen(1)
        port = occupied.getsockname()[1]
        result = _run_harness(harness_project, ["resolve-port", "-Port", str(port), "-SetupOnly"])
        assert result.returncode == 0, result.stdout
        assert json.loads(result.stdout)["port"] == port


def _powershell_path() -> Path:
    candidate = Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if candidate.is_file():
        return candidate
    found = shutil.which("pwsh.exe") or shutil.which("powershell.exe")
    if not found:
        pytest.skip("Windows PowerShell is required for lifecycle stubs.")
    return Path(found)


def test_backend_readiness_logging_and_tree_shutdown(harness_project: Path, tmp_path: Path) -> None:
    port = 18876
    script = tmp_path / "ready.ps1"
    script.write_text(
        textwrap.dedent(
            f"""
                    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, {port})
                    # Windows PowerShell must resolve the system Microsoft.PowerShell.Utility
                    # module even when the parent desktop host carries a shadow PSModulePath.
                    Get-FileHash -LiteralPath $PSCommandPath | Out-Null
                    [Console]::Out.WriteLine("module path marker: $env:PSModulePath")
                    $listener.Start()
                    [Console]::Out.WriteLine('stub stdout marker')
                    [Console]::Error.WriteLine('stub stderr marker')
                    $client = $listener.AcceptTcpClient()
                    try {{
                        $stream = $client.GetStream()
                        $buffer = New-Object byte[] 4096
                        [void]$stream.Read($buffer, 0, $buffer.Length)
                        $body = '{{"ok":true,"service":"irodori-studio","ready":true}}'
                        $bodyBytes = [System.Text.Encoding]::UTF8.GetBytes($body)
                        $header = "HTTP/1.1 200 OK`r`nContent-Type: application/json`r`nContent-Length: $($bodyBytes.Length)`r`nConnection: close`r`n`r`n"
                        $headerBytes = [System.Text.Encoding]::ASCII.GetBytes($header)
                        $stream.Write($headerBytes, 0, $headerBytes.Length)
                        $stream.Write($bodyBytes, 0, $bodyBytes.Length)
                        $stream.Flush()
                    }} finally {{
                        if ($stream) {{ $stream.Dispose() }}
                        $client.Dispose()
                        $listener.Stop()
                    }}
                    Start-Sleep -Seconds 60
                    """
        ).strip(),
        encoding="utf-8",
    )
    result = _run_harness(harness_project, ["backend", str(_powershell_path()), str(script), str(port)])
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    ready = next(line for line in lines if line.startswith("ready|"))
    _, process_id, log_path_text = ready.split("|", 2)
    log_path = Path(log_path_text)
    assert log_path.parent == tmp_path / "logs"
    assert "stopped" in lines
    assert log_path.is_file()
    log = log_path.read_text(encoding="utf-8")
    assert "stub stdout marker" in log
    assert "stub stderr marker" in log
    assert "codex-runtimes" not in log.lower()
    # StopAsync must have terminated the PowerShell tree rather than leaving the
    # 60-second stub alive after the harness exits.
    tasklist = _run(["tasklist", "/FI", f"PID eq {process_id}"], cwd=tmp_path)
    assert str(process_id) not in tasklist.stdout


def test_backend_rejects_foreign_health_service_on_occupied_port(
    harness_project: Path, tmp_path: Path
) -> None:
    port = 18878
    script = tmp_path / "foreign-health.ps1"
    script.write_text(
        textwrap.dedent(
            f"""
            $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, {port})
            $listener.Start()
            try {{
                while ($true) {{
                    $client = $listener.AcceptTcpClient()
                    try {{
                        $stream = $client.GetStream()
                        $buffer = New-Object byte[] 4096
                        [void]$stream.Read($buffer, 0, $buffer.Length)
                        $body = '{{"ok":true,"service":"foreign-service"}}'
                        $bodyBytes = [System.Text.Encoding]::UTF8.GetBytes($body)
                        $header = "HTTP/1.1 200 OK`r`nContent-Type: application/json`r`nContent-Length: $($bodyBytes.Length)`r`nConnection: close`r`n`r`n"
                        $headerBytes = [System.Text.Encoding]::ASCII.GetBytes($header)
                        $stream.Write($headerBytes, 0, $headerBytes.Length)
                        $stream.Write($bodyBytes, 0, $bodyBytes.Length)
                        $stream.Flush()
                    }} finally {{
                        if ($stream) {{ $stream.Dispose() }}
                        $client.Dispose()
                    }}
                }}
            }} finally {{ $listener.Stop() }}
            """
        ).strip(),
        encoding="utf-8",
    )
    result = _run_harness(
        harness_project,
        ["backend-cancel", str(_powershell_path()), str(script), str(port)],
    )
    assert result.returncode == 0, result.stderr
    assert "cancelled" in result.stdout
    assert "unexpected-ready" not in result.stdout


def test_backend_exit_before_readiness_reports_exit_and_log(harness_project: Path, tmp_path: Path) -> None:
    script = tmp_path / "fail.ps1"
    script.write_text(
        "[Console]::Error.WriteLine('startup failure marker')\nexit 37\n",
        encoding="utf-8",
    )
    result = _run_harness(harness_project, ["backend", str(_powershell_path()), str(script), "18877"])
    assert result.returncode == 17
    line = next(line for line in result.stdout.splitlines() if line.startswith("startup-failed|"))
    _, exit_code, log_path = line.split("|", 2)
    assert exit_code == "37"
    assert Path(log_path).parent == tmp_path / "logs"
    assert Path(log_path).is_file()
    assert "startup failure marker" in Path(log_path).read_text(encoding="utf-8")


def test_published_winexe_has_expected_name(launcher_binary: Path) -> None:
    assert launcher_binary.name == "IrodoriStudio.exe"
    assert launcher_binary.stat().st_size > 1_000_000


def test_setup_only_exits_without_creating_webview(launcher_binary: Path, tmp_path: Path) -> None:
    root = tmp_path / "setup-only"
    root.mkdir()
    launcher = root / "IrodoriStudio.exe"
    shutil.copy2(launcher_binary, launcher)
    (root / "start-studio.ps1").write_text(
        "param([Parameter(ValueFromRemainingArguments=$true)][string[]]$Forwarded)\n"
        "[Console]::Out.WriteLine('setup-only marker')\n"
        "exit 0\n",
        encoding="utf-8",
    )

    result = _run([str(launcher), "-SetupOnly"], cwd=root, timeout=30)
    assert result.returncode == 0, result.stderr
    logs = list((root / "logs").glob("launcher-*.log"))
    assert len(logs) == 1
    assert "setup-only marker" in logs[0].read_text(encoding="utf-8")
