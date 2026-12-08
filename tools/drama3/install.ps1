[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$RuntimeRoot,

    [Parameter(Mandatory = $true)]
    [string]$ModelRoot,

    [string]$PythonPath = "python",
    [string]$DataRoot = "",
    [switch]$Start,
    [int]$Port = 18767
)

$ErrorActionPreference = "Stop"

function Get-FullPath([string]$Value) {
    return [IO.Path]::GetFullPath($Value)
}

$runtimeRootPath = Get-FullPath $RuntimeRoot
$modelRootPath = Get-FullPath $ModelRoot
if ([string]::IsNullOrWhiteSpace($DataRoot)) {
    $dataRootPath = Join-Path $runtimeRootPath ".runtime\service"
} else {
    $dataRootPath = Get-FullPath $DataRoot
}
$manifestPath = Join-Path $runtimeRootPath "runtime.json"

if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) {
    throw "Drama3 runtime manifest was not found: $manifestPath"
}
New-Item -ItemType Directory -Force -Path $modelRootPath | Out-Null

# The installed service is self-contained under RuntimeRoot\service.  The
# external runtime.json is copied/created by the runtime builder and remains
# untouched here; this installer only deploys the adapter and its owned state.
$servicePackage = Join-Path $runtimeRootPath "service\tools\drama3"
New-Item -ItemType Directory -Force -Path $servicePackage | Out-Null
foreach ($file in @("__init__.py", "__main__.py", "service.py", "start-service.ps1")) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Destination (Join-Path $servicePackage $file) -Force
}
foreach ($directory in @(
    $dataRootPath,
    (Join-Path $dataRootPath "logs"),
    (Join-Path $dataRootPath "tmp"),
    (Join-Path $dataRootPath "voices")
)) {
    New-Item -ItemType Directory -Force -Path $directory | Out-Null
}

$configPath = Join-Path $dataRootPath "service-config.json"
$config = [ordered]@{
    runtime_root = $runtimeRootPath
    runtime_manifest = $manifestPath
    model_root = $modelRootPath
    python = $PythonPath
    data_root = $dataRootPath
    port = $Port
}
$temporaryConfig = "$configPath.$([Guid]::NewGuid().ToString('N')).tmp"
$config | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $temporaryConfig -Encoding UTF8
Move-Item -LiteralPath $temporaryConfig -Destination $configPath -Force

# Keep a discovery pointer at the runtime's conventional owned location when
# DataRoot was customized. This file contains no executable or model data and
# lets the canonical launcher find the real config without knowing that custom
# path in advance.
$defaultConfigPath = Join-Path $runtimeRootPath ".runtime\service\service-config.json"
if ((Get-FullPath $defaultConfigPath) -ne (Get-FullPath $configPath)) {
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $defaultConfigPath) | Out-Null
    $temporaryPointer = "$defaultConfigPath.$([Guid]::NewGuid().ToString('N')).tmp"
    $config | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $temporaryPointer -Encoding UTF8
    Move-Item -LiteralPath $temporaryPointer -Destination $defaultConfigPath -Force
}

# A stable, no-argument entry point is what the native launcher invokes.  It
# delegates to the copied canonical script, whose config discovery is relative
# to this RuntimeRoot and therefore has no worktree dependency.
$wrapperPath = Join-Path $runtimeRootPath "start-service.ps1"
$wrapper = @'
[CmdletBinding()]
param([Parameter(ValueFromRemainingArguments = $true)][object[]]$Arguments)
$ErrorActionPreference = "Stop"
$canonical = Join-Path $PSScriptRoot "service\tools\drama3\start-service.ps1"
if ($null -eq $Arguments) { & $canonical } else { & $canonical @Arguments }
exit $LASTEXITCODE
'@
$temporaryWrapper = "$wrapperPath.$([Guid]::NewGuid().ToString('N')).tmp"
$wrapper | Set-Content -LiteralPath $temporaryWrapper -Encoding UTF8
Move-Item -LiteralPath $temporaryWrapper -Destination $wrapperPath -Force

[ordered]@{ installed = $true; service = "drama3"; runtime_root = $runtimeRootPath; config = $configPath } |
    ConvertTo-Json -Compress

if ($Start) {
    & $wrapperPath
}
