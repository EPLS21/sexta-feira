@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Rode install.bat primeiro.
  pause & exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" WINDOWS\jarvis_windows\desktop.py
