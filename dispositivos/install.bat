@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
echo === Instalacao da Sexta-Feira (nao altera drivers nem configuracoes do Windows) ===

rem Prefere Python 3.13 / 3.12 / 3.11: versoes muito novas (3.15) ainda nao tem todos os pacotes prontos.
set "PY="
for %%V in (3.13 3.12 3.11) do (
  if not defined PY ( py -%%V -c "import sys" >nul 2>nul && set "PY=py -%%V" )
)
if not defined PY (
  py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)" >nul 2>nul && set "PY=py -3"
)
if not defined PY (
  python -c "import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)" >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo.
  echo Python 3.11 ou superior NAO foi encontrado neste PC.
  echo 1. Baixe o Python 3.13 em https://www.python.org/downloads/ e instale.
  echo 2. Na primeira tela do instalador, marque "Add python.exe to PATH".
  echo 3. Feche esta janela e rode install.bat de novo.
  pause & exit /b 1
)
for /f "delims=" %%v in ('call %PY% -c "import sys;print(*sys.version_info[:2],sep=chr(46))"') do set "PYVER=%%v"
echo Usando Python %PYVER%.

set "VENVVER="
if exist ".venv\Scripts\python.exe" (
  for /f "delims=" %%v in ('call ".venv\Scripts\python.exe" -c "import sys;print(*sys.version_info[:2],sep=chr(46))"') do set "VENVVER=%%v"
)
if defined VENVVER if not "%VENVVER%"=="%PYVER%" (
  echo A pasta .venv foi criada com Python %VENVVER%. Recriando com Python %PYVER%...
  rmdir /s /q ".venv"
)
if not exist ".venv\Scripts\python.exe" (
  %PY% -m venv .venv || (echo Falha ao criar o ambiente. & pause & exit /b 1)
)
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install --only-binary=:all: -r requirements.txt || (echo Falha ao instalar o nucleo. & pause & exit /b 1)

echo.
echo Instalando a interface nova (cerca de 250 MB, pode demorar)...
set "UI=ok"
".venv\Scripts\python.exe" -m pip install --only-binary=:all: -r requirements-ui.txt || set "UI=falhou"
if "%UI%"=="falhou" (
  echo.
  echo AVISO: a interface nova nao instalou para o Python %PYVER%. O programa vai abrir a janela simples.
  echo Para a interface nova: instale o Python 3.13 em python.org e rode install.bat de novo.
  %PY% -c "import tkinter" >nul 2>nul || echo E este Python tambem nao tem o Tkinter: reinstale marcando "tcl/tk and IDLE".
)

if not exist "CONFIG\jarvis.toml" copy "CONFIG\jarvis.example.toml" "CONFIG\jarvis.toml" >nul
if not exist "CONFIG\pc_agent.toml" copy "CONFIG\pc_agent.example.toml" "CONFIG\pc_agent.toml" >nul

echo.
echo Instalado. Proximos passos:
echo   1. Rode criar_atalho.bat e abra a Sexta-Feira pelo atalho da Area de Trabalho.
echo   2. Para falar com ela no PC, rode instalar_voz.bat (baixa ~30 MB).
echo   3. Para o celular, veja DOCUMENTATION\SEXTA_FEIRA.md (parte "Celular").
pause
