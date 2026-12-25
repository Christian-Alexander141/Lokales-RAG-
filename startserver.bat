@echo off
setlocal
cd /d "%~dp0"
if not exist "dist\index.html" (
    call npm ci
    if errorlevel 1 exit /b 1
    call npm run build
    if errorlevel 1 exit /b 1
)
start "" pythonw app.py
exit /b 0
