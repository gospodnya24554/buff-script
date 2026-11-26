@echo off
setlocal
chcp 65001 >nul
title MANGABUFF BOT - console

cd /d "%~dp0мангабаффБотНаГит"

rem Okno, skhema i razmer: vsyo oformlenie delaet Python, batnik tolko startuet.
color 0B
mode con: cols=112 lines=42

where python >nul 2>nul
if errorlevel 1 (
    color 0C
    echo.
    echo   [!] Python not found in PATH.
    echo       Install Python 3.10+ from https://www.python.org/downloads/
    echo       and check "Add Python to PATH".
    echo.
    pause
    exit /b 1
)

python -c "import playwright, yaml, rich" >nul 2>nul
if errorlevel 1 (
    echo.
    echo   [*] Installing dependencies...
    python -m pip install -r requirements.txt
    if errorlevel 1 (
        color 0C
        echo.
        echo   [!] Failed to install Python packages.
        pause
        exit /b 1
    )
    echo.
    echo   [*] Installing Chromium for Playwright...
    python -m playwright install chromium
    if errorlevel 1 (
        color 0C
        echo.
        echo   [!] Failed to install Chromium.
        pause
        exit /b 1
    )
)

python mangabuff_bot.py --no-config
set "CODE=%ERRORLEVEL%"

if not "%CODE%"=="0" (
    echo.
    echo   [!] Bot exited with code %CODE%.
)

echo.
echo   Press any key to close.
pause >nul
