@echo off
setlocal
set "PYTHONUTF8=1"
set "PYTHON=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not exist "%PYTHON%" set "PYTHON=python"
REM Usage:
REM   kinetic-sfx\run.cmd "<kinetic_manifest.json>" --plan-out "<sfx_plan.json>" [--draft "<draft_content.json>"] [--check-files]
"%PYTHON%" "%~dp0attach_sfx.py" %*
exit /b %errorlevel%
