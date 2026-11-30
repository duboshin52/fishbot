@echo off
cd /d "%~dp0"
python check_deps.py --install
if errorlevel 9009 (
echo.
echo ERROR: Python not found.
echo Install Python from python.org with the checkbox "Add python.exe to PATH"
echo and run check.bat again. See README.txt.
)
pause
