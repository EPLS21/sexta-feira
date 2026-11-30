@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (echo Rode install.bat primeiro. & pause & exit /b 1)
".venv\Scripts\python.exe" WINDOWS\jarvis_windows\__main__.py check
echo.
echo Teste o Core:  http://127.0.0.1:8765/health
echo Logs em LOGS\
pause
