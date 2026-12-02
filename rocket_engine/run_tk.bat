@echo off
cd /d "%~dp0"
set "PY=..\.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo [ERROR] venv python not found: %PY%
    pause
    exit /b 1
)
echo Tk fallback UI - the new HTML interface is started by run_gui.bat
"%PY%" user.py
if errorlevel 1 pause
