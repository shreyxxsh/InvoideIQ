@echo off
setlocal
rem InvoiceIQ - one-click start (Windows). Double-click, or run from the project folder.
cd /d "%~dp0backend"

set "VENV_PY=%~dp0backend\venv\Scripts\python.exe"

if not exist "%VENV_PY%" (
  echo Python environment not found at backend\venv - see QUICKSTART.md, section "First-time setup".
  pause
  exit /b 1
)

"%VENV_PY%" -c "import uvicorn" >nul 2>&1
if errorlevel 1 (
  echo uvicorn is not installed in backend\venv.
  echo Run: "%VENV_PY%" -m pip install -r requirements.txt
  pause
  exit /b 1
)

if not exist "..\frontend\dist\index.html" (
  echo Building the web app ^(first run only, takes a minute^)...
  pushd "..\frontend"
  call npm.cmd install || (echo npm install failed - see QUICKSTART.md & popd & pause & exit /b 1)
  call npm.cmd run build || (echo npm run build failed - see QUICKSTART.md & popd & pause & exit /b 1)
  popd
)

echo.
echo InvoiceIQ is starting at http://127.0.0.1:8000   ^(press Ctrl+C, then Y if asked, to stop^)
start "" /b cmd /c "ping -n 9 127.0.0.1 >nul & start http://127.0.0.1:8000/"
"%VENV_PY%" -m uvicorn app.main:app --host 127.0.0.1 --port 8000

if %ERRORLEVEL% NEQ 0 pause