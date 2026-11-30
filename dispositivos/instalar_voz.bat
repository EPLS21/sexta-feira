@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
if not exist ".venv\Scripts\python.exe" (echo Rode install.bat primeiro. & pause & exit /b 1)
echo === Voz da Sexta-Feira: reconhecimento offline em portugues ===
".venv\Scripts\python.exe" -m pip install --only-binary=:all: -r requirements-voz.txt
if errorlevel 1 (
  echo.
  echo Nao foi possivel instalar o pacote de voz para esta versao do Python.
  echo Isso acontece com versoes muito novas ^(como a 3.15^): ainda nao ha pacotes prontos.
  echo Solucao: instale o Python 3.13 em python.org e rode install.bat e instalar_voz.bat de novo.
  pause & exit /b 1
)
".venv\Scripts\python.exe" WINDOWS\jarvis_windows\voice.py download || (pause & exit /b 1)
echo.
echo Voz instalada. Abra a Sexta-Feira, clique no microfone e diga: "Sexta-Feira, abra o bloco de notas no computador".
pause
