@echo off
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
cd /d "%~dp0"
title xianyu-helper-plugin

set "PY_CMD="
where py >nul 2>nul && py -3 --version >nul 2>nul && set "PY_CMD=py -3"
if not defined PY_CMD (
  where python >nul 2>nul && python --version >nul 2>nul && set "PY_CMD=python"
)
if not defined PY_CMD (
  echo.
  echo Python 3.11+ not found.
  echo Please install Python from https://www.python.org/downloads/
  echo Check "Add python.exe to PATH" during setup, then run start.bat again.
  echo.
  pause
  exit /b 1
)

%PY_CMD% -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
if errorlevel 1 (
  echo.
  echo Python 3.11 or newer is required.
  echo Please install it from https://www.python.org/downloads/ and try again.
  echo.
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo First run: preparing the Python environment...
  %PY_CMD% -m venv .venv
  if errorlevel 1 (
    echo Failed to create the Python environment. Please check your Python installation.
    pause
    exit /b 1
  )
)

set "VENV_PY=.venv\Scripts\python.exe"
"%VENV_PY%" -c "import fastapi, uvicorn, pydantic, openai, loguru, httpx" >nul 2>nul
if errorlevel 1 (
  echo Installing dependencies, this may take 1-2 minutes...
  "%VENV_PY%" -m pip install -r requirements.txt
  if errorlevel 1 (
    echo.
    echo Dependency installation failed. Check your network and run start.bat again.
    pause
    exit /b 1
  )
)

"%VENV_PY%" setup_wizard.py --if-needed
if errorlevel 1 (
  echo Setup was not completed. Run start.bat again.
  pause
  exit /b 1
)

echo.
echo Plugin starting: http://127.0.0.1:8081
echo Keep this window open. Closing it stops the plugin.
echo When Uvicorn is running, configure super-butler AI settings.
echo.
"%VENV_PY%" app.py
echo.
echo Plugin stopped.
pause
