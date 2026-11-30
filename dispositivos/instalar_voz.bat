@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
if not exist ".venv\Scripts\python.exe" (echo Rode install.bat primeiro. & pause & exit /b 1)
echo === Voz da Sexta-Feira: reconhecimento offline em portugues ===
rem O vosk funciona em qualquer Python 64 bits. Sem o cffi (Python muito novo), a Sexta-Feira usa a
rem biblioteca dele direto e o microfone do proprio Windows: por isso instalamos sem dependencias.
".venv\Scripts\python.exe" -m pip install --only-binary=:all: --no-deps "vosk>=0.3.45"
if errorlevel 1 (
  echo.
  echo Nao foi possivel baixar o pacote de voz. Verifique a internet e rode de novo.
  pause & exit /b 1
)
rem opcional: microfone pelo sounddevice (se nao instalar, usa o microfone do Windows direto)
".venv\Scripts\python.exe" -m pip install --only-binary=:all: "sounddevice>=0.4.6" >nul 2>&1
".venv\Scripts\python.exe" WINDOWS\jarvis_windows\voice.py download || (pause & exit /b 1)
echo.
echo Voz instalada. Abra a Sexta-Feira, clique no microfone e diga: "Sexta-Feira, abra o bloco de notas no computador".
pause
