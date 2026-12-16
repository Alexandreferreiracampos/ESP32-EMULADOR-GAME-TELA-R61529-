@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  python PREPARAR_PROJETO.py %*
) else (
  py -3 PREPARAR_PROJETO.py %*
)
if errorlevel 1 echo Preparacao nao concluida. Leia o erro acima.
pause
