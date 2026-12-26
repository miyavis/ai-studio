param([Parameter(Position=0)][string]$TargetDir = "", [string]$RunId = "")
$StudioDir = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot 'comfy-launch.ps1')
$moduleArgs = @()
if (-not [string]::IsNullOrWhiteSpace($TargetDir)) {
    $moduleArgs += $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($TargetDir)
}
if (-not [string]::IsNullOrWhiteSpace($RunId)) {
    if ([string]::IsNullOrWhiteSpace($TargetDir)) { throw "显式运行必须同时指定工程目录。" }
    $moduleArgs += @('--run-id', $RunId)
}
exit (Invoke-StudioModule -StudioDir $StudioDir -Module 'ai_studio.cli.run_comic' -ModuleArgs $moduleArgs)
