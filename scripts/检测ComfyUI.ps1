param([string]$Workflow = "", [switch]$Json)
$StudioDir = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot 'comfy-launch.ps1')
$moduleArgs = @()
if ($Workflow) {
    $moduleArgs += @('--workflow', $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Workflow))
}
if ($Json) { $moduleArgs += '--json' }
exit (Invoke-StudioModule -StudioDir $StudioDir -Module 'ai_studio.cli.comfy_doctor' -ModuleArgs $moduleArgs)
