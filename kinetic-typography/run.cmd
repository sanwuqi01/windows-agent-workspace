@echo off
setlocal
set "PATH=C:\Users\Administrator\ffmpeg-dl\bin;%PATH%"
set "PYTHONUTF8=1"
set "PYTHON=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not exist "%PYTHON%" set "PYTHON=python"
set "NODE=%USERPROFILE%\.dsh\dsh-runtimes\dsh-next-primary-runtime\dependencies\node\bin\node.exe"
if not exist "%NODE%" set "NODE=node"
REM Deterministic Win 11 entrypoint for Pure Kinetic Typography (100% transparent ProRes 4444 .mov)
REM Usage: kinetic-typography\run.cmd "<beats_plan.json>" "<output_dir>" [--per-beat] [--preview]
"%PYTHON%" "%~dp0validate_beats.py" "%~1" || exit /b 1
"%NODE%" "%~dp0render_kinetic.mjs" %*
exit /b %errorlevel%
