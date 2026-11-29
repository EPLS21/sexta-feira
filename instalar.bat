@echo off
chcp 65001 >nul
title Instalando a Sexta-feira
cd /d "%~dp0"
echo.
echo  ==== Sexta-feira: instalacao ====
echo.

where py >nul 2>nul || (echo [!] Instale o Python 3.11+ em https://www.python.org/downloads/ e rode de novo. & pause & exit /b 1)
where node >nul 2>nul || (echo [!] Instale o Node.js LTS em https://nodejs.org e rode de novo. & pause & exit /b 1)

echo [1/4] Criando ambiente Python...
if not exist .venv ( py -3 -m venv .venv || (pause & exit /b 1) )
call .venv\Scripts\python.exe -m pip install --upgrade pip -q
echo [2/4] Instalando voz e IA (pode levar alguns minutos)...
call .venv\Scripts\python.exe -m pip install -r requirements.txt -q || (pause & exit /b 1)

echo [3/4] Instalando a interface...
pushd ui
call npm install --no-fund --no-audit || (popd & pause & exit /b 1)
popd

echo [4/4] Cerebro local (IA gratis)...
where ollama >nul 2>nul && (
  ollama pull qwen3:4b-instruct
) || (
  echo    Ollama nao encontrado. Baixe em https://ollama.com e depois rode: ollama pull qwen3:4b-instruct
  echo    (Ou escolha Groq/Gemini com chave gratis, ou o Modo simples, nos Ajustes.)
)

echo.
echo  Pronto! Abra o arquivo iniciar.bat
pause
