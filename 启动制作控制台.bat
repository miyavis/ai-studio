@echo off
chcp 65001 >nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\启动制作控制台.ps1" %*
exit /b %ERRORLEVEL%
