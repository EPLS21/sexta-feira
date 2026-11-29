@echo off
cd /d "%~dp0ui"
start "" /min cmd /c "npx electron ."
