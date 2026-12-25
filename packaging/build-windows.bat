@echo off
setlocal
cd /d "%~dp0\.."
call npm ci
if errorlevel 1 exit /b 1
call npm run build
if errorlevel 1 exit /b 1
if not exist ".venv-build" py -3 -m venv .venv-build
call ".venv-build\Scripts\activate.bat"
python -m pip install --upgrade pip
python -m pip install -r requirements-build.txt
if /I "%INSTALL_HUGGINGFACE%"=="1" python -m pip install -r requirements-huggingface.txt
python -m PyInstaller --noconfirm --clean packaging\LocalRAG.spec
echo.
echo Windows-EXE: %CD%\dist\LokalesRAG.exe
echo Die EXE kann zusammen mit ihrer Signatur bzw. ihrem Installer verteilt werden.
endlocal
