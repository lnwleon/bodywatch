@echo off
rem Launches the app window (same thing the desktop shortcut does).
cd /d "%~dp0"
start "" pythonw "%~dp0app.py"
