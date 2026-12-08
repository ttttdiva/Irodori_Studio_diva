# Synthetic fixture for start-studio.ps1: extracts ONLY the two managed-sync helpers via the
# PowerShell AST (start-studio.ps1 is never dot-sourced or run) and checks them.
# Exits non-zero on a parse error, a missing helper or any fixture mismatch.
param([Parameter(Mandatory = $true)][string]$Script)
$ErrorActionPreference = "Stop"
$names = @("Get-ManagedSecurityUpgradeArguments", "Test-ManagedBackendSyncTarget")
$errors = $null
$tokens = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Script, [ref]$tokens, [ref]$errors)
if ($errors.Count -gt 0) { Write-Output "ParseErrors=$($errors.Count)"; exit 2 }
$functions = $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -in $names }, $true)
foreach ($name in $names) {
    if (@($functions | Where-Object { $_.Name -eq $name }).Count -ne 1) { Write-Output "MissingHelper=$name"; exit 3 }
}
foreach ($function in $functions) { . ([scriptblock]::Create($function.Extent.Text)) }

$expectedArguments = "--upgrade-package|certifi>=2026.10.19|--upgrade-package|Brotli>=1.2.1"
$actualArguments = (Get-ManagedSecurityUpgradeArguments) -join "|"
if ($actualArguments -ne $expectedArguments) { Write-Output "ArgumentsMismatch=$actualArguments"; exit 4 }

$managed = "C:\fx\Local\Irodori Studio\backends\Irodori-TTS"
$external = "C:\fx\ext\Irodori-TTS"
$managedConfig = [pscustomobject]@{ backendMode = "managed" }
$externalConfig = [pscustomobject]@{ backendMode = "external" }
$cases = @(
    @("managed config + managed path", $managedConfig, $managed, $managed, $false, "", $true),
    @("managed config + case/trailing slash", $managedConfig, ($managed.ToUpper() + "\"), $managed, $false, "", $true),
    @("managed config + external resolved path", $managedConfig, $external, $managed, $false, "", $false),
    @("external config + managed path", $externalConfig, $managed, $managed, $false, "", $false),
    @("no config", $null, $managed, $managed, $false, "", $false),
    @("-Configure", $managedConfig, $managed, $managed, $true, $managed, $false),
    @("explicit external -IrodoriPath", $managedConfig, $managed, $managed, $false, $external, $false),
    @("explicit -IrodoriPath equal to managed", $managedConfig, $managed, $managed, $false, $managed, $true),
    @("empty resolved path", $managedConfig, "", $managed, $false, "", $false)
)
$failures = 0
foreach ($case in $cases) {
    $result = Test-ManagedBackendSyncTarget $case[1] $case[2] $case[3] $case[4] $case[5]
    $ok = ($result -eq $case[6])
    if (-not $ok) { $failures++ }
    Write-Output ("{0,-42} -> {1} expected {2} {3}" -f $case[0], $result, $case[6], $(if ($ok) { "OK" } else { "NG" }))
}
Write-Output "Cases=$($cases.Count) Failures=$failures"
if ($failures -gt 0) { exit 5 }
exit 0
