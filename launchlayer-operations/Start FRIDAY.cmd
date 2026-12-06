@echo off
cd /d "%~dp0"
start "" pythonw -B friday.py
timeout /t 2 /nobreak >nul
start "" http://127.0.0.1:8769/
