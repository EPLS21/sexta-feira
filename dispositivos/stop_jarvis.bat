@echo off
rem Normalmente basta fechar a janela do JARVIS. Este script encerra o que sobrar.
taskkill /F /FI "IMAGENAME eq pythonw.exe" /FI "WINDOWTITLE eq JARVIS*" >nul 2>nul
for /f "tokens=2" %%p in ('wmic process where "name='pythonw.exe' and commandline like '%%desktop.py%%'" get processid 2^>nul ^| findstr /r "[0-9]"') do taskkill /F /PID %%p >nul 2>nul
echo JARVIS encerrado.
