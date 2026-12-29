# The default action is offline. Never start or discover a ComfyUI process.
$ErrorActionPreference = 'Stop'
$studio = Split-Path -Parent $PSScriptRoot
$python = @(
    (Join-Path $studio '.venv\Scripts\python.exe')
    (Join-Path $HOME '.venvs\ai-studio-workbench\Scripts\python.exe')
    $env:COMFY_PYTHON
) | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) } | Select-Object -First 1
if (-not $python) { $python = (Get-Command python -CommandType Application -ErrorAction Stop).Source }
$oldPath = $env:PYTHONPATH
try {
    $env:PYTHONPATH = Join-Path $studio 'src'
    & $python -B -X utf8 -m ai_studio.cli.identity_study @args
    $code = $LASTEXITCODE
} finally {
    $env:PYTHONPATH = $oldPath
}
exit $code
