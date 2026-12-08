[CmdletBinding()]
param(
    [string]$IrodoriPath,
    [string]$TorchBackend,
    [switch]$Configure,
    [switch]$SetupOnly,
    [switch]$ForceSync,
    [switch]$NoOpen,
    [switch]$NoAutoloadModel,
    [switch]$NoVoicevoxApi,
    [switch]$WorkbenchPrewarmAnime,
    [switch]$AccessLog,
    [int]$Port = 8765,
    [int]$VoicevoxPort = 50021,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ServerArgs
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
# PowerShell 7 treats a native non-zero exit as terminating when this preference
# is true. Startup probes are expected to fail and then install missing packages.
if (Get-Variable -Name PSNativeCommandUseErrorActionPreference -ErrorAction SilentlyContinue) {
    $PSNativeCommandUseErrorActionPreference = $false
}

if ($WorkbenchPrewarmAnime -and (-not $NoOpen -or -not $NoAutoloadModel -or -not $NoVoicevoxApi -or $SetupOnly -or $Configure)) {
    throw "-WorkbenchPrewarmAnime requires -NoOpen -NoAutoloadModel -NoVoicevoxApi and a normal server launch."
}

$studioRoot = $PSScriptRoot
$configDirectory = Join-Path $studioRoot ".studio"
$configPath = Join-Path $configDirectory "config.json"
$pythonRuntimeHelper = Join-Path $studioRoot "scripts\python-runtime.ps1"
if (-not (Test-Path -LiteralPath $pythonRuntimeHelper -PathType Leaf)) {
    throw "Studio Python runtime helper is missing: $pythonRuntimeHelper"
}
. $pythonRuntimeHelper -Action Module

function Get-AllowedTorchBackends {
    return @("cpu", "cu128")
}

function Assert-TorchBackendAllowed([string]$Profile) {
    if ([string]::IsNullOrWhiteSpace($Profile)) { return }
    $allowed = Get-AllowedTorchBackends
    if ($Profile -notin $allowed) {
        throw "Torch backend '$Profile' is not supported on Windows. Allowed: $($allowed -join ', ')"
    }
}

if (-not [string]::IsNullOrWhiteSpace($TorchBackend)) {
    Assert-TorchBackendAllowed $TorchBackend
}

function Test-IrodoriRepository([string]$Path) {
    if ([string]::IsNullOrWhiteSpace($Path)) { return $false }
    $resolved = [System.IO.Path]::GetFullPath($Path)
    return (
        (Test-Path -LiteralPath (Join-Path $resolved "pyproject.toml") -PathType Leaf) -and
        (Test-Path -LiteralPath (Join-Path $resolved "irodori_tts\inference_runtime.py") -PathType Leaf)
    )
}

function Read-StudioConfig {
    if (-not (Test-Path -LiteralPath $configPath -PathType Leaf)) { return $null }
    try {
        $json = [System.IO.File]::ReadAllText(
            $configPath,
            [System.Text.Encoding]::UTF8
        )
        return $json | ConvertFrom-Json
    }
    catch { return $null }
}

function Set-PackagedDrama3ServiceEnvironment($Config) {
    # The Drama3 runtime/models are user-installed and may live on another
    # drive. The service entry point, however, is shipped as a small allow-listed
    # Studio tool. Expose that script to the backend only when the user has not
    # explicitly configured a service path or environment override. This does
    # not start Drama3; the backend starts it only after a Drama3 voice/model is
    # selected.
    if (-not [string]::IsNullOrWhiteSpace($env:IRODORI_DRAMA3_SERVICE)) { return }
    if ($null -ne $Config -and $null -ne $Config.PSObject.Properties["drama3ServicePath"] -and
        -not [string]::IsNullOrWhiteSpace([string]$Config.drama3ServicePath)) {
        return
    }

    $packagedService = Join-Path $studioRoot "tools\drama3\start-service.ps1"
    if (Test-Path -LiteralPath $packagedService -PathType Leaf) {
        $env:IRODORI_DRAMA3_SERVICE = [System.IO.Path]::GetFullPath($packagedService)
    }
}

function Select-IrodoriRepository {
    Add-Type -AssemblyName System.Windows.Forms
    $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
    $dialog.Description = "Select the folder containing the Irodori-TTS repository."
    $dialog.ShowNewFolderButton = $false
    if ($dialog.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) { return $null }
    return $dialog.SelectedPath
}

function Get-ManagedBackendPath {
    if ([string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) { return $null }
    $managed = Join-Path $env:LOCALAPPDATA "Irodori Studio\backends\Irodori-TTS"
    if (Test-IrodoriRepository $managed) {
        return [System.IO.Path]::GetFullPath($managed)
    }
    return $null
}

# Lower bounds, not pins (uv keeps project constraints; no monotonic-version guarantee).
# Keep in sync with MANAGED_UV_SECURITY_FLOORS in studio_backend/backend_manager.py.
function Get-ManagedSecurityUpgradeArguments {
    return @("--upgrade-package", "certifi>=2026.10.19", "--upgrade-package", "Brotli>=1.2.1")
}

# True only for the Studio-owned managed checkout: managed config, resolved path equal to the managed
# path, not -Configure, and any explicit -IrodoriPath must itself equal the managed path (an explicit
# path that is the managed path is allowed). External paths never receive the extra arguments.
function Test-ManagedBackendSyncTarget($Config, [string]$ResolvedPath, [string]$ManagedPath, [bool]$ConfigureMode, [string]$ExplicitPath) {
    if ($ConfigureMode -or $null -eq $Config) { return $false }
    if ($null -eq $Config.PSObject.Properties["backendMode"] -or [string]$Config.backendMode -ne "managed") { return $false }
    if ([string]::IsNullOrWhiteSpace($ResolvedPath) -or [string]::IsNullOrWhiteSpace($ManagedPath)) { return $false }
    $managedFull = [System.IO.Path]::GetFullPath($ManagedPath).TrimEnd("\", "/")
    if (-not [string]::Equals([System.IO.Path]::GetFullPath($ResolvedPath).TrimEnd("\", "/"), $managedFull, [System.StringComparison]::OrdinalIgnoreCase)) { return $false }
    if (-not [string]::IsNullOrWhiteSpace($ExplicitPath) -and
        -not [string]::Equals([System.IO.Path]::GetFullPath($ExplicitPath).TrimEnd("\", "/"), $managedFull, [System.StringComparison]::OrdinalIgnoreCase)) { return $false }
    return $true
}

function Write-StudioConfig([string]$IrodoriTtsPath, [string]$TorchBackend, [string]$BackendMode) {
    New-Item -ItemType Directory -Force -Path $configDirectory | Out-Null
    $existing = Read-StudioConfig
    $payload = @{
        schemaVersion = 2
        backendMode = "external"
        irodoriTtsPath = ""
        huggingFaceHomePath = ""
        torchBackend = "cu128"
        modelSelection = @{
            source = "huggingface"
            repoId = "Aratako/Irodori-TTS-v4.1-Small"
            resolvedCheckpoint = $null
            revision = $null
        }
        testedBackendRevision = "89f9d8fbd4d51ea019867ee1197725ede1df13c5"
    }
    if ($null -ne $existing) {
        foreach ($property in $existing.PSObject.Properties) {
            $payload[$property.Name] = $property.Value
        }
    }
    if (-not [string]::IsNullOrWhiteSpace($IrodoriTtsPath)) {
        $payload.irodoriTtsPath = $IrodoriTtsPath
    }
    if (-not [string]::IsNullOrWhiteSpace($TorchBackend)) {
        $payload.torchBackend = $TorchBackend
    }
    if (-not [string]::IsNullOrWhiteSpace($BackendMode)) {
        $payload.backendMode = $BackendMode
    }
    $json = ($payload | ConvertTo-Json -Depth 8) + [Environment]::NewLine
    [System.IO.File]::WriteAllText(
        $configPath,
        $json,
        [System.Text.UTF8Encoding]::new($false)
    )
}

function Resolve-IrodoriRepository($Config) {
    if ($Configure -and (Test-IrodoriRepository $IrodoriPath)) {
        return [System.IO.Path]::GetFullPath($IrodoriPath)
    }

    $mode = "external"
    if ($null -ne $Config -and $null -ne $Config.PSObject.Properties["backendMode"]) {
        $mode = [string]$Config.backendMode
    }
    $managedPath = Get-ManagedBackendPath
    if ($mode -eq "managed") {
        if (Test-IrodoriRepository $managedPath) {
            return [System.IO.Path]::GetFullPath($managedPath)
        }
        if (-not $Configure) {
            return $null
        }
    }

    $sibling = Join-Path (Split-Path -Parent $studioRoot) "Irodori-TTS"
    $configuredPath = if ($null -ne $Config -and $null -ne $Config.PSObject.Properties["irodoriTtsPath"]) {
        [string]$Config.irodoriTtsPath
    } else { "" }
    $candidates = @($IrodoriPath, $env:IRODORI_TTS_PATH, $configuredPath, $sibling)
    if (-not $Configure) {
        foreach ($candidate in $candidates) {
            if (Test-IrodoriRepository $candidate) {
                return [System.IO.Path]::GetFullPath($candidate)
            }
        }
        return $null
    }
    $selected = if (Test-IrodoriRepository $IrodoriPath) {
        [System.IO.Path]::GetFullPath($IrodoriPath)
    } else {
        Select-IrodoriRepository
    }
    if (-not (Test-IrodoriRepository $selected)) {
        throw "No valid Irodori-TTS repository was selected. Pass the folder containing irodori_tts/inference_runtime.py with -IrodoriPath."
    }
    return [System.IO.Path]::GetFullPath($selected)
}

function Invoke-Checked([string]$Command, [string[]]$Arguments, [string]$WorkingDirectory) {
    Push-Location $WorkingDirectory
    try {
        & $Command @Arguments
        if ($LASTEXITCODE -ne 0) {
            throw "$Command failed with exit code $LASTEXITCODE"
        }
    }
    finally { Pop-Location }
}

function Get-TextSha256([string]$Value) {
    $sha256 = [System.Security.Cryptography.SHA256]::Create()
    try {
        $bytes = [System.Text.Encoding]::UTF8.GetBytes($Value)
        return ([System.BitConverter]::ToString($sha256.ComputeHash($bytes))).Replace("-", "").ToLowerInvariant()
    }
    finally { $sha256.Dispose() }
}

function Read-DependencyMarker([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return "" }
    return (Get-Content -Raw -LiteralPath $Path).Trim().ToLowerInvariant()
}

function Get-IrodoriTorchBackend([string]$PythonPath) {
    if (-not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) { return $null }
    $ErrorActionPreference = "Continue"
    $probe = @'
from importlib.metadata import PackageNotFoundError, version

try:
    torch_version = version('torch').lower()
except PackageNotFoundError:
    raise SystemExit(1)

backend = None
if '+cu128' in torch_version:
    backend = 'cu128'
elif '+rocm' in torch_version:
    backend = 'rocm'
elif '+xpu' in torch_version:
    backend = 'xpu'
elif '+cpu' in torch_version:
    backend = 'cpu'
else:
    try:
        import torch

        if torch.version.hip:
            backend = 'rocm'
        elif torch.version.cuda and str(torch.version.cuda).startswith('12.8'):
            backend = 'cu128'
        elif getattr(torch, 'xpu', None) is not None and torch.xpu.is_available():
            backend = 'xpu'
        elif not torch.version.cuda:
            backend = 'cpu'
    except Exception:
        pass

if backend is None:
    raise SystemExit(2)
print(backend)
'@
    $detected = @(& $PythonPath -c $probe 2>$null) |
        Where-Object { $_ -in @("cpu", "cu128", "xpu", "rocm") } |
        Select-Object -Last 1
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($detected)) { return $null }
    return [string]$detected
}

function Test-StudioPythonDistributions([string]$PythonPath) {
    if (-not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) { return $false }
    # A staged Managed candidate is immutable and its required distributions are
    # part of its validated graph. Inspect wheel metadata only: importing
    # faster_whisper (or torch) can initialize CUDA and violates candidate startup.
    $probe = @'
from importlib.metadata import PackageNotFoundError, version

required = (
    'fastapi', 'faster-whisper', 'uvicorn', 'numpy', 'pydantic',
    'pyloudnorm', 'scipy', 'soundfile',
)
missing = []
for distribution in required:
    try:
        version(distribution)
    except PackageNotFoundError:
        missing.append(distribution)
if missing:
    print('Missing Studio distributions: ' + ', '.join(missing))
    raise SystemExit(1)
'@
    $null = @(& $PythonPath -I -B -c $probe 2>$null)
    return $LASTEXITCODE -eq 0
}

function Test-HasPendingBackendOperation($Config) {
    if ($null -eq $Config) { return $false }
    $hasPending = $false
    $hasInProgress = $false
    if ($null -ne $Config.PSObject.Properties["pendingBackendOperation"]) {
        $hasPending = $null -ne $Config.pendingBackendOperation
    }
    if ($null -ne $Config.PSObject.Properties["inProgressBackendOperation"]) {
        $hasInProgress = $null -ne $Config.inProgressBackendOperation
    }
    return $hasPending -or $hasInProgress
}

function Test-ManagedRecoveryActive($Config) {
    if ($null -eq $Config) { return $false }
    $mode = "external"
    if ($null -ne $Config.PSObject.Properties["backendMode"]) {
        $mode = [string]$Config.backendMode
    }
    if ($mode -ne "managed") { return $false }
    if ($null -eq $Config.PSObject.Properties["backendRecoveryMode"]) { return $false }
    return [bool]$Config.backendRecoveryMode
}

function Ensure-StudioBootstrapPython() {
    $runtime = Invoke-IrodoriStudioPythonSetup -RepositoryRoot $studioRoot
    return [string]$runtime.EnvironmentPython
}

function Invoke-PendingBackendOperation([string]$PythonPath) {
    $script = @"
from pathlib import Path
from studio_backend.backend_manager import apply_pending_backend_operation

result = apply_pending_backend_operation(Path(r'$studioRoot'))
if result:
    message = result.get('message') or 'Pending backend operation applied.'
    print(f'[setup] {message}')
"@
    & $PythonPath -c $script
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[setup] Warning: pending backend operation raised unexpectedly. Continuing startup." -ForegroundColor Yellow
    }
}

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    throw "uv was not found. Install it from https://docs.astral.sh/uv/."
}

$clientIndex = Join-Path $studioRoot "dist\client\index.html"
$frontendSourceDirectory = Join-Path $studioRoot "src"
$hasFrontendSource = Test-Path -LiteralPath $frontendSourceDirectory -PathType Container
if ($hasFrontendSource) {
    $requiredFrontendFiles = @("index.html", "package.json", "package-lock.json", "vite.config.mjs")
    foreach ($requiredFrontendFile in $requiredFrontendFiles) {
        if (-not (Test-Path -LiteralPath (Join-Path $studioRoot $requiredFrontendFile) -PathType Leaf)) {
            throw "Frontend source is present, but $requiredFrontendFile is missing. Restore the source checkout before starting Studio."
        }
    }
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
        throw "npm was not found. Source checkouts require Node.js 20 or later; packaged releases use the bundled frontend without Node.js."
    }
}
elseif (-not (Test-Path -LiteralPath $clientIndex -PathType Leaf)) {
    throw "The packaged Studio frontend is missing. Download and extract the complete Windows release package again."
}

$config = Read-StudioConfig

if (Test-HasPendingBackendOperation $config) {
    Write-Host "[setup] Applying pending backend operation before runtime selection" -ForegroundColor Cyan
    $studioBootstrapPython = Ensure-StudioBootstrapPython
    Invoke-PendingBackendOperation $studioBootstrapPython
    $config = Read-StudioConfig
}

Set-PackagedDrama3ServiceEnvironment $config

$managedRecoveryActive = Test-ManagedRecoveryActive $config
if ($managedRecoveryActive) {
    Write-Host "[setup] Managed backend recovery mode is active. Starting setup mode." -ForegroundColor Yellow
}

$resolvedIrodoriPath = Resolve-IrodoriRepository $config
if ($managedRecoveryActive) {
    $resolvedIrodoriPath = $null
}
$bootstrapOnly = [string]::IsNullOrWhiteSpace($resolvedIrodoriPath)
if ($WorkbenchPrewarmAnime -and $bootstrapOnly) {
    throw "-WorkbenchPrewarmAnime requires a configured Irodori backend."
}

if ($bootstrapOnly) {
    Write-Host "[setup] No Irodori-TTS backend found. Starting Studio setup mode." -ForegroundColor Yellow
    if ([string]::IsNullOrWhiteSpace($TorchBackend)) {
        $TorchBackend = if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) { "cu128" } else { "cpu" }
        $torchBackendSource = "detected hardware"
    }
    else {
        $torchBackendSource = "explicit option"
    }
    Assert-TorchBackendAllowed $TorchBackend
    Write-StudioConfig "" $TorchBackend
    $studioPython = Ensure-StudioBootstrapPython
}
else {
    $managedRuntimeSelection = $null
    $managedSyncTarget = Test-ManagedBackendSyncTarget $config $resolvedIrodoriPath (Get-ManagedBackendPath) ([bool]$Configure) $IrodoriPath
    if ($managedSyncTarget) {
        $profileHint = if (-not [string]::IsNullOrWhiteSpace($TorchBackend)) {
            $TorchBackend
        } elseif ($null -ne $config -and $null -ne $config.PSObject.Properties["torchBackend"] -and
            @("cpu", "cu128", "xpu", "rocm") -contains [string]$config.torchBackend) {
            [string]$config.torchBackend
        } else { "cu128" }
        $managedRevision = if ($null -ne $config -and $null -ne $config.PSObject.Properties["installedBackendRevision"]) {
            [string]$config.installedBackendRevision
        } else { "" }
        $managedRuntimeRoot = Join-Path (Join-Path $env:LOCALAPPDATA "Irodori Studio") "managed-runtimes\Irodori-TTS"
        $managedActiveMarker = Join-Path $managedRuntimeRoot "active-runtime.json"
        if (Test-Path -LiteralPath $managedActiveMarker -PathType Leaf) {
            $gitCommand = Get-Command git -CommandType Application -ErrorAction SilentlyContinue
            if (-not $gitCommand) { throw "Git is required to verify the active Managed runtime's backend revision." }
            $revisionResult = Invoke-IrodoriStudioWithProcessEnvironment -FilePath ([string]$gitCommand.Source) -Arguments @("-C", $resolvedIrodoriPath, "rev-parse", "HEAD")
            if ($revisionResult.ExitCode -ne 0) {
                throw "Could not verify the Managed backend revision for the active runtime marker:`n$($revisionResult.Output)"
            }
            $revisionLines = @($revisionResult.Output -split "`r?`n" | Where-Object { $_ -match '^[0-9a-f]{40}$' })
            if ($revisionLines.Count -ne 1) { throw "Git returned an invalid Managed backend revision for runtime selection." }
            $managedRevision = [string]$revisionLines[0]
        }
        $managedRuntimeSelection = Resolve-IrodoriStudioManagedBackendPython `
            -ManagedRoot $resolvedIrodoriPath `
            -TorchBackend $profileHint `
            -BackendRevision $managedRevision
        $irodoriPython = [string]$managedRuntimeSelection.PythonPath
    }
    else {
        $irodoriPython = Join-Path $resolvedIrodoriPath ".venv\Scripts\python.exe"
    }

    $managedCandidateActive = $null -ne $managedRuntimeSelection -and [bool]$managedRuntimeSelection.Candidate
    if ($managedCandidateActive) {
        # Candidate selection already checked the activation marker against this
        # profile and backend revision. Do not inspect torch or host CUDA state.
        $TorchBackend = $profileHint
        $torchBackendSource = "validated Managed runtime candidate"
        if ($TorchBackend -ne "cu128") {
            throw "The active managed Python candidate is validated only for cu128; select its matching backend profile."
        }
        if ($ForceSync) {
            throw "The active staged managed Python candidate is immutable; prepare and validate a replacement candidate instead of forcing an in-place sync."
        }
    }
    elseif ([string]::IsNullOrWhiteSpace($TorchBackend)) {
        $detectedBackend = Get-IrodoriTorchBackend $irodoriPython
        if (-not [string]::IsNullOrWhiteSpace($detectedBackend)) {
            $TorchBackend = $detectedBackend
            $torchBackendSource = "Irodori-TTS environment"
        }
        elseif (
            $null -ne $config -and
            $null -ne $config.PSObject.Properties["torchBackend"] -and
            @("cpu", "cu128", "xpu", "rocm") -contains [string]$config.torchBackend
        ) {
            $TorchBackend = [string]$config.torchBackend
            $torchBackendSource = "saved Studio configuration"
        }
        else {
            $TorchBackend = if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) { "cu128" } else { "cpu" }
            $torchBackendSource = "detected hardware"
        }
    }
    else {
        $torchBackendSource = "explicit option"
    }

    Assert-TorchBackendAllowed $TorchBackend
    if (-not $managedCandidateActive) {
        Write-StudioConfig $resolvedIrodoriPath $TorchBackend $(if ($Configure) { "external" } else { "" })
    }

    if ($managedCandidateActive) {
        $backendMatches = $true
    }
    else {
        $installedBackend = Get-IrodoriTorchBackend $irodoriPython
        $backendMatches = $installedBackend -eq $TorchBackend
    }
    if ($ForceSync -or -not $backendMatches) {
        if ($managedCandidateActive) {
            throw "The active staged managed Python candidate cannot be changed by the legacy in-place sync path. Prepare and validate a replacement candidate first."
        }
        Write-Host "[setup] Syncing the Irodori-TTS environment ($TorchBackend)" -ForegroundColor Cyan
        $irodoriSyncArguments = @("sync", "--project", $resolvedIrodoriPath, "--extra", $TorchBackend)
        if (Test-ManagedBackendSyncTarget $config $resolvedIrodoriPath (Get-ManagedBackendPath) ([bool]$Configure) $IrodoriPath) {
            $irodoriSyncArguments += Get-ManagedSecurityUpgradeArguments
        }
        Invoke-Checked "uv" $irodoriSyncArguments $resolvedIrodoriPath
    }

    $studioPythonDependencies = @(
        "fastapi>=0.115",
        "faster-whisper>=1.2.1",
        "numpy>=1.26",
        "pydantic>=2.10",
        "pyloudnorm>=0.1.1",
        "scipy>=1.11",
        "soundfile>=0.12",
        "uvicorn>=0.34"
    )
    $studioPythonMarkerPath = Join-Path $configDirectory "studio-python-dependencies.sha256"
    if ($managedCandidateActive) {
        if (-not (Test-StudioPythonDistributions $irodoriPython)) {
            throw "The active staged managed Python is missing required Studio server distributions; the immutable candidate cannot be repaired in place."
        }
    }
    else {
        $studioPythonFingerprint = Get-TextSha256 ((@($irodoriPython) + $studioPythonDependencies) -join "`n")
        $studioPythonMarker = Read-DependencyMarker $studioPythonMarkerPath
        & $irodoriPython -c "import fastapi, faster_whisper, uvicorn, numpy, pydantic, pyloudnorm, scipy, soundfile" 2>$null
        $studioPythonImportsAvailable = $LASTEXITCODE -eq 0
        if ($ForceSync -or -not $studioPythonImportsAvailable -or $studioPythonMarker -ne $studioPythonFingerprint) {
            Write-Host "[setup] Installing the local Studio server dependencies into the Irodori environment" -ForegroundColor Cyan
            $studioPythonInstallArguments = @("pip", "install", "--python", $irodoriPython)
            $studioPythonInstallArguments += $studioPythonDependencies
            Invoke-Checked "uv" $studioPythonInstallArguments $studioRoot
            Set-Content -LiteralPath $studioPythonMarkerPath -Value $studioPythonFingerprint -Encoding ASCII
        }
    }
    $studioPython = $irodoriPython
}

if ($hasFrontendSource) {
    $nodeModules = Join-Path $studioRoot "node_modules"
    $packageLockPath = Join-Path $studioRoot "package-lock.json"
    $frontendMarkerPath = Join-Path $configDirectory "frontend-dependencies.sha256"
    $frontendFingerprint = (Get-FileHash -LiteralPath $packageLockPath -Algorithm SHA256).Hash.ToLowerInvariant()
    $frontendMarker = Read-DependencyMarker $frontendMarkerPath
    if (
        $ForceSync -or
        -not (Test-Path -LiteralPath $nodeModules -PathType Container) -or
        $frontendMarker -ne $frontendFingerprint
    ) {
        Write-Host "[setup] Installing Studio frontend dependencies" -ForegroundColor Cyan
        Invoke-Checked "npm" @("ci") $studioRoot
        Set-Content -LiteralPath $frontendMarkerPath -Value $frontendFingerprint -Encoding ASCII
    }

    $needsBuild = -not (Test-Path -LiteralPath $clientIndex -PathType Leaf)
    if (-not $needsBuild) {
        $buildTime = (Get-Item -LiteralPath $clientIndex).LastWriteTimeUtc
        $sourcePaths = @(
            $frontendSourceDirectory,
            (Join-Path $studioRoot "index.html"),
            (Join-Path $studioRoot "package.json"),
            $packageLockPath,
            (Join-Path $studioRoot "vite.config.mjs")
        )
        $latestSource = Get-ChildItem -LiteralPath $sourcePaths -Recurse -File |
            Sort-Object LastWriteTimeUtc -Descending |
            Select-Object -First 1
        $needsBuild = $null -ne $latestSource -and $latestSource.LastWriteTimeUtc -gt $buildTime
    }
    if ($needsBuild) {
        Write-Host "[setup] Building the Studio SPA" -ForegroundColor Cyan
        Invoke-Checked "npm" @("run", "build") $studioRoot
    }
}
else {
    Write-Host "[setup] Using the bundled Studio frontend" -ForegroundColor Green
}

Write-Host "[setup] PyTorch backend: $TorchBackend ($torchBackendSource)" -ForegroundColor Green
if ($bootstrapOnly) {
    Write-Host "[setup] Irodori-TTS: not installed (setup mode)" -ForegroundColor Yellow
}
else {
    Write-Host "[setup] Irodori-TTS: $resolvedIrodoriPath" -ForegroundColor Green
}
if ($SetupOnly) {
    Write-Host "[setup] Complete. Use .\start-studio.ps1 for future launches." -ForegroundColor Green
    exit 0
}

$pythonArguments = @(
    (Join-Path $studioRoot "server.py"),
    "--port", [string]$Port,
    "--voicevox-port", [string]$VoicevoxPort
)
if ($bootstrapOnly) {
    $pythonArguments += "--bootstrap-only"
    if ($NoVoicevoxApi) { $pythonArguments += "--no-voicevox-api" }
}
else {
    $pythonArguments += @("--irodori-root", $resolvedIrodoriPath)
    if ($NoOpen) { $pythonArguments += "--no-open" }
    if ($NoAutoloadModel) { $pythonArguments += "--no-autoload-model" }
    if ($NoVoicevoxApi) { $pythonArguments += "--no-voicevox-api" }
    if ($WorkbenchPrewarmAnime) { $pythonArguments += "--workbench-prewarm-anime" }
}
if ($bootstrapOnly -and $NoOpen) { $pythonArguments += "--no-open" }
if ($AccessLog) { $pythonArguments += "--access-log" }
if ($ServerArgs) { $pythonArguments += $ServerArgs }

if ($bootstrapOnly) {
    Write-Host "[studio] Starting setup mode (install backend from Settings, then restart)" -ForegroundColor Cyan
}
else {
    if ($NoVoicevoxApi) {
        Write-Host "[studio] Starting the Studio API and Irodori runtime (VOICEVOX compatibility API disabled)" -ForegroundColor Cyan
    }
    else {
        Write-Host "[studio] Starting the Studio API, Irodori runtime, and VOICEVOX compatibility API" -ForegroundColor Cyan
    }
}
& $studioPython @pythonArguments
exit $LASTEXITCODE
