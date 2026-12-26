@echo off
title InvoiceIQ
echo ==== InvoiceIQ ====
set N=3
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

echo [2/3] Checking the web app...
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

echo [3/3] Starting the server...
echo.
echo InvoiceIQ is running at http://127.0.0.1:8000   ^(leave this window open; press Ctrl+C to stop^)
start "" cmd /c "timeout /t 8 >nul & start http://127.0.0.1:8000/"
"%PY%" -m uvicorn app.main:app --host 127.0.0.1 --port 8000
echo.
echo The server has stopped.
pause
