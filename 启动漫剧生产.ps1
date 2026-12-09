param(
    [Parameter(Position = 0)]
    [string]$TargetDir = ""
)

# ================= 配置区（新）：全部改为自动探测，不再写死路径 =================
# 查找顺序：config.json -> 环境变量 COMFY_PYTHON -> C~G 盘自动扫描 ComfyUI-aki*\python\python.exe
$StudioDir  = $PSScriptRoot
$ConfigPath = Join-Path $StudioDir 'config.json'
$AkiPython  = ''
$ComfyUrl   = 'http://127.0.0.1:8188'

if (Test-Path -LiteralPath $ConfigPath) {
    try {
        $cfg = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($cfg.aki_python)   { $AkiPython = $cfg.aki_python }
        if ($cfg.comfy_url)    { $ComfyUrl  = $cfg.comfy_url }
    } catch {
        Write-Host "[警告] config.json 解析失败，改用自动探测：$($_.Exception.Message)" -ForegroundColor Yellow
    }
}

if ([string]::IsNullOrWhiteSpace($AkiPython)) { $AkiPython = $env:COMFY_PYTHON }

if ([string]::IsNullOrWhiteSpace($AkiPython) -or -not (Test-Path -LiteralPath $AkiPython)) {
    foreach ($drv in @('E','D','C','F','G')) {
        $root = "${drv}:\"
        if (-not (Test-Path -LiteralPath $root)) { continue }
        $hit = Get-ChildItem -LiteralPath $root -Directory -Filter 'ComfyUI-aki*' -ErrorAction SilentlyContinue |
               ForEach-Object { Join-Path $_.FullName 'python\python.exe' } |
               Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
        if ($hit) { $AkiPython = $hit; break }
    }
}

if ([string]::IsNullOrWhiteSpace($AkiPython) -or -not (Test-Path -LiteralPath $AkiPython)) {
    Write-Host "[错误] 没找到秋叶整合包的 python.exe" -ForegroundColor Red
    Write-Host "请在本目录的 config.json 里填写 aki_python，例如：" -ForegroundColor Yellow
    Write-Host '  "aki_python": "E:\\ComfyUI-aki-v3.2\\python\\python.exe"' -ForegroundColor Yellow
    if ([Environment]::UserInteractive -and -not [Console]::IsInputRedirected) { Read-Host "按回车键退出..." }
    exit 1
}
# ==============================================================================

$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:COMFY_URL          = $ComfyUrl
$env:PYTHONUNBUFFERED   = '1'
$env:PYTHONIOENCODING   = 'utf-8'

$ScriptPath = Join-Path $StudioDir 'run_comic.py'

if ([string]::IsNullOrWhiteSpace($TargetDir)) {
    & $AkiPython $ScriptPath
} else {
    & $AkiPython $ScriptPath $TargetDir
}
$exitCode = $LASTEXITCODE
if ($null -eq $exitCode) { $exitCode = 0 }
exit $exitCode