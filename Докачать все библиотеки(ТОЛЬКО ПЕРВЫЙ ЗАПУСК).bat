@echo off
setlocal
chcp 65001 >nul
title MANGABUFF BOT - Установка библиотек

cd /d "%~dp0мангабаффБотНаГит"

color 0B
echo.
echo   [*] Проверка Python...
where python >nul 2>nul
if errorlevel 1 (
    color 0C
    echo.
    echo   [!] Python не найден в PATH.
    echo       Установите Python 3.10+ с https://www.python.org/downloads/
    echo       и обязательно поставьте галочку "Add Python to PATH".
    echo.
    pause
    exit /b 1
)

echo   [*] Установка Python-библиотек...
python -m pip install -r requirements.txt
if errorlevel 1 (
    color 0C
    echo.
    echo   [!] Ошибка при установке библиотек.
    pause
    exit /b 1
)

echo.
echo   [*] Установка браузера Chromium для Playwright...
python -m playwright install chromium
if errorlevel 1 (
    color 0C
    echo.
    echo   [!] Ошибка при установке Chromium.
    pause
    exit /b 1
)

color 0A
echo.
echo   [OK] Всё установлено! Теперь можно запускать "ДЛЯ ЗАПУСКА ЖМИ СЮДЫ.bat".
echo.
pause
