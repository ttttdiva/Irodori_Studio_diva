[CmdletBinding()]
param(
    [string]$RuntimeRoot = "",
    [string]$ModelRoot = "",
    [string]$PythonPath = "",
    [string]$DataRoot = "",
    [string]$RuntimeManifest = "",
    [ValidateRange(0, 65535)]
    [int]$Port = 0,
    [switch]$NoWait,
    [double]$StartupTimeoutSeconds = 60
)

$ErrorActionPreference = "Stop"

function Get-FullPath([string]$Value) {
    return [IO.Path]::GetFullPath($Value)
}

function Quote-ProcessArgument([string]$Value) {
    # Windows parses the Start-Process argument string with the same
    # backslash/quote rules as CommandLineToArgvW. Double runs of backslashes
    # before an embedded quote and before the closing quote, including a
    # trailing directory separator in a configured path.
    $escaped = $Value -replace '([\\]*)"', '$1$1\"'
    $escaped = $escaped -replace '(\\+)$', '$1$1'
    return '"' + $escaped + '"'
}

# Installed launchers have a sibling service-config.json. Keeping config
# discovery here lets Studio invoke a source-checkout script with no
# machine-specific arguments when IRODORI_DRAMA3_RUNTIME points at the
# installed runtime root.
$environmentRuntimeRoot = [Environment]::GetEnvironmentVariable("IRODORI_DRAMA3_RUNTIME")
$candidateRuntimeRoot = if ([string]::IsNullOrWhiteSpace($environmentRuntimeRoot)) {
    Get-FullPath (Join-Path $PSScriptRoot "..\..\..")
} else {
    Get-FullPath $environmentRuntimeRoot
}
$candidateConfig = Join-Path $candidateRuntimeRoot ".runtime\service\service-config.json"
if (Test-Path -LiteralPath $candidateConfig -PathType Leaf) {
    $saved = Get-Content -Raw -LiteralPath $candidateConfig | ConvertFrom-Json
    if ([string]::IsNullOrWhiteSpace($RuntimeRoot) -and $saved.runtime_root) { $RuntimeRoot = [string]$saved.runtime_root }
    if ([string]::IsNullOrWhiteSpace($ModelRoot) -and $saved.model_root) { $ModelRoot = [string]$saved.model_root }
    if ([string]::IsNullOrWhiteSpace($PythonPath) -and $saved.python) { $PythonPath = [string]$saved.python }
    if ([string]::IsNullOrWhiteSpace($DataRoot) -and $saved.data_root) { $DataRoot = [string]$saved.data_root }
    if ([string]::IsNullOrWhiteSpace($RuntimeManifest) -and $saved.runtime_manifest) { $RuntimeManifest = [string]$saved.runtime_manifest }
    if ($Port -eq 0 -and $saved.port) { $Port = [int]$saved.port }
}
if ([string]::IsNullOrWhiteSpace($RuntimeRoot)) { $RuntimeRoot = $candidateRuntimeRoot }
if ([string]::IsNullOrWhiteSpace($RuntimeManifest)) { $RuntimeManifest = Join-Path $RuntimeRoot "runtime.json" }
if ([string]::IsNullOrWhiteSpace($DataRoot)) { $DataRoot = Join-Path $RuntimeRoot ".runtime\service" }
if ($Port -eq 0) { $Port = 18767 }
if ([string]::IsNullOrWhiteSpace($PythonPath)) { $PythonPath = "python" }
if ([string]::IsNullOrWhiteSpace($ModelRoot)) {
    throw "Drama3 model root is not configured; run install.ps1 or pass -ModelRoot"
}

$runtimeRootPath = Get-FullPath $RuntimeRoot
$modelRootPath = Get-FullPath $ModelRoot
$dataRootPath = Get-FullPath $DataRoot
$manifestPath = Get-FullPath $RuntimeManifest

if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) {
    throw "Drama3 runtime manifest was not found: $manifestPath"
}
if (-not (Test-Path -LiteralPath $modelRootPath -PathType Container)) {
    New-Item -ItemType Directory -Force -Path $modelRootPath | Out-Null
}

New-Item -ItemType Directory -Force -Path $dataRootPath | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $dataRootPath "logs") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $dataRootPath "tmp") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $dataRootPath "voices") | Out-Null

# Probe an already-running identity before opening new logs or starting a
# second process. The service is deliberately loopback-only.
$healthUri = "http://127.0.0.1:$Port/health"
try {
    $existing = Invoke-WebRequest -UseBasicParsing -Uri $healthUri -TimeoutSec 2
    $existingHealth = $existing.Content | ConvertFrom-Json
    if ($existingHealth.ok -eq $true -and $existingHealth.service -eq "drama3") {
        [ordered]@{ service = "drama3"; pid = $null; port = $Port; data_root = $dataRootPath; existing = $true } |
            ConvertTo-Json -Compress
        exit 0
    }
} catch {
    # No identity on this port yet; start the configured service below.
}

$serviceRoot = Join-Path $runtimeRootPath "service"
$stdoutPath = Join-Path $dataRootPath "logs\service.stdout.log"
$stderrPath = Join-Path $dataRootPath "logs\service.stderr.log"
$ownedTemp = Join-Path $dataRootPath "tmp"
$env:TEMP = $ownedTemp
$env:TMP = $ownedTemp
$env:TMPDIR = $ownedTemp

$arguments = @(
    "-m", "tools.drama3",
    "--runtime-manifest", (Quote-ProcessArgument $manifestPath),
    "--model-root", (Quote-ProcessArgument $modelRootPath),
    "--data-root", (Quote-ProcessArgument $dataRootPath),
    "--port", ([string]$Port)
) -join " "

$process = Start-Process -FilePath $PythonPath -ArgumentList $arguments -WorkingDirectory $serviceRoot `
    -RedirectStandardOutput $stdoutPath -RedirectStandardError $stderrPath `
    -WindowStyle Hidden -PassThru

if ($NoWait) {
    [ordered]@{ service = "drama3"; pid = $process.Id; port = $Port; data_root = $dataRootPath } |
        ConvertTo-Json -Compress
    exit 0
}

$deadline = [DateTime]::UtcNow.AddSeconds($StartupTimeoutSeconds)
while ([DateTime]::UtcNow -lt $deadline) {
    if ($process.HasExited) {
        throw "Drama3 service exited before health became ready (exit code $($process.ExitCode)); see $stderrPath"
    }
    try {
        $response = Invoke-WebRequest -UseBasicParsing -Uri $healthUri -TimeoutSec 2
        $health = $response.Content | ConvertFrom-Json
        if ($health.ok -eq $true -and $health.service -eq "drama3") {
            [ordered]@{ service = "drama3"; pid = $process.Id; port = $Port; data_root = $dataRootPath; existing = $false } |
                ConvertTo-Json -Compress
            exit 0
        }
    } catch {
        # Python startup and socket binding may still be in progress.
    }
    Start-Sleep -Milliseconds 200
}

try {
    & taskkill.exe /PID $process.Id /T /F 2>$null | Out-Null
} catch {
    Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
}
throw "Timed out waiting for Drama3 service health at $healthUri; see $stderrPath"
