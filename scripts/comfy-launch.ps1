# Shared launcher: AI Studio's interpreter is separate from ComfyUI's output layout.
function Get-StudioSettings {
    param([string]$StudioDir)
    $configPath = Join-Path $StudioDir 'config.json'
    $cfg = [pscustomobject]@{}
    if (Test-Path -LiteralPath $configPath) {
        try { $cfg = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json }
        catch { throw "config.json 解析失败: $($_.Exception.Message)" }
    }
    return $cfg
}

function Get-StudioComfyUrl {
    param($Config)
    if ($env:COMFY_URL) { return $env:COMFY_URL.TrimEnd('/') }
    if ($Config.comfy_url) { return ([string]$Config.comfy_url).TrimEnd('/') }
    return ''
}

function Find-ActiveComfyPython {
    param([string]$ComfyUrl)
    try {
        if ($ComfyUrl) {
            $uri = [Uri]$ComfyUrl
            if (-not $uri.IsLoopback -or $uri.Scheme -notin @('http','https') -or $uri.UserInfo) { return }
            $listeners = @(Get-NetTCPConnection -State Listen -LocalPort $uri.Port -ErrorAction Stop)
        } else {
            # Desktop can use an alternate port. Inspect actual listening Python
            # main.py processes, not arbitrary ports or unrelated applications.
            $processIds = @(Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction Stop |
                Where-Object { ([string]$_.CommandLine) -match '(?i)main\.py(?:["\s]|$)' } |
                Select-Object -ExpandProperty ProcessId)
            if (-not $processIds.Count) { return }
            $listeners = @(Get-NetTCPConnection -State Listen -ErrorAction Stop |
                Where-Object { $_.OwningProcess -in $processIds })
        }
        $paths = @($listeners | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object {
            $proc = Get-CimInstance -ClassName Win32_Process -Filter ('ProcessId=' + $_) -ErrorAction Stop
            $exe = [string]$proc.ExecutablePath
            if ($exe -and (Split-Path -Leaf $exe) -ieq 'python.exe' -and
                ([string]$proc.CommandLine) -match '(?i)main\.py(?:["\s]|$)' -and
                (Test-Path -LiteralPath $exe -PathType Leaf)) { $exe }
        } | Sort-Object -Unique)
        if ($paths.Count -eq 1) { return $paths[0] }
    } catch { return } # unavailable CIM is a diagnostic limitation, not a reason to choose another service
}

function Find-PythonInLayout {
    param([string]$Root)
    if ([string]::IsNullOrWhiteSpace($Root) -or -not (Test-Path -LiteralPath $Root -PathType Container)) { return }
    $rootPath = (Resolve-Path -LiteralPath $Root).Path
    # Require actual ComfyUI source markers rather than trusting a folder name.
    $source = $rootPath
    if (-not (Test-Path -LiteralPath (Join-Path $source 'main.py') -PathType Leaf)) {
        $source = Join-Path $rootPath 'ComfyUI'
    }
    if (-not (Test-Path -LiteralPath (Join-Path $source 'main.py') -PathType Leaf) -or
        -not (Test-Path -LiteralPath (Join-Path $source 'folder_paths.py') -PathType Leaf)) { return }
    $package = Split-Path -Parent $source
    foreach ($candidate in @(
        (Join-Path $source '.venv\Scripts\python.exe'),
        (Join-Path $source 'venv\Scripts\python.exe'),
        (Join-Path $package 'python_embeded\python.exe'),
        (Join-Path $package 'python\python.exe')
    )) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { $candidate }
    }
}

function Find-StudioPython {
    param($Config, [string]$ComfyUrl)
    # Existing aki_python remains an explicit interpreter setting; newer users
    # can use an independent studio_python, including a plain venv.
    $chosen = @($Config.studio_python, $env:COMFY_PYTHON, $Config.aki_python) |
        Where-Object { -not [string]::IsNullOrWhiteSpace($_) } | Select-Object -First 1
    if ($chosen) {
        if (-not [IO.Path]::IsPathRooted($chosen) -or -not (Test-Path -LiteralPath $chosen -PathType Leaf)) {
            throw "已配置的 Python 不存在或不是绝对路径: $chosen"
        }
        return (Resolve-Path -LiteralPath $chosen).Path
    }
    $active = Find-ActiveComfyPython $ComfyUrl
    if ($active) { return $active }
    $knownRoot = @($env:COMFY_ROOT, $env:COMFYUI_ROOT, $Config.comfy_root) |
        Where-Object { -not [string]::IsNullOrWhiteSpace($_) } | Select-Object -First 1
    if ($knownRoot) {
        $found = @(Find-PythonInLayout $knownRoot | Sort-Object -Unique)
        if ($found.Count -eq 1) { return $found[0] }
    }
    # The helper Python need not be ComfyUI's interpreter at all.
    $system = @(Get-Command python.exe -CommandType Application -All -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notmatch '\\WindowsApps\\' -and (Test-Path -LiteralPath $_.Source -PathType Leaf) } |
        Select-Object -ExpandProperty Source -Unique)
    if ($system.Count -gt 0) { return $system[0] }
    # Bounded standard install-folder search, never recurse through the disk.
    $desktopInstalls = @()
    if ($env:LOCALAPPDATA) { $desktopInstalls += (Join-Path $env:LOCALAPPDATA 'Comfy-Desktop\ComfyUI-Installs') }
    $desktopInstalls += (Join-Path $HOME 'ComfyUI-Installs')
    foreach ($drive in @('C','D','E','F','G')) { $desktopInstalls += "${drive}:\Comfy-Desktop\ComfyUI-Installs" }
    $roots = @(foreach ($drive in @('C','D','E','F','G')) {
        $disk = "${drive}:\"
        if (Test-Path -LiteralPath $disk) {
            Get-ChildItem -LiteralPath $disk -Directory -Filter 'ComfyUI*' -ErrorAction SilentlyContinue |
                Select-Object -ExpandProperty FullName
        }
    }) + @((Join-Path $HOME 'ComfyUI'))
    if ($env:LOCALAPPDATA) {
        $roots += @((Join-Path $env:LOCALAPPDATA 'ComfyUI'),(Join-Path $env:LOCALAPPDATA 'Programs\ComfyUI'))
    }
    $roots += @(foreach ($install in $desktopInstalls) {
        if (Test-Path -LiteralPath $install -PathType Container) {
            Get-ChildItem -LiteralPath $install -Directory -ErrorAction SilentlyContinue |
                Select-Object -ExpandProperty FullName
        }
    })
    $found = @($roots | Sort-Object -Unique | ForEach-Object { Find-PythonInLayout $_ } | Sort-Object -Unique)
    if ($found.Count -eq 1) { return $found[0] }
    if ($found.Count -gt 1) { throw '发现多个 Python 环境且未能确定当前服务，请在 config.json 配置 studio_python。' }
    throw '未找到 Python，请安装独立 Python 或在 config.json 填写 studio_python。'
}

function Invoke-StudioModule {
    param([string]$StudioDir, [string]$Module, [string[]]$ModuleArgs = @())
    try {
        $cfg = Get-StudioSettings $StudioDir
        $url = Get-StudioComfyUrl $cfg
        $python = Find-StudioPython $cfg $url
        $OutputEncoding = [System.Text.Encoding]::UTF8
        [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
        if ($url) { $env:COMFY_URL = $url }
        $env:PYTHONUNBUFFERED = '1'
        $env:PYTHONIOENCODING = 'utf-8'
        $oldPythonPath = $env:PYTHONPATH
        $env:PYTHONPATH = Join-Path $StudioDir 'src'
        Push-Location -LiteralPath $StudioDir
        try {
            & $python -m $Module @ModuleArgs | Out-Host
            $exitCode = $LASTEXITCODE
        } finally { Pop-Location; $env:PYTHONPATH = $oldPythonPath }
        if ($null -eq $exitCode) { $exitCode = 0 }
        return $exitCode
    } catch {
        Write-Host "[错误] $($_.Exception.Message)" -ForegroundColor Red
        return 1
    }
}
