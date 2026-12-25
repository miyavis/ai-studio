param([Parameter(Position=0)][string]$TargetDir = "")
$StudioDir = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot 'comfy-launch.ps1')
$moduleArgs = @()
if (-not [string]::IsNullOrWhiteSpace($TargetDir)) {
    $moduleArgs += $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($TargetDir)
}
exit (Invoke-StudioModule -StudioDir $StudioDir -Module 'ai_studio.cli.run_comic' -ModuleArgs $moduleArgs)
