[CmdletBinding()]
param(
    [string]$Version,
    [string]$OutputDirectory = (Join-Path $PSScriptRoot "artifacts"),
    [string]$TemporaryDirectory,
    [switch]$SkipBuild,
    [switch]$SkipLauncherBuild
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$repositoryRoot = $PSScriptRoot
$requestedTemporaryDirectory = if ($PSBoundParameters.ContainsKey("TemporaryDirectory")) {
    $TemporaryDirectory
} elseif (-not [string]::IsNullOrWhiteSpace($env:IRODORI_STUDIO_TEMP_DIR)) {
    $env:IRODORI_STUDIO_TEMP_DIR
} else {
    Join-Path $repositoryRoot ".runtime\drama3-launcher"
}
if ([string]::IsNullOrWhiteSpace($requestedTemporaryDirectory)) {
    throw "TemporaryDirectory cannot be empty. Use the repository .runtime\drama3-launcher directory or another owned workspace path."
}
$launcherRuntimeRoot = if ([System.IO.Path]::IsPathRooted($requestedTemporaryDirectory)) {
    [System.IO.Path]::GetFullPath($requestedTemporaryDirectory)
} else {
    [System.IO.Path]::GetFullPath((Join-Path $repositoryRoot $requestedTemporaryDirectory))
}
New-Item -ItemType Directory -Force -Path $launcherRuntimeRoot | Out-Null

# Keep all release/launcher helper temporaries in the requested owned
# workspace. The default is this checkout's .runtime directory; low-disk
# validation may pass another explicitly owned path. build-launcher.ps1 uses
# GetTempPath(), so these overrides also cover its dotnet publish child.
$env:TEMP = $launcherRuntimeRoot
$env:TMP = $launcherRuntimeRoot
$env:TMPDIR = $launcherRuntimeRoot
$env:DOTNET_BUNDLE_EXTRACT_BASE_DIR = $launcherRuntimeRoot

$packageMetadata = Get-Content -Raw -LiteralPath (Join-Path $repositoryRoot "package.json") | ConvertFrom-Json
$declaredVersion = [string]$packageMetadata.version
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

function Invoke-Checked([string]$Command, [string[]]$Arguments) {
    Push-Location $repositoryRoot
    try {
        & $Command @Arguments
        if ($LASTEXITCODE -ne 0) {
            throw "$Command failed with exit code $LASTEXITCODE"
        }
    }
    finally { Pop-Location }
}

if (-not $SkipBuild) {
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
        throw "npm was not found. Install Node.js 20 or later to build a release package."
    }
    Invoke-Checked "npm" @("ci")
    Invoke-Checked "npm" @("run", "build")
}

$clientIndex = Join-Path $repositoryRoot "dist\client\index.html"
if (-not (Test-Path -LiteralPath $clientIndex -PathType Leaf)) {
    throw "dist/client/index.html is missing. Build the frontend before packaging."
}

$launcherPath = Join-Path $repositoryRoot "artifacts\launcher\IrodoriStudio.exe"
if (-not $SkipLauncherBuild) {
    & (Join-Path $repositoryRoot "build-launcher.ps1") -Version $requestedVersion -OutputDirectory (Split-Path -Parent $launcherPath)
    if ($LASTEXITCODE -ne 0) {
        throw "build-launcher.ps1 failed with exit code $LASTEXITCODE"
    }
}
if (-not (Test-Path -LiteralPath $launcherPath -PathType Leaf)) {
    throw "Windows launcher is missing: $launcherPath. Build it with build-launcher.ps1 or remove -SkipLauncherBuild."
}

$packageName = "irodori-studio-v$requestedVersion-windows"
$outputRoot = if ([System.IO.Path]::IsPathRooted($OutputDirectory)) {
    [System.IO.Path]::GetFullPath($OutputDirectory)
} else {
    [System.IO.Path]::GetFullPath((Join-Path $repositoryRoot $OutputDirectory))
}
New-Item -ItemType Directory -Force -Path $outputRoot | Out-Null

$temporaryBase = [System.IO.Path]::GetFullPath($launcherRuntimeRoot)
$temporaryRoot = Join-Path $temporaryBase ("irodori-studio-release-" + [guid]::NewGuid().ToString("N"))
$packageRoot = Join-Path $temporaryRoot $packageName
New-Item -ItemType Directory -Force -Path $packageRoot | Out-Null

function Copy-ReleaseFile([string]$RelativePath) {
    $source = Join-Path $repositoryRoot $RelativePath
    if (-not (Test-Path -LiteralPath $source -PathType Leaf)) {
        throw "Required release file is missing: $RelativePath"
    }
    $destination = Join-Path $packageRoot $RelativePath
    $destinationDirectory = Split-Path -Parent $destination
    New-Item -ItemType Directory -Force -Path $destinationDirectory | Out-Null
    Copy-Item -LiteralPath $source -Destination $destination
}

function Copy-ReleaseArtifact([string]$SourcePath, [string]$RelativeDestination) {
    if (-not (Test-Path -LiteralPath $SourcePath -PathType Leaf)) {
        throw "Required release artifact is missing: $SourcePath"
    }
    $destination = Join-Path $packageRoot $RelativeDestination
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $destination) | Out-Null
    Copy-Item -LiteralPath $SourcePath -Destination $destination
}

function Copy-LauncherPublishOutput([string]$LauncherDirectory) {
    if (-not (Test-Path -LiteralPath $LauncherDirectory -PathType Container)) {
        throw "Launcher publish directory is missing: $LauncherDirectory"
    }

    # The current SDK bundles WebView2 native assets into IrodoriStudio.exe.
    # Preserve any future loader/runtime sidecars in the release ZIP as well.
    Get-ChildItem -LiteralPath $LauncherDirectory -File |
        Where-Object { $_.Extension -notin @(".xml", ".pdb") } |
        ForEach-Object {
        $destination = Join-Path $packageRoot $_.Name
        Copy-Item -LiteralPath $_.FullName -Destination $destination -Force
    }
}

function Copy-ReleaseTree([string]$RelativePath) {
    $sourceRoot = Join-Path $repositoryRoot $RelativePath
    if (-not (Test-Path -LiteralPath $sourceRoot -PathType Container)) {
        throw "Required release directory is missing: $RelativePath"
    }
    $sourcePrefixLength = $sourceRoot.TrimEnd('\', '/').Length + 1
    Get-ChildItem -LiteralPath $sourceRoot -Recurse -File |
        Where-Object {
            $_.FullName -notmatch '[\\/]__pycache__[\\/]' -and
            $_.Extension -notin @('.pyc', '.pyo', '.pem', '.key', '.pfx', '.p12') -and
            $_.Name -notmatch '^\.env(?:\.|$)' -and
            $_.FullName -notmatch '[\\/](?:\.local|\.studio|\.runtime|\.venv|workspace|logs|temp)[\\/]'
        } |
        ForEach-Object {
            $childRelativePath = $_.FullName.Substring($sourcePrefixLength)
            $destination = Join-Path (Join-Path $packageRoot $RelativePath) $childRelativePath
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $destination) | Out-Null
            Copy-Item -LiteralPath $_.FullName -Destination $destination
        }
}

function Copy-Drama3ServiceAssets {
    # Drama3's runtime/model files are installed separately by the user. Keep
    # this list explicit: an arbitrary extension/path allow-list could leak
    # runtime.json, service logs, model weights or machine-specific settings.
    # Update this list together with the canonical tools/drama3 source.
    $relativeRoot = "tools\drama3"
    $sourceRoot = Join-Path $repositoryRoot $relativeRoot
    if (-not (Test-Path -LiteralPath $sourceRoot -PathType Container)) {
        return
    }

    $startService = Join-Path $sourceRoot "start-service.ps1"
    if (-not (Test-Path -LiteralPath $startService -PathType Leaf)) {
        throw "Drama3 source is present but its canonical service entry point is missing: $startService"
    }

    $allowedRelativePaths = @(
        "__init__.py",
        "__main__.py",
        "service.py",
        "start-service.ps1",
        "install.ps1",
        "install-service.ps1",
        "README.md",
        "manifest.example.json",
        "runtime.example.json",
        "runtime-manifest.example.json"
    )
    foreach ($childRelativePath in $allowedRelativePaths) {
        $source = Join-Path $sourceRoot $childRelativePath
        if (-not (Test-Path -LiteralPath $source -PathType Leaf)) {
            continue
        }
        $destination = Join-Path (Join-Path $packageRoot $relativeRoot) $childRelativePath
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $destination) | Out-Null
        Copy-Item -LiteralPath $source -Destination $destination -Force
    }
}

$releaseFiles = @(
    "CHANGELOG.md",
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
    "pyproject.toml",
    "uv.lock",
    "server.py",
    "setup-studio.ps1",
    "start-studio.cmd",
    "start-studio.ps1",
    "scripts\python-runtime.ps1"
)
$releaseDirectories = @(
    "dist\client",
    "chrome-extension",
    "studio_backend",
    "third_party\aica-corpus",
    "third_party\dotnet"
)

try {
    foreach ($releaseFile in $releaseFiles) { Copy-ReleaseFile $releaseFile }
    foreach ($releaseDirectory in $releaseDirectories) { Copy-ReleaseTree $releaseDirectory }
    Copy-Drama3ServiceAssets
    Copy-LauncherPublishOutput (Split-Path -Parent $launcherPath)

    $readme = Get-Content -Raw -LiteralPath (Join-Path $repositoryRoot "README.md")
    $onlineDocuments = @(
        "AGENTS.md",
        "DESIGN.md",
        "docs/DEVELOPMENT.md",
        "docs/MANAGED_PYTHON_MIGRATION.md",
        "docs/ROADMAP.md",
        "docs/VOICEVOX_API_COMPATIBILITY.md",
        "docs/DRAMA3.md",
        "docs/UPSTREAM_SYNC.md",
        "docs/MIGRATION.md",
        "docs/DIVA_ARCHITECTURE.md",
        "docs/DIVA_IMPLEMENTATION_PLAN.md"
    )
    foreach ($onlineDocument in $onlineDocuments) {
        $onlineUrl = "https://github.com/ttttdiva/Irodori_Studio_diva/blob/v$requestedVersion/$onlineDocument"
        $readme = $readme.Replace("]($onlineDocument)", "]($onlineUrl)")
    }
    [System.IO.File]::WriteAllText(
        (Join-Path $packageRoot "README.md"),
        $readme,
        (New-Object System.Text.UTF8Encoding($false))
    )

    $forbiddenPaths = @("AGENTS.md", "DESIGN.md", "docs", "src", "tests", ".github", "workspace", ".studio")
    foreach ($forbiddenPath in $forbiddenPaths) {
        if (Test-Path -LiteralPath (Join-Path $packageRoot $forbiddenPath)) {
            throw "Development-only path was staged unexpectedly: $forbiddenPath"
        }
    }

    $zipPath = Join-Path $outputRoot "$packageName.zip"
    $checksumPath = "$zipPath.sha256"
    if (Test-Path -LiteralPath $zipPath -PathType Leaf) { Remove-Item -LiteralPath $zipPath -Force }
    if (Test-Path -LiteralPath $checksumPath -PathType Leaf) { Remove-Item -LiteralPath $checksumPath -Force }

    Compress-Archive -LiteralPath $packageRoot -DestinationPath $zipPath -CompressionLevel Optimal
    $hash = (Get-FileHash -LiteralPath $zipPath -Algorithm SHA256).Hash.ToLowerInvariant()
    $checksumLine = "$hash  $([System.IO.Path]::GetFileName($zipPath))$([Environment]::NewLine)"
    [System.IO.File]::WriteAllText($checksumPath, $checksumLine, (New-Object System.Text.UTF8Encoding($false)))

    Write-Host "[release] Package: $zipPath" -ForegroundColor Green
    Write-Host "[release] SHA-256: $checksumPath" -ForegroundColor Green
}
finally {
    $resolvedTemporaryRoot = [System.IO.Path]::GetFullPath($temporaryRoot)
    $safeTemporaryPrefix = $temporaryBase.TrimEnd('\', '/') + [System.IO.Path]::DirectorySeparatorChar
    if (
        $resolvedTemporaryRoot.StartsWith($safeTemporaryPrefix, [System.StringComparison]::OrdinalIgnoreCase) -and
        (Split-Path -Leaf $resolvedTemporaryRoot).StartsWith("irodori-studio-release-")
    ) {
        Remove-Item -LiteralPath $resolvedTemporaryRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
