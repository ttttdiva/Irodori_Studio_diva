$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
$workspace = $env:MANAGED_RUNTIME_TEST_WORKSPACE
$repo = Join-Path $workspace "managed runtime helper fixture"
$helper = Join-Path $repo "scripts\python-runtime.ps1"
$manifestCopy = Join-Path $repo "studio_backend\managed_runtime_artifacts.json"
$localAppDataBefore = [Environment]::GetEnvironmentVariable("LOCALAPPDATA", "Process")
$processEnvironmentBefore = [Environment]::GetEnvironmentVariables("Process")

function Assert-True([bool]$Condition, [string]$Message) {
    if (-not $Condition) { throw $Message }
}

function Assert-Failure([scriptblock]$Operation, [string]$ExpectedText) {
    $failed = $false
    $failureText = ""
    try { & $Operation | Out-Null }
    catch { $failed = $true; $failureText = [string]$_.Exception.Message }
    if (-not $failed -or $failureText -notlike "*$ExpectedText*") {
        throw "Expected failure containing '$ExpectedText'; failed=$failed message=$failureText"
    }
}

try {
    New-Item -ItemType Directory -Force -Path (Join-Path $repo "scripts") | Out-Null
    Copy-Item -LiteralPath $env:MANAGED_RUNTIME_TEST_HELPER -Destination $helper
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $manifestCopy) | Out-Null
    Copy-Item -LiteralPath $env:MANAGED_RUNTIME_TEST_MANIFEST -Destination $manifestCopy
    $appData = Join-Path $workspace "local app data\Irodori Studio"
    [Environment]::SetEnvironmentVariable("LOCALAPPDATA", (Split-Path -Parent $appData), "Process")
    . $helper -Action Module

    $managed = Join-Path $workspace "managed engine"
    New-Item -ItemType Directory -Force -Path $managed | Out-Null
    $legacy = Resolve-IrodoriStudioManagedBackendPython -ManagedRoot $managed -TorchBackend "cu128" -BackendRevision ("a" * 40)
    Assert-True (-not $legacy.Candidate -and $legacy.RuntimeId -eq "legacy-managed-venv") "Missing marker did not retain the legacy managed venv."
    Assert-True ($legacy.PythonPath -eq (Join-Path $managed ".venv\Scripts\python.exe")) "Legacy managed Python path changed."

    $runtimeRoot = Join-Path $appData "managed-runtimes\Irodori-TTS"
    New-Item -ItemType Directory -Force -Path $runtimeRoot | Out-Null
    $markerPath = Join-Path $runtimeRoot "active-runtime.json"
    [System.IO.File]::WriteAllText($markerPath, "not-json", [System.Text.Encoding]::UTF8)
    Assert-Failure {
        Resolve-IrodoriStudioManagedBackendPython -ManagedRoot $managed -TorchBackend "cu128" -BackendRevision ("a" * 40)
    } "marker is invalid"

    $runtimeId = "cpython-3.11.17-pbs20261021"
    $baseDirectory = Join-Path (Join-Path $runtimeRoot "python") "cpython-3.11.17-windows-x86_64-none"
    $basePython = Join-Path $baseDirectory "python.exe"
    $environmentPath = Join-Path (Join-Path (Join-Path $runtimeRoot "venvs") $runtimeId) "cu128"
    $environmentPython = Join-Path (Join-Path $environmentPath "Scripts") "python.exe"
    $manifestPath = Join-Path (Join-Path (Join-Path $runtimeRoot "manifests") $runtimeId) "cu128.json"
    New-Item -ItemType Directory -Force -Path $baseDirectory, (Split-Path -Parent $environmentPython), (Split-Path -Parent $manifestPath) | Out-Null
    [System.IO.File]::WriteAllBytes($basePython, [System.Text.Encoding]::ASCII.GetBytes("synthetic base exe"))
    [System.IO.File]::WriteAllBytes((Join-Path $baseDirectory "BUILD"), [System.Text.Encoding]::ASCII.GetBytes("20261021`n"))
    [System.IO.File]::WriteAllBytes($environmentPython, [System.Text.Encoding]::ASCII.GetBytes("synthetic venv exe"))
    [System.IO.File]::WriteAllText((Join-Path $environmentPath "pyvenv.cfg"), "home = $baseDirectory`r`ninclude-system-site-packages = false`r`n", [System.Text.Encoding]::ASCII)
    $caBundlePath = Join-Path $environmentPath "Lib\site-packages\certifi\cacert.pem"
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $caBundlePath) | Out-Null
    [System.IO.File]::WriteAllBytes($caBundlePath, [System.Text.Encoding]::ASCII.GetBytes("synthetic CA bundle"))

    $expectedBaseHash = "796c8c807826a84db23d12c280afa86012d7c12284d05b2382ccb7e41ed3cd31"
    $expectedGraphHash = "d7ef7fd9a6fd1ee7697c4f27b2413f5d40b6a1f761150c918203710fc11ea270"
    $expectedArtifactManifestHash = "e67a995f624f432890261fa249ef9ce2ef053e2cea42c8e33b896dc67e9caa27"
    $expectedCaHash = "50f79f98dac192b20dbf73f35c56f0b0c557ab267ff5199d1117cc1180b70785"
    $badFingerprints = @(
        "7dd78d5f4f13459a83dff9abbba62edbaf6f2d102bf257fd712f4d9f2746ed8d",
        "f2edaaff3d9b701fb4d14c9f285f8c0bad90fc3bcc1fa07d47f4718edaba34a5",
        "d7a7a0fb5d7e2731d771e9484ebcdef71d5f0c3e0a2948782bc83ee0ea699ef4",
        "86a1ecba089c4a8d3bbe2734c612ba341d813e043cf9e8a862cd5c57a36bbe6b"
    )
    $revision = "89f9d8fbd4d51ea019867ee1197725ede1df13c5"
    $manifest = @{
        schemaVersion = 1; runtimeId = $runtimeId; torchBackend = "cu128"; backendRevision = $revision
        pythonVersion = "3.11.17"; pythonBuild = "20261021"; baseExecutableSha256 = $expectedBaseHash
        artifactManifestSha256 = $expectedArtifactManifestHash
        baseBuildFileSha256 = (Get-IrodoriStudioSha256 (Join-Path $baseDirectory "BUILD"))
        packageCount = 160; packageGraphSha256 = $expectedGraphHash
        caBundleSha256 = $expectedCaHash; caRootCount = 120; tlsVerifyMode = "CERT_REQUIRED"; tlsCheckHostname = $true
        rejectedCertificateFingerprintsAbsent = $badFingerprints
    }
    $json = $manifest | ConvertTo-Json -Depth 6
    [System.IO.File]::WriteAllText($manifestPath, $json + [Environment]::NewLine, [System.Text.UTF8Encoding]::new($false))
    $manifestHash = Get-IrodoriStudioSha256 $manifestPath
    $active = @{
        schemaVersion = 1; runtimeId = $runtimeId; torchBackend = "cu128"
        backendRevision = $revision; manifestSha256 = $manifestHash
    } | ConvertTo-Json -Compress
    [System.IO.File]::WriteAllText($markerPath, $active, [System.Text.UTF8Encoding]::new($false))

    function Get-IrodoriStudioResolvedPath {
        param([Parameter(Mandatory = $true)][string]$Path)
        return [System.IO.Path]::GetFullPath($Path)
    }
    function Get-IrodoriStudioSha256 {
        param([Parameter(Mandatory = $true)][string]$Path)
        if ([string]::Equals([System.IO.Path]::GetFullPath($Path), [System.IO.Path]::GetFullPath($basePython), [System.StringComparison]::OrdinalIgnoreCase)) {
            return $expectedBaseHash
        }
        $algorithm = [System.Security.Cryptography.SHA256]::Create()
        $stream = [System.IO.File]::OpenRead($Path)
        try { return [System.BitConverter]::ToString($algorithm.ComputeHash($stream)).Replace("-", "").ToLowerInvariant() }
        finally { $stream.Dispose(); $algorithm.Dispose() }
    }
    function Invoke-IrodoriStudioWithProcessEnvironment {
        param([string]$FilePath, [string[]]$Arguments, [hashtable]$Environment = @{})
        $identity = @{
            version = "3.11.17"; implementation = "cpython"; prefix = $environmentPath; base_prefix = $baseDirectory; executable = $environmentPython
            ca_bundle_path = $caBundlePath
            distribution_count = 160; package_graph_sha256 = $expectedGraphHash
            ca_bundle_sha256 = $expectedCaHash; ca_root_count = 120
            tls_verify_mode = "CERT_REQUIRED"; tls_check_hostname = $true; present_bad_fingerprints = @()
        } | ConvertTo-Json -Compress
        return [pscustomobject]@{ ExitCode = 0; Output = $identity }
    }

    $beforeErrorPreference = $ErrorActionPreference
    $selection = Resolve-IrodoriStudioManagedBackendPython -ManagedRoot $managed -TorchBackend "cu128" -BackendRevision $revision
    Assert-True ($selection.Candidate -and $selection.RuntimeId -eq $runtimeId) "Validated active candidate was not selected."
    Assert-True ($selection.PythonPath -eq $environmentPython) "Candidate Python path was not selected."
    Assert-True ($ErrorActionPreference -eq $beforeErrorPreference) "Managed runtime selector changed ErrorActionPreference."
    Assert-Failure {
        Resolve-IrodoriStudioManagedBackendPython -ManagedRoot $managed -TorchBackend "cpu" -BackendRevision $revision
    } "profile"
    Assert-Failure {
        Resolve-IrodoriStudioManagedBackendPython -ManagedRoot $managed -TorchBackend "cu128" -BackendRevision ("b" * 40)
    } "current managed backend revision"

    [System.IO.File]::AppendAllText($manifestPath, "tampered", [System.Text.Encoding]::UTF8)
    Assert-Failure {
        Resolve-IrodoriStudioManagedBackendPython -ManagedRoot $managed -TorchBackend "cu128" -BackendRevision $revision
    } "manifest hash"
    Write-Output "Managed runtime selector fixture passed in $($PSVersionTable.PSVersion): legacy fallback, malformed marker, candidate identity/graph/TLS, profile and revision failures."
}
finally {
    [Environment]::SetEnvironmentVariable("LOCALAPPDATA", $localAppDataBefore, "Process")
    if ($null -eq $processEnvironmentBefore) { throw "Could not capture the process environment for fixture restoration." }
}
