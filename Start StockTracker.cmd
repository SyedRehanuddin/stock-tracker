@echo off
pwsh -NoLogo -NoProfile -File "%~dp0tools\start_website.ps1"
if errorlevel 1 pause
