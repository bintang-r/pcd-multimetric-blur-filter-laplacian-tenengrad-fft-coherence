@echo off
cd /d "%~dp0"
start "" pythonw run.py
if errorlevel 1 (
    python run.py
    pause
)
