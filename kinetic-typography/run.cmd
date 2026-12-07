@echo off
setlocal
REM Deterministic Win 11 entrypoint for Pure Kinetic Typography (100% transparent ProRes 4444 .mov)
REM Usage: kinetic-typography\run.cmd "<beats_plan.json>" "<output_dir>" [--preview]
python "%~dp0validate_beats.py" "%~1" || exit /b 1
node "%~dp0render_kinetic.mjs" %*
