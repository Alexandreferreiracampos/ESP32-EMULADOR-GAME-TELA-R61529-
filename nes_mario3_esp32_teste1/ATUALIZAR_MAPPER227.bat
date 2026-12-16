@echo off
cd /d "%~dp0"
py -3 ATUALIZAR_MAPPER227.py
if errorlevel 1 echo Atualizacao nao concluida. Leia a mensagem acima.
pause
