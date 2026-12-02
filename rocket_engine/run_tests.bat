@echo off
cd /d "%~dp0"
set "PY=..\.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo [ERROR] venv python not found: %PY%
    echo Please create the environment first - see README.md section 1.
    pause
    exit /b 1
)
"%PY%" -m pytest tests -q
pause
