@echo off
setlocal
set "PATH=C:\Users\Administrator\ffmpeg-dl\bin;%PATH%"
set "PYTHONUTF8=1"
set "PYTHON=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not exist "%PYTHON%" set "PYTHON=python"
REM Usage:
REM   hunyuan-icon-gen\run.cmd plan "<script_or_srt_or_beats>" "<out_icon_plan.json>" [--max 4]
REM   hunyuan-icon-gen\run.cmd alpha "<raw_icon.jpg>" "<transparent_icon.png>" [--bg black]
if /I "%~1"=="plan" (
  shift
  "%PYTHON%" "%~dp0plan_icons.py" %*
  exit /b %errorlevel%
)
if /I "%~1"=="alpha" (
  shift
  "%PYTHON%" "%~dp0remove_bg.py" %*
  exit /b %errorlevel%
)
echo Usage: run.cmd plan ^<input^> ^<out.json^> ^| alpha ^<raw_img^> ^<out_rgba.png^>
exit /b 1
