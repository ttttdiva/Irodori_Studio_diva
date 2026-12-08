[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$BuilderPath,
    [Parameter(Mandatory = $true)][string]$Workspace
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$tokens = $null
$parseErrors = $null
$builderAst = [System.Management.Automation.Language.Parser]::ParseFile(
    $BuilderPath,
    [ref]$tokens,
    [ref]$parseErrors
)
if ($parseErrors.Count -gt 0) {
    throw "Could not parse build-release.ps1: $($parseErrors -join '; ')"
}
$builderSource = [System.IO.File]::ReadAllText($BuilderPath)

$filesMatch = [regex]::Match($builderSource, '(?s)\$releaseFiles\s*=\s*@\((?<body>.*?)\)')
$directoriesMatch = [regex]::Match($builderSource, '(?s)\$releaseDirectories\s*=\s*@\((?<body>.*?)\)')
if (-not $filesMatch.Success -or -not $directoriesMatch.Success) {
    throw "Could not find both release allow-lists in build-release.ps1."
}
$releaseFiles = @([regex]::Matches($filesMatch.Groups["body"].Value, '(?m)^\s*"([^"]+)"') | ForEach-Object { $_.Groups[1].Value })
$releaseDirectories = @([regex]::Matches($directoriesMatch.Groups["body"].Value, '(?m)^\s*"([^"]+)"') | ForEach-Object { $_.Groups[1].Value })
$helperRelativePath = "scripts\python-runtime.ps1"
if (@($releaseFiles | Where-Object { $_ -ceq $helperRelativePath }).Count -ne 1) {
    throw "The exact bootstrap helper file is not listed once in releaseFiles."
}
if ($releaseDirectories -contains "scripts") {
    throw "The release allow-list must include only the required helper file, not the scripts tree."
}
foreach ($forbidden in @(".runtime", ".studio", "workspace", "privatefiles")) {
    if ($releaseFiles -contains $forbidden -or $releaseDirectories -contains $forbidden) {
        throw "A private or runtime directory was added to the release allow-list: $forbidden"
    }
}
if (@($releaseFiles + $releaseDirectories | Where-Object { $_.Contains("*") }).Count -gt 0) {
    throw "Release allow-lists must keep exact paths and must not use wildcards."
}

$repositoryRoot = Join-Path $Workspace "source checkout with spaces"
$packageRoot = Join-Path $Workspace "bounded package with spaces"
$sourceHelper = Join-Path $repositoryRoot $helperRelativePath
$payload = [System.Text.Encoding]::UTF8.GetBytes("bounded helper payload`n")
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $sourceHelper) | Out-Null
New-Item -ItemType Directory -Force -Path $packageRoot | Out-Null
[System.IO.File]::WriteAllBytes($sourceHelper, $payload)

$sentinelPaths = @(
    ".runtime\should-not-ship.txt",
    ".studio\should-not-ship.txt",
    "workspace\should-not-ship.txt",
    "privatefiles\should-not-ship.txt",
    "scripts\another-script.ps1"
)
foreach ($relativePath in $sentinelPaths) {
    $sentinel = Join-Path $repositoryRoot $relativePath
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $sentinel) | Out-Null
    [System.IO.File]::WriteAllText($sentinel, "fixture-only")
}

$copyFunction = $builderAst.Find({
    param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
    $node.Name -eq "Copy-ReleaseFile"
}, $true)
if ($null -eq $copyFunction) {
    throw "Copy-ReleaseFile was not found in build-release.ps1."
}
Invoke-Expression $copyFunction.Extent.Text
Copy-ReleaseFile $helperRelativePath

$drama3Root = Join-Path $repositoryRoot "tools\drama3"
New-Item -ItemType Directory -Force -Path $drama3Root | Out-Null
[System.IO.File]::WriteAllText((Join-Path $drama3Root "start-service.ps1"), "service entry")
[System.IO.File]::WriteAllText((Join-Path $drama3Root "service.py"), "service source")
[System.IO.File]::WriteAllText((Join-Path $drama3Root "runtime.json"), "machine runtime")
[System.IO.File]::WriteAllText((Join-Path $drama3Root "service.log"), "private log")

$drama3Function = $builderAst.Find({
    param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
    $node.Name -eq "Copy-Drama3ServiceAssets"
}, $true)
if ($null -eq $drama3Function) {
    throw "Copy-Drama3ServiceAssets was not found in build-release.ps1."
}
Invoke-Expression $drama3Function.Extent.Text
Copy-Drama3ServiceAssets

$packageHelper = Join-Path $packageRoot $helperRelativePath
if (-not (Test-Path -LiteralPath $packageHelper -PathType Leaf)) {
    throw "Copy-ReleaseFile did not create and populate the scripts parent directory."
}
if ([System.Convert]::ToBase64String([System.IO.File]::ReadAllBytes($packageHelper)) -ne
    [System.Convert]::ToBase64String($payload)) {
    throw "The bounded release package copy did not preserve the helper bytes."
}
foreach ($forbidden in @(".runtime", ".studio", "workspace", "privatefiles")) {
    if (Test-Path -LiteralPath (Join-Path $packageRoot $forbidden)) {
        throw "The bounded package unexpectedly contains $forbidden."
    }
}
if (Test-Path -LiteralPath (Join-Path $packageRoot "scripts\another-script.ps1")) {
    throw "The bounded package copied another scripts file."
}
$packagedDrama3 = Join-Path $packageRoot "tools\drama3"
if (-not (Test-Path -LiteralPath (Join-Path $packagedDrama3 "start-service.ps1") -PathType Leaf)) {
    throw "The bounded package did not copy the canonical Drama3 service script."
}
if (-not (Test-Path -LiteralPath (Join-Path $packagedDrama3 "service.py") -PathType Leaf)) {
    throw "The bounded package did not copy the Drama3 service source."
}
foreach ($forbiddenDrama3 in @("runtime.json", "service.log")) {
    if (Test-Path -LiteralPath (Join-Path $packagedDrama3 $forbiddenDrama3)) {
        throw "The bounded package unexpectedly copied Drama3 private payload $forbiddenDrama3."
    }
}

Write-Output "Bounded release copy fixture passed in PowerShell $($PSVersionTable.PSVersion)."
