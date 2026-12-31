@echo off
rem MoAI Word add-in (install). Double-click to run. No administrator rights needed.
if not exist "%~dp0moai_addin_setup.ps1" (
  echo Unzip all files into one folder first, then run again.
  pause
  exit /b 1
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0moai_addin_setup.ps1" -Action install
set RESULT=%ERRORLEVEL%
if not "%1"=="nopause" pause
exit /b %RESULT%
