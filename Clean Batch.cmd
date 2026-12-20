@echo off
setlocal DisableDelayedExpansion
title AI-Readable Copies - Clean completed batch
cd /d "%~dp0"
set "runner=py -3.12"
py -3.12 -I -B -c "import sys; sys.exit(sys.version_info[:2] != (3, 12))" >nul 2>nul
if not errorlevel 1 goto run
python -I -B -c "import sys; sys.exit(sys.version_info[:2] != (3, 12))" >nul 2>nul
if errorlevel 1 (
  echo Make Python 3.12 available through py or python. Read .tasker\docs\SETUP.md.
  pause
  exit /b 20
)
set "runner=python"
:run
%runner% -B -X utf8 ".tasker\scripts\launch.py" clean --interactive
set "tasker_result=%errorlevel%"
echo.
pause
exit /b %tasker_result%
