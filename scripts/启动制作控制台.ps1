param(
    [Parameter(Position=0)][string]$ProjectsRoot = "",
    [int]$Port = 8765
)
$StudioDir = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot 'comfy-launch.ps1')
$moduleArgs = @('--port', [string]$Port)
if (-not [string]::IsNullOrWhiteSpace($ProjectsRoot)) {
    $moduleArgs += @('--projects-root', $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ProjectsRoot))
}
Write-Host "本地制作控制台：http://127.0.0.1:$Port（启动成功后在浏览器打开）"
exit (Invoke-StudioModule -StudioDir $StudioDir -Module 'ai_studio.cli.workbench' -ModuleArgs $moduleArgs)
