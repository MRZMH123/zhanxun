@echo off
setlocal
cd /d "%~dp0"
if not exist "%~dp0runtime\python.exe" goto source
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-zhanxun.ps1" -Portable
if errorlevel 1 pause
exit /b

:source
"%~dp0start-zhanxun.cmd"
