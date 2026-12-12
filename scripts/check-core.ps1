# Local verification; invoke with PowerShell 7 from any directory.
[CmdletBinding()]
param([switch]$InstallDependencies, [switch]$BuildDesktop, [switch]$Plan, [switch]$Full)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
# Existing per-project environments are preferred. Dependency installs are opt-in
# and must use a dedicated validation environment (not the global Python).
$localPython = $env:LOCAL_CHECK_PYTHON
if (!$localPython -and $env:VIRTUAL_ENV) { $localPython = Join-Path $env:VIRTUAL_ENV 'Scripts/python.exe' }
if (!$localPython) {
    foreach ($candidate in @('.venv/Scripts/python.exe','venv/Scripts/python.exe')) {
        $candidatePath = Join-Path $root $candidate
        if (Test-Path -LiteralPath $candidatePath) { $localPython = $candidatePath; break }
    }
}
if ($localPython -and !$Plan) {
    if (!(Test-Path -LiteralPath $localPython -PathType Leaf)) { throw "Python not found: $localPython" }
    $env:Path = "$(Split-Path -Parent $localPython);$env:Path"
}
function Write-LocalCheckEvent([string]$State,[string]$Directory,[string]$Program,[string[]]$Arguments) {
    if (!$env:LOCAL_CHECK_EVENT_FILE) { return }
    if ($State -eq 'start') {
        [Console]::Out.WriteLine('[LOCAL_CHECK_STEP_START]')
        [Console]::Error.WriteLine('[LOCAL_CHECK_STEP_START]')
    }
    $name=[IO.Path]::GetFileName($Program)
    $argsText=($Arguments | Select-Object -First 7) -join ' '
    if ($Arguments.Count -gt 7) { $argsText+=" ... ($($Arguments.Count) args)" }
    $label="[$Directory] $name $argsText"
    if ($label.Length -gt 250) { $label=$label.Substring(0,247)+'...' }
    $event=@{state=$State;label=$label;utc=[DateTime]::UtcNow.ToString('o')} | ConvertTo-Json -Compress
    [IO.File]::AppendAllText($env:LOCAL_CHECK_EVENT_FILE,$event+[Environment]::NewLine,[Text.UTF8Encoding]::new($false))
}

function Step([string]$Directory, [string]$Program, [string[]]$Arguments) {
    if ($Program -eq 'python' -and $localPython) { $Program = $localPython }
    if ($Program -eq 'py' -and $localPython -and $Arguments[0] -match '^-\d+\.\d+$') {
        $requested = $Arguments[0].Substring(1)
        if (!$Plan) {
            $actual = & $localPython -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
            if ($LASTEXITCODE -ne 0) { throw 'Cannot identify validation Python' }
            if ($actual -eq $requested) { $Program = $localPython; $Arguments = @($Arguments | Select-Object -Skip 1) }
        }
    }
    if ($Arguments -contains 'pip' -and $Arguments -contains 'install' -and !$Plan -and !$env:LOCAL_CHECK_PYTHON -and !$env:VIRTUAL_ENV) {
        throw 'Activate a dedicated test venv or set LOCAL_CHECK_PYTHON before installing Python dependencies.'
    }
    if ($Arguments -contains 'pip' -and $Arguments -contains 'install' -and !$Plan -and $Program -in 'python','py') {
        throw 'The selected Python version does not match the dedicated validation environment.'
    }
    $cwd = Join-Path $root $Directory
    Write-Host "[$Directory] $Program $($Arguments -join ' ')"
    if ($Plan) { return }
    Write-LocalCheckEvent 'start' $Directory $Program $Arguments
    Push-Location -LiteralPath $cwd
    try {
        & $Program @Arguments
        if ($LASTEXITCODE -ne 0) { throw "$Program failed (exit $LASTEXITCODE) in $cwd" }
        Write-LocalCheckEvent 'pass' $Directory $Program $Arguments
    } catch {
        Write-LocalCheckEvent 'fail' $Directory $Program $Arguments
        throw
    } finally { Pop-Location }
}
if ($InstallDependencies) {
    Step '.' 'npm.cmd' @('ci')
    Step '.' 'python' @('-m','pip','install','pytest')
}
Step '.' 'npm.cmd' @('test')
Step '.' 'npm.cmd' @('run','build')
Step '.' 'python' @('-B','-m','pytest','tests/test_windows_launcher.py','-q','--tb=short')
if ($BuildDesktop -or $Full) { Step '.' 'pwsh' @('-NoProfile','-File','build-release.ps1','-SkipBuild') }
if (!$Plan) { Write-Host 'Local checks completed.' }
