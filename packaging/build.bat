@echo off
rem Double-click to build dist\tvpilot.exe. Needs only an internet connection: it installs uv
rem (into your user folder) if it is missing, and uv fetches Python and every dependency.
setlocal
cd /d "%~dp0.."

where uv >nul 2>nul
if errorlevel 1 (
    echo Installing uv...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
    set "PATH=%USERPROFILE%\.local\bin;%PATH%"
)

uv run --no-dev --group build --all-extras python packaging\build.py
if errorlevel 1 (
    echo.
    echo Build failed, see the messages above.
    pause
    exit /b 1
)

echo.
echo Done: %CD%\dist\tvpilot.exe
pause
