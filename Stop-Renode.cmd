@echo off
cd /d "%~dp0"
python simulate.py stop
if errorlevel 1 pause
