@echo off
chcp 65001 >nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0检测ComfyUI.ps1" %*
exit /b %ERRORLEVEL%
