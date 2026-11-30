@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Rode install.bat primeiro.
  pause & exit /b 1
)
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\Sexta-Feira.lnk'); $s.TargetPath='%~dp0.venv\Scripts\pythonw.exe'; $s.Arguments='WINDOWS\jarvis_windows\desktop.py'; $s.WorkingDirectory='%~dp0'; $s.IconLocation='%~dp0INTERFACE\sexta_feira\icon.ico'; $s.Description='Sexta-Feira'; $s.Save()"
if errorlevel 1 (echo Nao foi possivel criar o atalho. & pause & exit /b 1)
echo Atalho Sexta-Feira criado na Area de Trabalho. O atalho antigo "JARVIS" continua funcionando; pode apagar.
pause
