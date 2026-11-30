@echo off
cd /d "%~dp0"
python -m pip install -q pyautogui proc-tap numpy
if errorlevel 1 goto fail
python fishbot_gui.py
pause
exit /b 0
:fail
echo.
echo ERROR: could not install libraries.
echo Install Python from python.org with the checkbox "Add python.exe to PATH"
echo and run start.bat again. See README.txt.
pause
exit /b 1
