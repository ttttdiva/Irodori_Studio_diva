[CmdletBinding()]
param(
    [ValidateSet("Module", "Setup", "Inspect", "Run")]
    [string]$Action = "Inspect",
    [string]$UvPath = "",
    [string]$MirrorRoot = "",
    [string[]]$PythonArguments = @()
)

# Dot-sourcing with -Action Module only defines the pinned repo-local runtime helpers.
# Provisioning and synchronization happen only for an explicit Setup action or an
# explicit call to Invoke-IrodoriStudioPythonSetup from start-studio.ps1.
$script:IrodoriStudioRepoRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
$script:IrodoriStudioPythonVersion = "3.13.17"
$script:IrodoriStudioPythonBuild = "20261021"
$script:IrodoriStudioPythonBaseName = "cpython-3.13.17-windows-x86_64-none"
$script:IrodoriStudioPythonBaseSha256 = "75b5b3ca886fe38d79e7fd5ac1f407c815f84c522292540aa2c4e132c3819eb2"
$script:IrodoriStudioPythonArchiveName = "cpython-3.13.17+20261021-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
$script:IrodoriStudioPythonArchiveSha256 = "56cde3b1a1dcc36576753cb408ee0c3568d211baafa0eee40423adc147c480f2"
$script:IrodoriStudioPythonVenvRelativePath = ".runtime\venvs\studio-py31317"

function Get-IrodoriStudioFullPath {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [string]$BasePath = $script:IrodoriStudioRepoRoot
    )
    if ([System.IO.Path]::IsPathRooted($Path)) {
        return [System.IO.Path]::GetFullPath($Path)
    }
    return [System.IO.Path]::GetFullPath((Join-Path $BasePath $Path))
}

function Test-IrodoriStudioSamePath {
    param([Parameter(Mandatory = $true)][string]$Left, [Parameter(Mandatory = $true)][string]$Right)
    $leftFull = (Get-IrodoriStudioFullPath $Left).TrimEnd("\", "/")
    $rightFull = (Get-IrodoriStudioFullPath $Right).TrimEnd("\", "/")
    return [string]::Equals($leftFull, $rightFull, [System.StringComparison]::OrdinalIgnoreCase)
}

function Get-IrodoriStudioResolvedPath {
    param([Parameter(Mandatory = $true)][string]$Path)
    $fullPath = Get-IrodoriStudioFullPath $Path
    if (-not (Test-Path -LiteralPath $fullPath)) {
        throw "Cannot resolve a missing runtime path: $fullPath"
    }

    if ($null -eq ("IrodoriStudioRuntimePathNative" -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32.SafeHandles;

public static class IrodoriStudioRuntimePathNative
{
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern SafeFileHandle CreateFile(
        string name, uint access, uint share, IntPtr security,
        uint creation, uint flags, IntPtr template);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern uint GetFinalPathNameByHandle(
        SafeFileHandle handle, StringBuilder path, uint length, uint flags);

    public static string Resolve(string path)
    {
        const uint FileReadAttributes = 0x80;
        const uint ShareAll = 0x1 | 0x2 | 0x4;
        const uint OpenExisting = 3;
        const uint BackupSemantics = 0x02000000;

        using (SafeFileHandle handle = CreateFile(
            path, FileReadAttributes, ShareAll, IntPtr.Zero,
            OpenExisting, BackupSemantics, IntPtr.Zero))
        {
            if (handle.IsInvalid)
                throw new Win32Exception(Marshal.GetLastWin32Error());

            uint required = GetFinalPathNameByHandle(handle, null, 0, 0);
            if (required == 0)
                throw new Win32Exception(Marshal.GetLastWin32Error());

            StringBuilder result = new StringBuilder((int)required + 1);
            uint written = GetFinalPathNameByHandle(handle, result, (uint)result.Capacity, 0);
            if (written == 0 || written >= result.Capacity)
                throw new Win32Exception(Marshal.GetLastWin32Error());

            string resolved = result.ToString();
            if (resolved.StartsWith("\\\\?\\UNC\\", StringComparison.OrdinalIgnoreCase))
                return "\\\\" + resolved.Substring(8);
            if (resolved.StartsWith("\\\\?\\", StringComparison.OrdinalIgnoreCase))
                return resolved.Substring(4);
            return resolved;
        }
    }
}
'@
    }
    try {
        return [IrodoriStudioRuntimePathNative]::Resolve($fullPath)
    }
    catch {
        throw "Could not resolve the runtime path or its junction target: $fullPath. $($_.Exception.Message)"
    }
}

function Get-IrodoriStudioSha256 {
    param([Parameter(Mandatory = $true)][string]$Path)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $stream = [System.IO.File]::OpenRead($Path)
    try {
        return [System.BitConverter]::ToString($sha.ComputeHash($stream)).Replace("-", "").ToLowerInvariant()
    }
    finally {
        $stream.Dispose()
        $sha.Dispose()
    }
}

function Invoke-IrodoriStudioNative {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [Parameter(Mandatory = $true)][string[]]$Arguments
    )

    $previousErrorActionPreference = $ErrorActionPreference
    $nativePreference = Get-Variable -Name PSNativeCommandUseErrorActionPreference -ErrorAction SilentlyContinue
    $nativePreferenceWasPresent = $null -ne $nativePreference
    $previousNativePreference = if ($nativePreferenceWasPresent) { $nativePreference.Value } else { $null }
    try {
        $ErrorActionPreference = "Continue"
        if ($nativePreferenceWasPresent) {
            $PSNativeCommandUseErrorActionPreference = $false
        }

        $outputLines = New-Object System.Collections.Generic.List[string]
        & $FilePath @Arguments 2>&1 | ForEach-Object { $outputLines.Add([string]$_) }
        $exitCode = [int]$LASTEXITCODE
        return [pscustomobject]@{
            ExitCode = $exitCode
            Output = ($outputLines -join [Environment]::NewLine)
        }
    }
    finally {
        $ErrorActionPreference = $previousErrorActionPreference
        if ($nativePreferenceWasPresent) {
            $PSNativeCommandUseErrorActionPreference = $previousNativePreference
        }
        else {
            Remove-Variable -Name PSNativeCommandUseErrorActionPreference -Scope Local -ErrorAction SilentlyContinue
        }
    }
}

function Invoke-IrodoriStudioWithProcessEnvironment {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [hashtable]$Environment = @{}
    )

    $current = [Environment]::GetEnvironmentVariables("Process")
    $saved = @{}
    foreach ($name in $Environment.Keys) {
        $key = [string]$name
        $present = $current.Contains($key)
        $saved[$key] = [pscustomobject]@{
            Present = $present
            Value = if ($present) { [string]$current[$key] } else { $null }
        }
    }

    try {
        foreach ($name in $Environment.Keys) {
            $key = [string]$name
            if ($null -eq $Environment[$name]) {
                Remove-Item -LiteralPath ("Env:{0}" -f $key) -Force -ErrorAction SilentlyContinue
            }
            else {
                [Environment]::SetEnvironmentVariable($key, [string]$Environment[$name], "Process")
            }
        }
        return Invoke-IrodoriStudioNative -FilePath $FilePath -Arguments $Arguments
    }
    finally {
        foreach ($name in $Environment.Keys) {
            $key = [string]$name
            $entry = $saved[$key]
            if ($entry.Present) {
                [Environment]::SetEnvironmentVariable($key, [string]$entry.Value, "Process")
            }
            else {
                Remove-Item -LiteralPath ("Env:{0}" -f $key) -Force -ErrorAction SilentlyContinue
            }
        }
    }
}

function Resolve-IrodoriStudioUv {
    param(
        [string]$RequestedPath = "",
        [string]$RepositoryRoot = $script:IrodoriStudioRepoRoot
    )
    if (-not [string]::IsNullOrWhiteSpace($RequestedPath)) {
        if ([System.IO.Path]::IsPathRooted($RequestedPath) -or $RequestedPath.Contains("\") -or $RequestedPath.Contains("/")) {
            $candidate = Get-IrodoriStudioFullPath $RequestedPath $RepositoryRoot
            if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) {
                throw "The selected uv executable does not exist: $candidate"
            }
            return $candidate
        }
        $command = Get-Command -Name $RequestedPath -CommandType Application -ErrorAction SilentlyContinue
    }
    else {
        $command = Get-Command -Name "uv" -CommandType Application -ErrorAction SilentlyContinue
    }
    if (-not $command) {
        throw "uv was not found. Install uv 0.13.4 or newer, then rerun the repo-local Python setup."
    }
    return [string]$command.Source
}

function Invoke-IrodoriStudioGetUvVersion {
    param([Parameter(Mandatory = $true)][string]$Executable)
    $result = Invoke-IrodoriStudioWithProcessEnvironment -FilePath $Executable -Arguments @("--version")
    if ($result.ExitCode -ne 0) {
        throw "Could not read the selected uv version: $Executable`n$($result.Output)"
    }
    $match = [regex]::Match([string]$result.Output, "(?im)^uv\s+(\d+\.\d+\.\d+)")
    if (-not $match.Success) {
        throw "The selected executable did not report a supported uv version: $Executable"
    }
    return [version]$match.Groups[1].Value
}

function Invoke-IrodoriStudioPythonIdentity {
    param([Parameter(Mandatory = $true)][string]$Executable)
    $code = "import json,sys; print(json.dumps({'version':'.'.join(map(str,sys.version_info[:3])),'prefix':sys.prefix,'base_prefix':sys.base_prefix}))"
    $result = Invoke-IrodoriStudioWithProcessEnvironment -FilePath $Executable -Arguments @("-I", "-B", "-c", $code) -Environment @{
        PYTHONDONTWRITEBYTECODE = "1"
    }
    if ($result.ExitCode -ne 0) {
        throw "Could not inspect the selected Python interpreter: $Executable`n$($result.Output)"
    }
    $jsonLines = @($result.Output -split "`r?`n" | Where-Object { $_.Trim().StartsWith("{") } | Select-Object -Last 1)
    if ($jsonLines.Count -ne 1) {
        throw "Python identity output was not valid JSON: $Executable`n$($result.Output)"
    }
    try {
        return ($jsonLines[0] | ConvertFrom-Json -ErrorAction Stop)
    }
    catch {
        throw "Python identity output could not be parsed: $Executable"
    }
}

function Invoke-IrodoriStudioRequireUvSuccess {
    param(
        [Parameter(Mandatory = $true)][string]$Executable,
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [hashtable]$Environment = @{},
        [Parameter(Mandatory = $true)][string]$Operation
    )
    $result = Invoke-IrodoriStudioWithProcessEnvironment -FilePath $Executable -Arguments $Arguments -Environment $Environment
    if (-not [string]::IsNullOrWhiteSpace($result.Output)) {
        Write-Host $result.Output
    }
    if ($result.ExitCode -ne 0) {
        throw "$Operation failed with exit code $($result.ExitCode).`n$($result.Output)"
    }
    return $result
}

function Get-IrodoriStudioPythonRuntime {
    [CmdletBinding()]
    param(
        [string]$UvPath = "",
        [string]$RepositoryRoot = $script:IrodoriStudioRepoRoot,
        [string]$RuntimeRoot = ".runtime\python",
        [string]$EnvironmentPath = $script:IrodoriStudioPythonVenvRelativePath,
        [switch]$AllowMissingEnvironment
    )

    $repo = Get-IrodoriStudioFullPath $RepositoryRoot (Get-Location).Path
    $repoReal = Get-IrodoriStudioResolvedPath $repo
    $root = Get-IrodoriStudioFullPath $RuntimeRoot $repo
    if (-not (Test-Path -LiteralPath $root -PathType Container)) {
        throw "The repo-owned Python runtime is missing: $root. Run scripts/python-runtime.ps1 -Action Setup with the verified local mirror."
    }
    $rootReal = Get-IrodoriStudioResolvedPath $root
    $repoPrefix = $repoReal.TrimEnd("\", "/") + [System.IO.Path]::DirectorySeparatorChar
    if (-not $rootReal.StartsWith($repoPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "The repo-owned Python runtime directory resolves outside the repository: $rootReal"
    }

    $base = Join-Path $root $script:IrodoriStudioPythonBaseName
    if (-not (Test-Path -LiteralPath $base -PathType Container)) {
        throw "The repo-owned Python $($script:IrodoriStudioPythonVersion) runtime is missing: $base. Run scripts/python-runtime.ps1 -Action Setup with the verified local mirror."
    }
    $baseReal = Get-IrodoriStudioResolvedPath $base
    $expectedBaseReal = Join-Path $rootReal $script:IrodoriStudioPythonBaseName
    if (-not (Test-IrodoriStudioSamePath $baseReal $expectedBaseReal)) {
        throw "The Python base directory resolves to an unexpected target. Expected $expectedBaseReal, got $baseReal."
    }

    $basePython = Join-Path $base "python.exe"
    if (-not (Test-Path -LiteralPath $basePython -PathType Leaf)) {
        throw "The repo-owned Python base is incomplete: $basePython"
    }
    $basePythonReal = Get-IrodoriStudioResolvedPath $basePython
    $baseBuildPath = Join-Path $base "BUILD"
    if (-not (Test-Path -LiteralPath $baseBuildPath -PathType Leaf) -or
        (Get-Content -Raw -LiteralPath $baseBuildPath).Trim() -ne $script:IrodoriStudioPythonBuild) {
        throw "The repo-owned Python build must be $($script:IrodoriStudioPythonBuild): $base"
    }
    $baseHash = Get-IrodoriStudioSha256 $basePythonReal
    if ($baseHash -ne $script:IrodoriStudioPythonBaseSha256) {
        throw "The repo-owned Python executable hash does not match the approved build: $basePythonReal ($baseHash)"
    }
    $baseIdentity = Invoke-IrodoriStudioPythonIdentity -Executable $basePythonReal
    if ([string]$baseIdentity.version -ne $script:IrodoriStudioPythonVersion) {
        throw "The repo-owned Python runtime has the wrong version: $($baseIdentity.version) at $basePythonReal"
    }
    if (-not (Test-IrodoriStudioSamePath ([string]$baseIdentity.base_prefix) $baseReal) -or
        -not (Test-IrodoriStudioSamePath ([string]$baseIdentity.prefix) $baseReal)) {
        throw "The repo-owned base Python reports an unexpected prefix: $basePythonReal"
    }

    $uv = Resolve-IrodoriStudioUv -RequestedPath $UvPath -RepositoryRoot $repo
    $uvVersion = Invoke-IrodoriStudioGetUvVersion $uv
    if ($uvVersion -lt [version]"0.13.4") {
        throw "uv $uvVersion is too old to resolve the cached repo-local Python; uv 0.13.4 or newer is required."
    }
    $findArguments = @(
        "python", "find", $script:IrodoriStudioPythonVersion,
        "--no-project", "--managed-python", "--no-python-downloads", "--resolve-links", "--no-config"
    )
    $findPushed = $false
    try {
        Push-Location -LiteralPath $repo
        $findPushed = $true
        $findResult = Invoke-IrodoriStudioWithProcessEnvironment -FilePath $uv -Arguments $findArguments -Environment @{
            UV_PYTHON_INSTALL_DIR = $root
            UV_PYTHON_CPYTHON_BUILD = $script:IrodoriStudioPythonBuild
            UV_PYTHON_DOWNLOADS = "never"
        }
    }
    finally {
        if ($findPushed) { Pop-Location }
    }
    if ($findResult.ExitCode -ne 0) {
        throw "uv could not resolve the exact repo-owned Python $($script:IrodoriStudioPythonVersion): $($findResult.Output)"
    }
    $findOutputLines = @(
        $findResult.Output -split "`r?`n" |
            ForEach-Object { $_.Trim() } |
            Where-Object { $_ -match '(?i)(?:^|[\\/])python\.exe$' }
    )
    $resolvedCandidates = New-Object System.Collections.Generic.List[string]
    foreach ($line in $findOutputLines) {
        $candidate = Get-IrodoriStudioFullPath $line $repo
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            $resolvedCandidates.Add($candidate)
        }
    }
    if ($resolvedCandidates.Count -ne 1) {
        throw "uv python find did not return one existing interpreter path for the pinned runtime.`n$($findResult.Output)"
    }
    $resolvedBasePython = Get-IrodoriStudioResolvedPath $resolvedCandidates[0]
    if (-not (Test-IrodoriStudioSamePath $resolvedBasePython $basePythonReal)) {
        throw "uv resolved Python outside the fixed repo-owned runtime. Expected $basePythonReal, got $resolvedBasePython."
    }

    $resolvedEnvironment = Get-IrodoriStudioFullPath $EnvironmentPath $repo
    $resolvedEnvironmentReal = if (Test-Path -LiteralPath $resolvedEnvironment -PathType Container) {
        Get-IrodoriStudioResolvedPath $resolvedEnvironment
    }
    else {
        $null
    }
    $expectedEnvironmentReal = Join-Path $repoReal $script:IrodoriStudioPythonVenvRelativePath
    if ($null -ne $resolvedEnvironmentReal -and -not (Test-IrodoriStudioSamePath $resolvedEnvironmentReal $expectedEnvironmentReal)) {
        throw "The repo bootstrap environment resolves to an unexpected target. Expected $expectedEnvironmentReal, got $resolvedEnvironmentReal."
    }

    $environmentPython = Join-Path $resolvedEnvironment "Scripts\python.exe"
    $environmentConfig = Join-Path $resolvedEnvironment "pyvenv.cfg"
    $environmentExePresent = Test-Path -LiteralPath $environmentPython -PathType Leaf
    $environmentConfigPresent = Test-Path -LiteralPath $environmentConfig -PathType Leaf
    if ($environmentExePresent -ne $environmentConfigPresent) {
        throw "The fixed repo bootstrap environment is incomplete: $resolvedEnvironment"
    }
    $environmentPresent = $environmentExePresent -and $environmentConfigPresent
    if (-not $environmentPresent -and -not $AllowMissingEnvironment) {
        throw "The fixed repo bootstrap environment is missing: $resolvedEnvironment. Run scripts/python-runtime.ps1 -Action Setup."
    }
    if (-not $environmentPresent -and (Test-Path -LiteralPath $resolvedEnvironment -PathType Container)) {
        $contents = @(Get-ChildItem -Force -LiteralPath $resolvedEnvironment -ErrorAction Stop)
        if ($contents.Count -gt 0) {
            throw "The fixed repo bootstrap environment directory contains unrecognized files: $resolvedEnvironment"
        }
    }

    if ($environmentPresent) {
        $homeLine = Get-Content -LiteralPath $environmentConfig | Where-Object { $_ -match '^\s*home\s*=' } | Select-Object -First 1
        if (-not $homeLine -or $homeLine -notmatch '^\s*home\s*=\s*(.+?)\s*$') {
            throw "The fixed repo bootstrap environment has no valid base runtime in pyvenv.cfg: $environmentConfig"
        }
        $environmentHome = Get-IrodoriStudioFullPath $Matches[1] $repo
        $environmentHomeReal = Get-IrodoriStudioResolvedPath $environmentHome
        if (-not (Test-IrodoriStudioSamePath $environmentHomeReal $baseReal)) {
            throw "The fixed repo bootstrap environment points to a different Python base: $environmentHome"
        }

        $environmentPythonReal = Get-IrodoriStudioResolvedPath $environmentPython
        $environmentIdentity = Invoke-IrodoriStudioPythonIdentity -Executable $environmentPythonReal
        if ([string]$environmentIdentity.version -ne $script:IrodoriStudioPythonVersion) {
            throw "The fixed repo bootstrap environment has the wrong Python version: $($environmentIdentity.version) at $environmentPythonReal"
        }
        $environmentPrefixReal = Get-IrodoriStudioResolvedPath ([string]$environmentIdentity.prefix)
        $environmentBasePrefixReal = Get-IrodoriStudioResolvedPath ([string]$environmentIdentity.base_prefix)
        if (-not (Test-IrodoriStudioSamePath $environmentPrefixReal $resolvedEnvironmentReal) -or
            -not (Test-IrodoriStudioSamePath $environmentBasePrefixReal $baseReal)) {
            throw "The fixed repo bootstrap environment reports an unexpected Python prefix: $environmentPythonReal"
        }
    }

    return [pscustomobject]@{
        RepositoryRoot = $repo
        RuntimeRoot = $root
        RuntimeRootResolved = $rootReal
        BaseDirectory = $base
        BaseDirectoryResolved = $baseReal
        BasePython = $basePython
        ResolvedBasePython = $resolvedBasePython
        EnvironmentPath = $resolvedEnvironment
        EnvironmentPython = $environmentPython
        EnvironmentPresent = $environmentPresent
        PythonVersion = $script:IrodoriStudioPythonVersion
        PythonBuild = $script:IrodoriStudioPythonBuild
        UvPath = $uv
        UvVersion = $uvVersion.ToString()
    }
}

function Resolve-IrodoriStudioManagedBackendPython {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$ManagedRoot,
        [Parameter(Mandatory = $true)][string]$TorchBackend,
        [string]$BackendRevision = ""
    )

    $managedFull = [System.IO.Path]::GetFullPath($ManagedRoot)
    $legacyPython = Join-Path (Join-Path $managedFull ".venv\Scripts") "python.exe"
    if ([string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
        throw "LOCALAPPDATA is required to inspect the managed runtime activation marker."
    }
    $appDataRoot = Join-Path $env:LOCALAPPDATA "Irodori Studio"
    $managedRuntimeParent = Join-Path $appDataRoot "managed-runtimes"
    $runtimeRoot = Join-Path $managedRuntimeParent "Irodori-TTS"
    $markerPath = Join-Path $runtimeRoot "active-runtime.json"
    if (-not (Test-Path -LiteralPath $markerPath -PathType Leaf)) {
        return [pscustomobject]@{
            RuntimeId = "legacy-managed-venv"
            PythonPath = $legacyPython
            EnvironmentPath = (Join-Path $managedFull ".venv")
            Candidate = $false
        }
    }
    $appDataRootReal = Get-IrodoriStudioResolvedPath $appDataRoot
    $managedRuntimeParentReal = Get-IrodoriStudioResolvedPath $managedRuntimeParent
    $rootReal = Get-IrodoriStudioResolvedPath $runtimeRoot
    $expectedRuntimeParent = [System.IO.Path]::GetFullPath((Join-Path $appDataRootReal "managed-runtimes"))
    $expectedRuntimeRoot = [System.IO.Path]::GetFullPath((Join-Path $expectedRuntimeParent "Irodori-TTS"))
    if (-not [string]::Equals($managedRuntimeParentReal.TrimEnd("\", "/"), $expectedRuntimeParent.TrimEnd("\", "/"), [System.StringComparison]::OrdinalIgnoreCase) -or
        -not [string]::Equals($rootReal.TrimEnd("\", "/"), $expectedRuntimeRoot.TrimEnd("\", "/"), [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "The Managed runtime root resolves outside the app-owned LOCALAPPDATA directory."
    }
    $markerReal = Get-IrodoriStudioResolvedPath $markerPath
    if (-not $markerReal.StartsWith($rootReal.TrimEnd("\", "/") + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "The Managed runtime activation marker resolves outside the app-owned runtime directory."
    }

    try {
        $marker = [System.IO.File]::ReadAllText($markerPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
    }
    catch {
        throw "The managed runtime activation marker is invalid: $markerPath. $($_.Exception.Message)"
    }
    $markerProperties = @($marker.PSObject.Properties.Name | Sort-Object)
    $expectedMarkerProperties = @("backendRevision", "manifestSha256", "runtimeId", "schemaVersion", "torchBackend") | Sort-Object
    if (($markerProperties -join "|") -ne ($expectedMarkerProperties -join "|")) {
        throw "The managed runtime activation marker has an unexpected schema: $markerPath"
    }
    if ([int]$marker.schemaVersion -ne 1 -or [string]$marker.runtimeId -ne "cpython-3.11.17-pbs20261021") {
        throw "The managed runtime activation marker selects an unsupported runtime: $markerPath"
    }
    if ([string]$marker.torchBackend -ne $TorchBackend) {
        throw "The active managed runtime profile does not match the selected Torch profile."
    }
    if ([string]::IsNullOrWhiteSpace($BackendRevision) -or
        $BackendRevision -notmatch '^[0-9a-f]{40}$' -or [string]$marker.backendRevision -ne $BackendRevision) {
        throw "The active managed runtime was not validated for the current managed backend revision."
    }
    if ([string]$marker.manifestSha256 -notmatch '^[0-9a-f]{64}$') {
        throw "The managed runtime activation marker has an invalid manifest hash."
    }
    if ($TorchBackend -ne "cu128") {
        throw "The staged Python 3.11.17 candidate is prepared only for the cu128 profile."
    }

    $runtimeId = "cpython-3.11.17-pbs20261021"
    $baseDirectory = Join-Path (Join-Path $runtimeRoot "python") "cpython-3.11.17-windows-x86_64-none"
    $basePython = Join-Path $baseDirectory "python.exe"
    $environmentPath = Join-Path (Join-Path (Join-Path $runtimeRoot "venvs") $runtimeId) $TorchBackend
    $environmentPython = Join-Path (Join-Path $environmentPath "Scripts") "python.exe"
    $manifestPath = Join-Path (Join-Path (Join-Path $runtimeRoot "manifests") $runtimeId) ($TorchBackend + ".json")
    $buildFile = Join-Path $baseDirectory "BUILD"
    $pyvenvConfig = Join-Path $environmentPath "pyvenv.cfg"
    foreach ($requiredPath in @($basePython, $environmentPython, $manifestPath, $buildFile, $pyvenvConfig)) {
        if (-not (Test-Path -LiteralPath $requiredPath -PathType Leaf)) {
            throw "The active managed runtime candidate is incomplete: $requiredPath"
        }
    }
    $baseReal = Get-IrodoriStudioResolvedPath $baseDirectory
    $envReal = Get-IrodoriStudioResolvedPath $environmentPath
    foreach ($resolvedChild in @($baseReal, $envReal)) {
        if (-not $resolvedChild.StartsWith($rootReal.TrimEnd("\", "/") + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw "The active managed runtime resolves outside the app-owned runtime directory: $resolvedChild"
        }
    }
    $basePythonReal = Get-IrodoriStudioResolvedPath $basePython
    $environmentPythonReal = Get-IrodoriStudioResolvedPath $environmentPython
    $manifestReal = Get-IrodoriStudioResolvedPath $manifestPath
    $buildFileReal = Get-IrodoriStudioResolvedPath $buildFile
    $pyvenvConfigReal = Get-IrodoriStudioResolvedPath $pyvenvConfig
    foreach ($resolvedChild in @($basePythonReal, $environmentPythonReal, $manifestReal, $buildFileReal, $pyvenvConfigReal)) {
        if (-not $resolvedChild.StartsWith($rootReal.TrimEnd("\", "/") + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw "An active managed runtime file resolves outside the app-owned runtime directory: $resolvedChild"
        }
    }
    if (-not $basePythonReal.StartsWith($baseReal.TrimEnd("\", "/") + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase) -or
        -not $buildFileReal.StartsWith($baseReal.TrimEnd("\", "/") + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase) -or
        -not $environmentPythonReal.StartsWith($envReal.TrimEnd("\", "/") + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase) -or
        -not $pyvenvConfigReal.StartsWith($envReal.TrimEnd("\", "/") + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "A managed runtime file resolves outside its pinned base or environment directory."
    }
    if ((Get-IrodoriStudioSha256 $manifestPath) -ne [string]$marker.manifestSha256) {
        throw "The managed runtime manifest hash does not match the active marker."
    }
    $manifest = [System.IO.File]::ReadAllText($manifestPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
    $expectedGraphHash = "d7ef7fd9a6fd1ee7697c4f27b2413f5d40b6a1f761150c918203710fc11ea270"
    $expectedArtifactManifestHash = "e67a995f624f432890261fa249ef9ce2ef053e2cea42c8e33b896dc67e9caa27"
    $expectedBackendRevision = "89f9d8fbd4d51ea019867ee1197725ede1df13c5"
    $expectedBaseHash = "796c8c807826a84db23d12c280afa86012d7c12284d05b2382ccb7e41ed3cd31"
    $expectedCaHash = "50f79f98dac192b20dbf73f35c56f0b0c557ab267ff5199d1117cc1180b70785"
    $expectedBadFingerprints = @(
        "7dd78d5f4f13459a83dff9abbba62edbaf6f2d102bf257fd712f4d9f2746ed8d",
        "f2edaaff3d9b701fb4d14c9f285f8c0bad90fc3bcc1fa07d47f4718edaba34a5",
        "d7a7a0fb5d7e2731d771e9484ebcdef71d5f0c3e0a2948782bc83ee0ea699ef4",
        "86a1ecba089c4a8d3bbe2734c612ba341d813e043cf9e8a862cd5c57a36bbe6b"
    )
    $portableArtifactManifest = Join-Path (Join-Path $script:IrodoriStudioRepoRoot "studio_backend") "managed_runtime_artifacts.json"
    if (-not (Test-Path -LiteralPath $portableArtifactManifest -PathType Leaf) -or
        (Get-IrodoriStudioSha256 $portableArtifactManifest) -ne $expectedArtifactManifestHash) {
        throw "The portable managed runtime artifact manifest is missing or has changed."
    }
    if ([int]$manifest.schemaVersion -ne 1 -or [string]$manifest.runtimeId -ne $runtimeId -or
        [string]$manifest.torchBackend -ne $TorchBackend -or [string]$manifest.backendRevision -ne $BackendRevision -or
        [string]$manifest.backendRevision -ne $expectedBackendRevision -or
        [string]$manifest.pythonVersion -ne "3.11.17" -or [string]$manifest.pythonBuild -ne "20261021" -or
        [string]$manifest.baseExecutableSha256 -ne $expectedBaseHash -or
        [string]$manifest.artifactManifestSha256 -ne $expectedArtifactManifestHash -or
        [int]$manifest.packageCount -ne 160 -or [string]$manifest.packageGraphSha256 -ne $expectedGraphHash -or
        [string]$manifest.caBundleSha256 -ne $expectedCaHash -or [int]$manifest.caRootCount -ne 120 -or
        [string]$manifest.tlsVerifyMode -ne "CERT_REQUIRED" -or -not [bool]$manifest.tlsCheckHostname -or
        (@($manifest.rejectedCertificateFingerprintsAbsent) -join "|") -ne ($expectedBadFingerprints -join "|")) {
        throw "The managed runtime candidate manifest does not match the pinned runtime, graph, TLS or profile policy."
    }
    if ((Get-IrodoriStudioSha256 $basePython) -ne $expectedBaseHash) {
        throw "The managed Python base executable hash does not match the pinned PBS runtime."
    }
    if (-not (Test-Path -LiteralPath $buildFile -PathType Leaf) -or
        (Get-Content -Raw -LiteralPath $buildFile).Trim() -ne "20261021" -or
        (Get-IrodoriStudioSha256 $buildFile) -ne [string]$manifest.baseBuildFileSha256) {
        throw "The managed Python base BUILD file does not match the pinned PBS build."
    }
    $homeLine = Get-Content -LiteralPath $pyvenvConfig | Where-Object { $_ -match '^\s*home\s*=' } | Select-Object -First 1
    if (-not $homeLine -or $homeLine -notmatch '^\s*home\s*=\s*(.+?)\s*$') {
        throw "The managed candidate pyvenv.cfg has no base runtime home."
    }
    $homeReal = Get-IrodoriStudioResolvedPath (Get-IrodoriStudioFullPath $Matches[1])
    if (-not [string]::Equals($homeReal.TrimEnd("\", "/"), $baseReal.TrimEnd("\", "/"), [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "The managed candidate venv resolves to an unexpected Python base."
    }
    $includeSystemSite = Get-Content -LiteralPath $pyvenvConfig | Where-Object { $_ -match '^\s*include-system-site-packages\s*=' } | Select-Object -First 1
    if (-not $includeSystemSite -or $includeSystemSite -notmatch '^\s*include-system-site-packages\s*=\s*false\s*$') {
        throw "The managed candidate venv must not include base or user site-packages."
    }

    $probeCode = @'
import certifi, hashlib, importlib.metadata as md, json, re, ssl, sys
from pathlib import Path
canonical = lambda s: re.sub(r"[-_.]+", "-", s).lower()
items = sorted((canonical(d.metadata.get("Name", "")), d.version) for d in md.distributions())
graph = "".join(f"{name}=={version}\n" for name, version in items).encode()
bundle = Path(certifi.where())
context = ssl.create_default_context(cafile=str(bundle))
certs = context.get_ca_certs(binary_form=True)
bad = {"7dd78d5f4f13459a83dff9abbba62edbaf6f2d102bf257fd712f4d9f2746ed8d", "f2edaaff3d9b701fb4d14c9f285f8c0bad90fc3bcc1fa07d47f4718edaba34a5", "d7a7a0fb5d7e2731d771e9484ebcdef71d5f0c3e0a2948782bc83ee0ea699ef4", "86a1ecba089c4a8d3bbe2734c612ba341d813e043cf9e8a862cd5c57a36bbe6b"}
print(json.dumps({"version":".".join(map(str, sys.version_info[:3])), "implementation":sys.implementation.name, "prefix":sys.prefix, "base_prefix":sys.base_prefix, "executable":sys.executable, "ca_bundle_path":str(bundle.resolve()), "distribution_count":len(items), "package_graph_sha256":hashlib.sha256(graph).hexdigest(), "ca_bundle_sha256":hashlib.sha256(bundle.read_bytes()).hexdigest(), "ca_root_count":len(certs), "tls_verify_mode":"CERT_REQUIRED" if context.verify_mode == ssl.CERT_REQUIRED else str(context.verify_mode), "tls_check_hostname":context.check_hostname, "present_bad_fingerprints":sorted(hashlib.sha256(cert).hexdigest() for cert in certs if hashlib.sha256(cert).hexdigest() in bad)}))
'@
    $probeResult = Invoke-IrodoriStudioWithProcessEnvironment -FilePath (Get-IrodoriStudioResolvedPath $environmentPython) -Arguments @("-I", "-B", "-c", $probeCode)
    if ($probeResult.ExitCode -ne 0) {
        throw "Managed runtime Python identity/graph/TLS validation failed with exit code $($probeResult.ExitCode):`n$($probeResult.Output)"
    }
    $identityLine = @($probeResult.Output -split "`r?`n" | Where-Object { $_.TrimStart().StartsWith("{") } | Select-Object -Last 1)
    if ($identityLine.Count -eq 0) { throw "The managed runtime Python returned no identity JSON." }
    try { $identity = $identityLine[0] | ConvertFrom-Json }
    catch { throw "The managed runtime Python returned invalid identity JSON: $($_.Exception.Message)" }
    if ([string]$identity.version -ne "3.11.17" -or [string]$identity.implementation -ne "cpython" -or
        [int]$identity.distribution_count -ne 160 -or [string]$identity.package_graph_sha256 -ne $expectedGraphHash -or
        [string]$identity.ca_bundle_sha256 -ne $expectedCaHash -or [int]$identity.ca_root_count -ne 120 -or
        [string]$identity.tls_verify_mode -ne "CERT_REQUIRED" -or -not [bool]$identity.tls_check_hostname -or
        @($identity.present_bad_fingerprints).Count -ne 0) {
        throw "The staged managed Python failed its version, graph, CA bundle or TLS checks."
    }
    $prefixReal = Get-IrodoriStudioResolvedPath ([string]$identity.prefix)
    $basePrefixReal = Get-IrodoriStudioResolvedPath ([string]$identity.base_prefix)
    $identityExecutableReal = Get-IrodoriStudioResolvedPath ([string]$identity.executable)
    $caBundleReal = Get-IrodoriStudioResolvedPath ([string]$identity.ca_bundle_path)
    if (-not $caBundleReal.StartsWith($envReal.TrimEnd("\", "/") + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "The managed runtime CA bundle resolves outside its app-owned environment."
    }
    if (-not [string]::Equals($prefixReal.TrimEnd("\", "/"), $envReal.TrimEnd("\", "/"), [System.StringComparison]::OrdinalIgnoreCase) -or
        -not [string]::Equals($basePrefixReal.TrimEnd("\", "/"), $baseReal.TrimEnd("\", "/"), [System.StringComparison]::OrdinalIgnoreCase) -or
        -not [string]::Equals($identityExecutableReal.TrimEnd("\", "/"), $environmentPythonReal.TrimEnd("\", "/"), [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "The staged managed Python reports an unexpected environment/base prefix."
    }
    return [pscustomobject]@{
        RuntimeId = $runtimeId
        PythonPath = $environmentPython
        EnvironmentPath = $environmentPath
        Candidate = $true
        ManifestSha256 = [string]$marker.manifestSha256
    }
}

function Install-IrodoriStudioPythonBase {
    param(
        [Parameter(Mandatory = $true)][string]$UvPath,
        [Parameter(Mandatory = $true)][string]$RepositoryRoot,
        [Parameter(Mandatory = $true)][string]$MirrorRoot
    )
    $uvVersion = Invoke-IrodoriStudioGetUvVersion $UvPath
    if ($uvVersion -lt [version]"0.13.5") {
        throw "Cold provisioning Python $($script:IrodoriStudioPythonVersion)+$($script:IrodoriStudioPythonBuild) requires uv 0.13.5 or newer; selected uv is $uvVersion."
    }

    $mirror = Get-IrodoriStudioFullPath $MirrorRoot $RepositoryRoot
    if (-not (Test-Path -LiteralPath $mirror -PathType Container)) {
        throw "The selected local Python mirror does not exist: $mirror"
    }
    $archive = Join-Path (Join-Path $mirror $script:IrodoriStudioPythonBuild) $script:IrodoriStudioPythonArchiveName
    if (-not (Test-Path -LiteralPath $archive -PathType Leaf)) {
        throw "The verified official Python archive is missing from the local mirror at <mirror>\$($script:IrodoriStudioPythonBuild)\$($script:IrodoriStudioPythonArchiveName): $archive"
    }
    $archiveHash = Get-IrodoriStudioSha256 $archive
    if ($archiveHash -ne $script:IrodoriStudioPythonArchiveSha256) {
        throw "The local Python archive hash does not match the approved official archive: $archive ($archiveHash)"
    }

    $runtimeRoot = Get-IrodoriStudioFullPath ".runtime\python" $RepositoryRoot
    $mirrorUri = [System.Uri]::new($mirror.TrimEnd([char[]]@("\", "/")) + "\").AbsoluteUri
    $arguments = @(
        "python", "install", $script:IrodoriStudioPythonVersion,
        "--install-dir", $runtimeRoot,
        "--no-bin", "--no-registry", "--no-config", "--no-cache",
        "--mirror", $mirrorUri
    )
    $null = Invoke-IrodoriStudioRequireUvSuccess -Executable $UvPath -Arguments $arguments -Operation "uv Python runtime installation" -Environment @{
        UV_PYTHON_CPYTHON_BUILD = $script:IrodoriStudioPythonBuild
        UV_PYTHON_INSTALL_DIR = $runtimeRoot
        UV_PYTHON_DOWNLOADS = "automatic"
        UV_PYTHON_DOWNLOADS_JSON_URL = $null
    }
}

function Sync-IrodoriStudioPythonEnvironment {
    param([Parameter(Mandatory = $true)][psobject]$RuntimeInfo)
    $arguments = @(
        "sync", "--locked", "--python", [string]$RuntimeInfo.ResolvedBasePython,
        "--no-python-downloads", "--link-mode", "copy", "--no-build", "--no-config",
        "--default-index", "https://pypi.org/simple"
    )
    $environment = @{
        UV_PROJECT_ENVIRONMENT = [string]$RuntimeInfo.EnvironmentPath
        UV_PYTHON = [string]$RuntimeInfo.ResolvedBasePython
        UV_PYTHON_INSTALL_DIR = [string]$RuntimeInfo.RuntimeRoot
        UV_PYTHON_DOWNLOADS = "never"
        UV_DEFAULT_INDEX = "https://pypi.org/simple"
        UV_INDEX_URL = "https://pypi.org/simple"
        UV_INDEX = $null
        UV_EXTRA_INDEX_URL = $null
        UV_INSECURE_HOST = $null
        UV_NO_VERIFY_HOSTS = $null
    }
    $pushed = $false
    try {
        Push-Location -LiteralPath $RuntimeInfo.RepositoryRoot
        $pushed = $true
        $null = Invoke-IrodoriStudioRequireUvSuccess -Executable $RuntimeInfo.UvPath -Arguments $arguments -Environment $environment -Operation "uv sync --locked"

        $checkArguments = @("pip", "check", "--python", [string]$RuntimeInfo.EnvironmentPython, "--no-config")
        $null = Invoke-IrodoriStudioRequireUvSuccess -Executable $RuntimeInfo.UvPath -Arguments $checkArguments -Environment $environment -Operation "uv pip check"
    }
    finally {
        if ($pushed) { Pop-Location }
    }
}

function Invoke-IrodoriStudioPythonSetup {
    [CmdletBinding()]
    param(
        [string]$UvPath = "",
        [string]$MirrorRoot = "",
        [string]$RepositoryRoot = $script:IrodoriStudioRepoRoot
    )

    $repo = Get-IrodoriStudioFullPath $RepositoryRoot (Get-Location).Path
    $uv = Resolve-IrodoriStudioUv -RequestedPath $UvPath -RepositoryRoot $repo
    $runtimeRoot = Join-Path $repo ".runtime\python"
    $baseDirectory = Join-Path $runtimeRoot $script:IrodoriStudioPythonBaseName
    $basePython = Join-Path $baseDirectory "python.exe"

    if (-not (Test-Path -LiteralPath $baseDirectory -PathType Container)) {
        if ([string]::IsNullOrWhiteSpace($MirrorRoot)) {
            throw "The repo-owned Python runtime is missing. Stage the approved official archive in an ignored local mirror and run scripts/python-runtime.ps1 -Action Setup -MirrorRoot <mirror>."
        }
        Install-IrodoriStudioPythonBase -UvPath $uv -RepositoryRoot $repo -MirrorRoot $MirrorRoot
    }
    elseif (-not (Test-Path -LiteralPath $basePython -PathType Leaf)) {
        throw "The repo-owned Python base directory is incomplete; refusing to replace it: $baseDirectory"
    }

    $runtime = Get-IrodoriStudioPythonRuntime -UvPath $uv -RepositoryRoot $repo -AllowMissingEnvironment
    Sync-IrodoriStudioPythonEnvironment -RuntimeInfo $runtime
    return (Get-IrodoriStudioPythonRuntime -UvPath $uv -RepositoryRoot $repo)
}

function Invoke-IrodoriStudioPythonRun {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [string]$UvPath = "",
        [string]$RepositoryRoot = $script:IrodoriStudioRepoRoot
    )
    if ($Arguments.Count -eq 0) {
        throw "Pass Python arguments with -PythonArguments, for example -PythonArguments @('-m','pytest','tests')."
    }
    $runtime = Get-IrodoriStudioPythonRuntime -UvPath $UvPath -RepositoryRoot $RepositoryRoot
    $result = Invoke-IrodoriStudioWithProcessEnvironment -FilePath $runtime.EnvironmentPython -Arguments (@("-B") + $Arguments) -Environment @{
        PYTHONDONTWRITEBYTECODE = "1"
    }
    if (-not [string]::IsNullOrWhiteSpace($result.Output)) {
        Write-Host $result.Output
    }
    if ($result.ExitCode -ne 0) {
        throw "The repo-local Python command failed with exit code $($result.ExitCode).`n$($result.Output)"
    }
}

if ($Action -eq "Setup") {
    $runtime = Invoke-IrodoriStudioPythonSetup -UvPath $UvPath -MirrorRoot $MirrorRoot
    Write-Output "Irodori Studio Python $($runtime.PythonVersion) (PBS $($runtime.PythonBuild)) is ready at $($runtime.EnvironmentPath)."
}
elseif ($Action -eq "Inspect") {
    Get-IrodoriStudioPythonRuntime -UvPath $UvPath |
        Select-Object PythonVersion, PythonBuild, BaseDirectory, ResolvedBasePython, EnvironmentPath, EnvironmentPython, UvVersion
}
elseif ($Action -eq "Run") {
    Invoke-IrodoriStudioPythonRun -Arguments $PythonArguments -UvPath $UvPath
}
