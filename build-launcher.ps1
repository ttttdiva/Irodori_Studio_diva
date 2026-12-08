[CmdletBinding()]
param(
    [string]$Version,
    [string]$OutputDirectory = (Join-Path $PSScriptRoot "artifacts\launcher"),
    [switch]$CopyToRepositoryRoot
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$repositoryRoot = $PSScriptRoot
$projectPath = Join-Path $repositoryRoot "tools\windows-launcher\IrodoriStudio.Launcher.csproj"
if (-not (Test-Path -LiteralPath $projectPath -PathType Leaf)) {
    throw "Launcher project is missing: $projectPath"
}

$packageJsonPath = Join-Path $repositoryRoot "package.json"
$package = Get-Content -Raw -LiteralPath $packageJsonPath | ConvertFrom-Json
$declaredVersion = [string]$package.version
$requestedVersion = if ([string]::IsNullOrWhiteSpace($Version)) {
    $declaredVersion
} else {
    $Version.Trim().TrimStart("v")
}
if ($requestedVersion -notmatch '^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$') {
    throw "Version '$requestedVersion' is not a supported semantic version."
}
if ($requestedVersion -ne $declaredVersion) {
    throw "Requested version $requestedVersion does not match package.json version $declaredVersion."
}

if (-not (Get-Command dotnet -ErrorAction SilentlyContinue)) {
    throw "dotnet was not found. Install the .NET 8 SDK or newer to build the Windows launcher."
}

$outputRoot = if ([System.IO.Path]::IsPathRooted($OutputDirectory)) {
    [System.IO.Path]::GetFullPath($OutputDirectory)
} else {
    [System.IO.Path]::GetFullPath((Join-Path $repositoryRoot $OutputDirectory))
}
New-Item -ItemType Directory -Force -Path $outputRoot | Out-Null

$temporaryBase = [System.IO.Path]::GetFullPath([System.IO.Path]::GetTempPath())
$temporaryRoot = Join-Path $temporaryBase ("irodori-studio-launcher-" + [guid]::NewGuid().ToString("N"))
$publishRoot = Join-Path $temporaryRoot "publish"
New-Item -ItemType Directory -Force -Path $publishRoot | Out-Null

$arguments = @(
    "publish",
    $projectPath,
    "--configuration", "Release",
    "--runtime", "win-x64",
    "--self-contained", "true",
    "--output", $publishRoot,
    "/p:PublishSingleFile=true",
    "/p:IncludeNativeLibrariesForSelfExtract=true",
    "/p:LauncherVersion=$requestedVersion"
)
Push-Location $repositoryRoot
try {
    & dotnet @arguments
    if ($LASTEXITCODE -ne 0) {
        throw "dotnet publish failed with exit code $LASTEXITCODE"
    }
}
finally {
    Pop-Location
}

$publishedLauncherPath = Join-Path $publishRoot "IrodoriStudio.exe"
if (-not (Test-Path -LiteralPath $publishedLauncherPath -PathType Leaf)) {
    throw "dotnet publish did not produce the expected launcher: $publishedLauncherPath"
}

$launcherPath = Join-Path $outputRoot "IrodoriStudio.exe"
# WebView2 is a native Windows desktop dependency. Keep the executable and
# runtime/native sidecars emitted by publish (the current SDK bundles it into
# the single EXE, while future SDKs may emit a loader DLL) instead of copying
# only the apphost. Documentation/diagnostic metadata remains in the temporary
# publish directory.
Get-ChildItem -LiteralPath $publishRoot -Force |
    Where-Object { $_.Extension -notin @(".xml", ".pdb") } |
    ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination $outputRoot -Recurse -Force
}

$versionInfo = (Get-Item -LiteralPath $launcherPath).VersionInfo
$publishedVersion = [string]$versionInfo.ProductVersion
if ($publishedVersion.Contains("+")) {
    $publishedVersion = $publishedVersion.Split("+", 2)[0]
}
if ($publishedVersion -ne $requestedVersion) {
    throw "Launcher version validation failed. Expected '$requestedVersion', got '$publishedVersion'."
}

# WinExe has no inherited console, so --help cannot be validated by capturing
# stdout. Keep this source-level contract check alongside the PE metadata check.
$programSource = Get-Content -Raw -LiteralPath (Join-Path $repositoryRoot "tools\windows-launcher\Program.cs")
$formSource = Get-Content -Raw -LiteralPath (Join-Path $repositoryRoot "tools\windows-launcher\StudioMainForm.cs")
if ($programSource -notmatch "start-studio\.ps1" -or $formSource -notmatch "WebView2") {
    throw "Launcher help/runtime contract validation failed."
}

if ($CopyToRepositoryRoot) {
    $rootCopy = Join-Path $repositoryRoot "IrodoriStudio.exe"
    Copy-Item -LiteralPath $launcherPath -Destination $rootCopy -Force
    # Keep native loader sidecars available for the local convenience copy,
    # while leaving publish-time XML/PDB metadata in artifacts/launcher only.
    Get-ChildItem -LiteralPath $outputRoot -File |
        Where-Object {
            $_.Name -ne "IrodoriStudio.exe" -and
            $_.Extension -notin @(".xml", ".pdb")
        } |
        ForEach-Object {
            Copy-Item -LiteralPath $_.FullName -Destination $repositoryRoot -Force
        }
    if (-not (Test-Path -LiteralPath $rootCopy -PathType Leaf)) {
        throw "Failed to copy launcher to the repository root: $rootCopy"
    }
    Write-Host "[launcher] Repository-root convenience copy: $rootCopy" -ForegroundColor Yellow
}

Write-Host "[launcher] Published: $launcherPath" -ForegroundColor Green
Write-Host "[launcher] Version: $requestedVersion" -ForegroundColor Green

$resolvedTemporaryRoot = [System.IO.Path]::GetFullPath($temporaryRoot)
$safeTemporaryPrefix = $temporaryBase.TrimEnd('\', '/') + [System.IO.Path]::DirectorySeparatorChar
if (
    $resolvedTemporaryRoot.StartsWith($safeTemporaryPrefix, [System.StringComparison]::OrdinalIgnoreCase) -and
    (Split-Path -Leaf $resolvedTemporaryRoot).StartsWith("irodori-studio-launcher-")
) {
    Remove-Item -LiteralPath $resolvedTemporaryRoot -Recurse -Force -ErrorAction SilentlyContinue
}
