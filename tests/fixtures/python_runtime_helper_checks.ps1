$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
$workspace = $env:PYTHON_RUNTIME_TEST_WORKSPACE
$repo = Join-Path $workspace "irodori project with spaces"
$helper = Join-Path $repo "scripts\python-runtime.ps1"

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

function Assert-EnvironmentRestored {
    Assert-True ([Environment]::GetEnvironmentVariable("UV_PROJECT_ENVIRONMENT", "Process") -eq "previous project env") "UV_PROJECT_ENVIRONMENT was not restored."
    Assert-True ([Environment]::GetEnvironmentVariable("UV_PYTHON_DOWNLOADS", "Process") -eq "previous download policy") "UV_PYTHON_DOWNLOADS was not restored."
    Assert-True ([Environment]::GetEnvironmentVariable("UV_INDEX_URL", "Process") -eq "https://index.invalid/simple") "UV_INDEX_URL was not restored."
    Assert-True ([Environment]::GetEnvironmentVariable("UV_EXTRA_INDEX_URL", "Process") -eq "https://extra.invalid/simple") "UV_EXTRA_INDEX_URL was not restored."
    Assert-True ([Environment]::GetEnvironmentVariable("UV_INSECURE_HOST", "Process") -eq "pypi.org") "UV_INSECURE_HOST was not restored."
    $jsonUrlPresent = [Environment]::GetEnvironmentVariables("Process").Contains("UV_PYTHON_DOWNLOADS_JSON_URL")
    Assert-True ($jsonUrlPresent -eq $script:EmptyJsonUrlWasPresent) "UV_PYTHON_DOWNLOADS_JSON_URL presence changed after restore."
    if ($script:EmptyJsonUrlWasPresent) {
        Assert-True ([Environment]::GetEnvironmentVariable("UV_PYTHON_DOWNLOADS_JSON_URL", "Process") -eq "") "Previously empty UV_PYTHON_DOWNLOADS_JSON_URL value was not restored."
    }
    else {
        Assert-True ($null -eq [Environment]::GetEnvironmentVariable("UV_PYTHON_DOWNLOADS_JSON_URL", "Process")) "An initially absent/empty UV_PYTHON_DOWNLOADS_JSON_URL was left set."
    }
    $processEnvironment = [Environment]::GetEnvironmentVariables("Process")
    $buildValue = [Environment]::GetEnvironmentVariable("UV_PYTHON_CPYTHON_BUILD", "Process")
    Assert-True (-not $processEnvironment.Contains("UV_PYTHON_CPYTHON_BUILD")) "Previously unset UV_PYTHON_CPYTHON_BUILD was not restored to unset (present=$($processEnvironment.Contains('UV_PYTHON_CPYTHON_BUILD')), value=[$buildValue])."
}

New-Item -ItemType Directory -Force -Path (Join-Path $repo "scripts"), (Join-Path $repo "tools"), (Join-Path $repo ".runtime\python\cpython-3.13.17-windows-x86_64-none") | Out-Null
Copy-Item -LiteralPath $env:PYTHON_RUNTIME_TEST_HELPER -Destination $helper
Set-Location $workspace
. $helper -Action Module
Assert-True (-not (Test-Path -LiteralPath (Join-Path $repo ".runtime\venvs"))) "Dot-sourcing the helper created a runtime environment."

$fakeUv = Join-Path $repo "tools\fake uv.cmd"
$fakeUvSource = @'
@echo off
setlocal
if "%~1"=="--stdout-stderr-exit0" (
  echo native stdout marker
  echo native stderr marker 1>&2
  exit /b 0
)
if "%~1"=="--exit-7" (
  echo native nonzero marker 1>&2
  exit /b 7
)
if "%~1"=="--version" (
  echo uv 0.13.4
  exit /b 0
)
if "%~1"=="python" if "%~2"=="find" (
  echo FIND=python find;INSTALL=%UV_PYTHON_INSTALL_DIR%;BUILD=%UV_PYTHON_CPYTHON_BUILD%;DOWNLOADS=%UV_PYTHON_DOWNLOADS%>>"%FAKE_UV_LOG%"
  if "%FAKE_UV_FIND_STDERR%"=="1" echo uv find harmless stderr marker 1>&2
  echo %FAKE_UV_FIND_PATH%
  exit /b 0
)
if "%~1"=="sync" (
  echo ARGS=%*;PROJECT=%UV_PROJECT_ENVIRONMENT%;INSTALL=%UV_PYTHON_INSTALL_DIR%;BUILD=%UV_PYTHON_CPYTHON_BUILD%;DOWNLOADS=%UV_PYTHON_DOWNLOADS%;DEFAULT=%UV_DEFAULT_INDEX%;INDEX=%UV_INDEX_URL%;EXTRA=%UV_EXTRA_INDEX_URL%;INSECURE=%UV_INSECURE_HOST%>>"%FAKE_UV_LOG%"
  if not exist "%FAKE_VENV_PATH%\Scripts" mkdir "%FAKE_VENV_PATH%\Scripts"
  copy /y "%FAKE_PYTHON_STUB%" "%FAKE_VENV_PATH%\Scripts\python.exe" >nul
  (echo home = %FAKE_BASE_DIR%&echo version = 3.13.17)>"%FAKE_VENV_PATH%\pyvenv.cfg"
  if "%FAKE_UV_STDERR%"=="1" echo uv sync harmless stderr marker 1>&2
  exit /b %FAKE_UV_SYNC_EXIT%
)
if "%~1"=="pip" if "%~2"=="check" (
  echo ARGS=%*;PROJECT=%UV_PROJECT_ENVIRONMENT%;INSTALL=%UV_PYTHON_INSTALL_DIR%;BUILD=%UV_PYTHON_CPYTHON_BUILD%;DOWNLOADS=%UV_PYTHON_DOWNLOADS%;DEFAULT=%UV_DEFAULT_INDEX%;INDEX=%UV_INDEX_URL%;EXTRA=%UV_EXTRA_INDEX_URL%;INSECURE=%UV_INSECURE_HOST%>>"%FAKE_UV_LOG%"
  echo No broken requirements found.
  exit /b 0
)
echo unrecognized fake uv invocation 1>&2
exit /b 99
'@
[System.IO.File]::WriteAllText($fakeUv, $fakeUvSource, [System.Text.Encoding]::ASCII)
$baseDirectory = Join-Path $repo ".runtime\python\cpython-3.13.17-windows-x86_64-none"
$basePython = Join-Path $baseDirectory "python.exe"
Set-Content -LiteralPath $basePython -Value "fake python executable placeholder" -Encoding ASCII
Set-Content -LiteralPath (Join-Path $baseDirectory "BUILD") -Value "20261021" -NoNewline -Encoding ASCII
$venv = Join-Path $repo ".runtime\venvs\studio-py31317"
$venvScripts = Join-Path $venv "Scripts"
New-Item -ItemType Directory -Force -Path $venvScripts | Out-Null
Set-Content -LiteralPath (Join-Path $venvScripts "python.exe") -Value "fake python executable placeholder" -Encoding ASCII
$homeJunction = Join-Path $repo ".runtime\python\cpython-3.13-windows-x86_64-none"
New-Item -ItemType Junction -Path $homeJunction -Target $baseDirectory | Out-Null
Set-Content -LiteralPath (Join-Path $venv "pyvenv.cfg") -Value "home = $homeJunction`r`nversion = 3.13.17`r`n" -Encoding ASCII
$uvLog = Join-Path $repo "fake uv calls.log"
$env:FAKE_BASE_DIR = $baseDirectory
$env:FAKE_PYTHON_VERSION = "3.13.17"
$env:FAKE_PYTHON_STUB = $basePython
$env:FAKE_RUNTIME_VENV = $venv
$env:FAKE_UV_FIND_PATH = ".runtime\python\cpython-3.13.17-windows-x86_64-none\python.exe"
$env:FAKE_UV_FIND_STDERR = "1"
$env:FAKE_UV_STDERR = "1"
$env:FAKE_UV_SYNC_EXIT = "0"
$env:FAKE_UV_LOG = $uvLog

$identityFunction = @'
function Invoke-IrodoriStudioPythonIdentity {
    param([Parameter(Mandatory = $true)][string]$Executable)
    $full = Get-IrodoriStudioFullPath $Executable
    $directory = Split-Path -Parent $full
    if ((Split-Path -Leaf $directory) -eq "Scripts") { $prefix = Split-Path -Parent $directory }
    else { $prefix = $directory }
    return [pscustomobject]@{
        version = [Environment]::GetEnvironmentVariable("FAKE_PYTHON_VERSION", "Process")
        prefix = $prefix
        base_prefix = [Environment]::GetEnvironmentVariable("FAKE_BASE_DIR", "Process")
    }
}
'@
Invoke-Expression $identityFunction

$script:IrodoriStudioPythonBaseSha256 = Get-IrodoriStudioSha256 $basePython
$fakeUvRelative = "tools\fake uv.cmd"
foreach ($name in @("UV_PROJECT_ENVIRONMENT", "UV_PYTHON_DOWNLOADS", "UV_INDEX_URL", "UV_EXTRA_INDEX_URL", "UV_INSECURE_HOST", "UV_PYTHON_DOWNLOADS_JSON_URL")) {
    Remove-Item -LiteralPath ("Env:" + $name) -ErrorAction SilentlyContinue
}
$env:UV_PROJECT_ENVIRONMENT = "previous project env"
$env:UV_PYTHON_DOWNLOADS = "previous download policy"
$env:UV_INDEX_URL = "https://index.invalid/simple"
$env:UV_EXTRA_INDEX_URL = "https://extra.invalid/simple"
$env:UV_INSECURE_HOST = "pypi.org"
$env:UV_PYTHON_DOWNLOADS_JSON_URL = ""
$script:EmptyJsonUrlWasPresent = [Environment]::GetEnvironmentVariables("Process").Contains("UV_PYTHON_DOWNLOADS_JSON_URL")
Assert-True ($null -eq [Environment]::GetEnvironmentVariable("UV_PYTHON_CPYTHON_BUILD", "Process")) "Test precondition: build environment variable must be unset."

$originalErrorActionPreference = $ErrorActionPreference
$nativePreference = Get-Variable -Name PSNativeCommandUseErrorActionPreference -ErrorAction SilentlyContinue
$nativePreferenceWasPresent = $null -ne $nativePreference
$originalNativePreference = if ($nativePreferenceWasPresent) { $nativePreference.Value } else { $null }
if ($nativePreferenceWasPresent) { $PSNativeCommandUseErrorActionPreference = $true }
$nativeResult = Invoke-IrodoriStudioNative -FilePath $fakeUv -Arguments @("--stdout-stderr-exit0")
Assert-True ($nativeResult.ExitCode -eq 0) "Native exit 0 with stderr was treated as failure."
Assert-True ($nativeResult.Output -like "*native stdout marker*" -and $nativeResult.Output -like "*native stderr marker*") "stdout/stderr were not captured together."
Assert-True ($ErrorActionPreference -eq $originalErrorActionPreference) "ErrorActionPreference changed after successful native call."
if ($nativePreferenceWasPresent) { Assert-True ($PSNativeCommandUseErrorActionPreference -eq $true) "PSNativeCommandUseErrorActionPreference was not restored on success." }
else { Assert-True ($null -eq (Get-Variable -Name PSNativeCommandUseErrorActionPreference -ErrorAction SilentlyContinue)) "Previously absent PSNativeCommandUseErrorActionPreference was created on success." }
$nativeFailure = Invoke-IrodoriStudioNative -FilePath $fakeUv -Arguments @("--exit-7")
Assert-True ($nativeFailure.ExitCode -eq 7) "Native nonzero exit code was not preserved."
Assert-True ($ErrorActionPreference -eq $originalErrorActionPreference) "ErrorActionPreference changed after failed native call."
if ($nativePreferenceWasPresent) { Assert-True ($PSNativeCommandUseErrorActionPreference -eq $true) "PSNativeCommandUseErrorActionPreference was not restored on failure." }
else { Assert-True ($null -eq (Get-Variable -Name PSNativeCommandUseErrorActionPreference -ErrorAction SilentlyContinue)) "Previously absent PSNativeCommandUseErrorActionPreference was created on failure." }

$missingRoot = Join-Path $repo "missing runtime project"
New-Item -ItemType Directory -Force -Path $missingRoot | Out-Null
Assert-Failure { Get-IrodoriStudioPythonRuntime -RepositoryRoot $missingRoot -UvPath $fakeUvRelative } "runtime is missing"

$env:FAKE_PYTHON_VERSION = "3.13.9"
Assert-Failure { Get-IrodoriStudioPythonRuntime -RepositoryRoot $repo -UvPath $fakeUvRelative -AllowMissingEnvironment } "wrong version"
$env:FAKE_PYTHON_VERSION = "3.13.17"
$wrongBase = Join-Path $repo "other python target"
New-Item -ItemType Directory -Force -Path $wrongBase | Out-Null
Set-Content -LiteralPath (Join-Path $venv "pyvenv.cfg") -Value "home = $wrongBase`r`nversion = 3.13.17`r`n" -Encoding ASCII
Assert-Failure { Get-IrodoriStudioPythonRuntime -RepositoryRoot $repo -UvPath $fakeUvRelative } "different Python base"
Set-Content -LiteralPath (Join-Path $venv "pyvenv.cfg") -Value "home = $homeJunction`r`nversion = 3.13.17`r`n" -Encoding ASCII

$beforeLines = if (Test-Path -LiteralPath $uvLog) { @(Get-Content -LiteralPath $uvLog) } else { @() }
$callerPathBeforeSetup = (Get-Location).Path
$runtime = Invoke-IrodoriStudioPythonSetup -RepositoryRoot ".\irodori project with spaces" -UvPath $fakeUvRelative
Assert-True ((Get-Location).Path -eq $callerPathBeforeSetup) "Setup did not restore the caller's working directory."
Assert-True ($runtime.EnvironmentPresent) "Setup did not retain and re-sync the existing venv."
Assert-True ([string]$runtime.UvVersion -eq "0.13.4") "Cached setup did not accept uv 0.13.4."
Assert-EnvironmentRestored
$afterLines = @(Get-Content -LiteralPath $uvLog)
$syncLines = @($afterLines | Where-Object { $_.StartsWith("ARGS=sync ") })
Assert-True ($syncLines.Count -eq 1) "Setup did not re-sync the existing venv exactly once."
$syncLine = $syncLines[0]
foreach ($required in @("--locked", "--no-python-downloads", "--link-mode copy", "--no-build", "--no-config", "--default-index https://pypi.org/simple")) {
    Assert-True ($syncLine.Contains($required)) "uv sync omitted required cached/locked option: $required"
}
Assert-True ($syncLine.Contains("PROJECT=$venv") -and $syncLine.Contains("INSTALL=$($repo)\.runtime\python")) "uv sync did not target only the repo-owned runtime and venv."
Assert-True ($syncLine.Contains("DOWNLOADS=never") -and $syncLine.Contains("DEFAULT=https://pypi.org/simple") -and $syncLine.Contains("INDEX=https://pypi.org/simple")) "uv sync did not use the official index or disable Python downloads."
Assert-True ($syncLine.Contains("EXTRA=;INSECURE=")) "uv sync inherited an extra index or insecure-host override."
Assert-True (-not $syncLine.Contains("python install")) "Cached sync attempted Python installation."
Assert-True (@($afterLines | Where-Object { $_.StartsWith("ARGS=pip check") }).Count -eq 1) "Setup omitted the locked environment dependency check."
$findLines = @($afterLines | Where-Object { $_.StartsWith("FIND=python find") })
Assert-True ($findLines.Count -ge 1) "Setup omitted the exact cached Python resolution check."
Assert-True ($findLines[0].Contains("BUILD=20261021") -and $findLines[0].Contains("DOWNLOADS=never") -and $findLines[0].Contains("INSTALL=$($repo)\.runtime\python")) "uv python find did not use the exact build and repo-owned install directory."

$env:FAKE_UV_SYNC_EXIT = "7"
Assert-Failure { Invoke-IrodoriStudioPythonSetup -RepositoryRoot ".\irodori project with spaces" -UvPath $fakeUvRelative } "exit code 7"
Assert-EnvironmentRestored
$env:FAKE_UV_SYNC_EXIT = "0"

Write-Output "Helper-only checks passed in $($PSVersionTable.PSVersion) using a relative repo path with spaces, mock uv 0.13.4, runtime identity stubs, and stderr/exit mocks."
