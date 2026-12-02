@echo off
setlocal
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-Windows.ps1" %*
set "result=%ERRORLEVEL%"
if "%~1"=="" if not "%result%"=="0" pause
exit /b %result%
