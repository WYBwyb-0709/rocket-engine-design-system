@echo off
cd /d "%~dp0"
set "PY=..\.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo [ERROR] venv python not found: %PY%
    echo Please create the environment first - see README.md section 1:
    echo     python -m venv .venv
    echo     .venv\Scripts\python -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
    pause
    exit /b 1
)
"%PY%" launch.py
if errorlevel 1 pause
