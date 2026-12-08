@echo off
setlocal
set "PATH=C:\Users\Administrator\ffmpeg-dl\bin;%PATH%"
set "PYTHONUTF8=1"
set "PYTHON=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not exist "%PYTHON%" set "PYTHON=python"
REM Usage:
REM   hunyuan-icon-gen\run.cmd compile  "<icon_brief.json>" "<icon_placements.json>" [--avoid-ranges "<ranges.json>"] [--kinetic-manifest "<kinetic_manifest.json>"]
REM   hunyuan-icon-gen\run.cmd plan     "<script_or_srt_or_beats>" [out.json|-] [--max 4]
REM   hunyuan-icon-gen\run.cmd generate "<icon_plan.json>" --cache-dir "<work>\icons_cache" [--out-manifest "<work>\icons_manifest.json"]
REM   hunyuan-icon-gen\run.cmd alpha    "<raw_icon.jpg>" "<transparent_icon.png>" [--bg black]
REM   hunyuan-icon-gen\run.cmd inject   "<placements.json>" --cache-dir "<work>\icons_cache" --draft "<draft_content.json>" [--auto-generate] [--shared-cache "<shared>"]
"%PYTHON%" "%~dp0cli.py" %*
exit /b %errorlevel%
