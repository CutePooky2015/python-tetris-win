@echo off
rem Launch tetris.py without a console window.
rem Look up Python automatically: Windows default install dir first, then PATH.
setlocal
cd /d "%~dp0"
set "PYW="
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do if exist "%%~fD\pythonw.exe" set "PYW=%%~fD\pythonw.exe"
if not defined PYW for /f "delims=" %%P in ('where pythonw 2^>nul') do if not defined PYW set "PYW=%%P"
if not defined PYW for /f "delims=" %%P in ('where python 2^>nul') do if not defined PYW set "PYW=%%P"
if not defined PYW (
  echo Python 3 was not found. Install Python 3.10+ or download Tetris.exe from Releases.
  pause
  exit /b 1
)
start "" "%PYW%" "%~dp0tetris.py"
