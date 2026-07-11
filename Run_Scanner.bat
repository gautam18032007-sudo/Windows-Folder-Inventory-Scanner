@echo off
REM Double-click this file to run the scanner.
REM It opens a picker so you can select a folder OR a zip file from your system.

cd /d "%~dp0"
python folder_scanner.py

echo.
pause