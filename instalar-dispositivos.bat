@echo off
chcp 65001 >nul
title Sexta-Feira 2.0 - instalando a parte dos dispositivos
rem Instala o nucleo multidispositivo (celular por QR Code, ilha dinamica, voz no PC) e cria o atalho.
cd /d "%~dp0dispositivos"
call install.bat || exit /b 1
call criar_atalho.bat
