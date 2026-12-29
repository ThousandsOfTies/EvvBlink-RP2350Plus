@echo off
cd /d "%~dp0"
python simulate.py start
if errorlevel 1 (pause & exit /b 1)
if not defined EVV_PANEL_PORT set "EVV_PANEL_PORT=8811"
start "" "http://127.0.0.1:%EVV_PANEL_PORT%/"
