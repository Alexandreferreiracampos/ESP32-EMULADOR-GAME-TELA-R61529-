@echo off
cd /d "%~dp0"
py -c "import numpy, serial, tkinter; import struct; assert struct.calcsize('P') == 8" >nul 2>&1
if errorlevel 1 (
  py -m pip install numpy pyserial
  if errorlevel 1 goto erro
)
py arcade_usb.py
if errorlevel 1 goto erro
exit /b 0
:erro
echo Confira se o Python 64 bits esta instalado e acessivel pelo comando py.
pause
