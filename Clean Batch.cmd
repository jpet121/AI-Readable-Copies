@echo off
setlocal
cd /d "%~dp0" || exit /b 20
where py >nul 2>nul
if errorlevel 1 goto fallback
call py -3.12 -B -X utf8 .tasker\scripts\launch.py clean --interactive
goto done
:fallback
python -B -X utf8 .tasker\scripts\launch.py clean --interactive
:done
set "status=%errorlevel%"
pause
exit /b %status%
