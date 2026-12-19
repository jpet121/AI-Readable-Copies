@echo off
setlocal DisableDelayedExpansion
title AI-Readable Copies - Clean completed batch
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  echo Install Python 3.12. Read .tasker\docs\SETUP.md.
  pause
  exit /b 20
)
py -3.12 -B -X utf8 ".tasker\scripts\launch.py" clean --interactive
set "tasker_result=%errorlevel%"
echo.
pause
exit /b %tasker_result%
