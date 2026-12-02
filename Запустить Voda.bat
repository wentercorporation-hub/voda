@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo.
echo Installing Voda requirements...
py -m pip install -r requirements.txt
if errorlevel 1 (
  echo.
  echo Could not install requirements. Check Python and internet connection.
  pause
  exit /b 1
)
echo.
echo Starting Voda for computer and phone on the same Wi-Fi...
py voda.py --host 0.0.0.0 --port 8000
pause
