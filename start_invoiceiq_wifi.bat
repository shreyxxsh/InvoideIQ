@echo off
title InvoiceIQ (Wi-Fi mode)
echo ==== InvoiceIQ - Wi-Fi mode ====
echo Lets phones/tablets on the SAME Wi-Fi use the app. Needs a password.
set N=4
cd /d "%~dp0backend"
if errorlevel 1 (
  echo Could not find the "backend" folder next to this file. Keep this .bat file in the project folder.
  pause
  exit /b 1
)

echo [1/%N%] Checking the Python environment...
set "PY=%CD%\venv\Scripts\python.exe"
if not exist "%PY%" (
  echo Python environment not found at backend\venv - see QUICKSTART.md, section "First-time setup".
  pause
  exit /b 1
)
"%PY%" -c "import uvicorn, fastapi, sqlalchemy, alembic" 2>nul
if errorlevel 1 (
  echo.
  echo The Python environment in backend\venv is missing packages ^(or it was moved from another folder^).
  echo Fix: in a terminal in the backend folder, run
  echo     venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-ocr.txt
  echo If that does not work, delete the venv folder, run  python -m venv venv  and install again.
  echo.
  pause
  exit /b 1
)

echo [2/4] Checking the password...
if not exist auth.json (
  echo.
  echo No password is set yet. A password is required before other devices may connect.
  echo Run this once in the backend folder, then start this file again:
  echo     venv\Scripts\python.exe tools\set_password.py
  echo.
  pause
  exit /b 1
)

echo [3/4] Checking the web app...
if not exist ..\frontend\dist\index.html (
  echo Building the web app ^(first run only, takes a minute^)...
  pushd ..\frontend
  call npm.cmd install
  if errorlevel 1 (
    echo npm install failed - see QUICKSTART.md
    popd
    pause
    exit /b 1
  )
  call npm.cmd run build
  if errorlevel 1 (
    echo npm run build failed - see QUICKSTART.md
    popd
    pause
    exit /b 1
  )
  popd
)

echo [4/4] Starting the server...
set LANIP=THIS-PCS-ADDRESS
if exist tools\lan_ip.py (
  for /f %%i in ('"%PY%" tools\lan_ip.py') do set LANIP=%%i
) else (
  echo ^(tools\lan_ip.py is missing - unzip InvoiceIQ_password_access.zip over the project folder^)
)
echo.
echo   On this PC:         http://127.0.0.1:8000
echo   On a phone/tablet:  http://%LANIP%:8000     ^(connected to the same Wi-Fi^)
echo.
echo Leave this window open while you use the app; press Ctrl+C to stop.
echo If Windows asks about the firewall, allow access on PRIVATE networks only.
echo The line below saying 0.0.0.0 is normal - it is not an address to type.
echo.
start "" cmd /c "timeout /t 8 >nul & start http://127.0.0.1:8000/"
"%PY%" -m uvicorn app.main:app --host 0.0.0.0 --port 8000
echo.
echo The server has stopped.
pause
