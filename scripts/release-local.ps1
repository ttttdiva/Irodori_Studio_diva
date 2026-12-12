[CmdletBinding()]
param([Parameter(Mandatory)][string]$Tag,[switch]$Upload,[switch]$Plan)
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
if ($Tag -notmatch '^v\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$') { throw "Invalid release tag: $Tag" }
Push-Location -LiteralPath $root
try {
    if (!$Plan) {
        $tagSha=& git rev-parse "$Tag^{commit}"; if ($LASTEXITCODE -ne 0) { throw 'Local release tag does not exist' }
        $head=& git rev-parse HEAD; if ($LASTEXITCODE -ne 0 -or $head -ne $tagSha) { throw 'Checkout must match the release tag exactly' }
        if (@(git status --porcelain --untracked-files=normal).Count -ne 0) { throw 'Release requires a clean checkout; use an isolated checkout of the release tag' }
    }
    $check=Join-Path $PSScriptRoot 'check.ps1'
    if ($Plan) { & $check -Plan; Write-Host "build-release.ps1 -Version $Tag -SkipBuild; upload=$Upload"; return }
    & $check
    & (Join-Path $root 'build-release.ps1') -Version $Tag -SkipBuild
    $zip=Join-Path $root "artifacts/irodori-studio-$Tag-windows.zip"
    $sha="$zip.sha256"
    if (!(Test-Path -LiteralPath $zip -PathType Leaf) -or !(Test-Path -LiteralPath $sha -PathType Leaf)) { throw 'Expected release ZIP/checksum not found' }
    $actual=(Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLowerInvariant()
    $expected=([IO.File]::ReadAllText($sha) -split '\s+')[0]
    if ($actual -ne $expected) { throw 'Release checksum mismatch' }
    if ($Upload) {
        $remote=& git ls-remote origin "refs/tags/$Tag" "refs/tags/$Tag^{}"
        if ($LASTEXITCODE -ne 0 -or !($remote -match "^$tagSha\s")) { throw 'Remote release tag does not match verified checkout' }
        & gh release view $Tag --repo ttttdiva/Irodori_Studio_diva --json tagName --jq '.tagName'
        if ($LASTEXITCODE -ne 0) { throw 'Create the release explicitly before uploading' }
        & gh release upload $Tag $zip $sha --clobber --repo ttttdiva/Irodori_Studio_diva
        if ($LASTEXITCODE -ne 0) { throw 'Release upload failed' }
    }
    Write-Host "Verified package: $zip"
} finally { Pop-Location }
