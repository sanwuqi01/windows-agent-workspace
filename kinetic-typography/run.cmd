@echo off
setlocal
set "PATH=C:\Users\Administrator\ffmpeg-dl\bin;%PATH%"
set "PYTHONUTF8=1"
set "PYTHON=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not exist "%PYTHON%" set "PYTHON=python"
set "NODE=%USERPROFILE%\.dsh\dsh-runtimes\dsh-next-primary-runtime\dependencies\node\bin\node.exe"
if not exist "%NODE%" set "NODE=node"
REM Deterministic Win 11 entrypoint for Pure Kinetic Typography (default: straight-alpha PNG .mov; optional: --prores-mov / --black-mp4)
REM Usage: kinetic-typography\run.cmd "<beats_plan.json>" "<output_dir>" [--per-beat] [--workers N] [--preview] [--black-mp4] [--prores-mov]
"%PYTHON%" "%~dp0validate_beats.py" "%~1" || exit /b 1
"%NODE%" "%~dp0render_kinetic.mjs" %*
exit /b %errorlevel%
