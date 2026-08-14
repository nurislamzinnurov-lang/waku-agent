@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
title GORD - agent cockpit

if /i "%~1"=="kill" (
    echo Убиваю все зависшие GORD-процессы...
    uv run --no-sync --extra gui waku gui --kill
    echo.
    echo Готово. Теперь запусти просто: gord
    pause
    exit /b 0
)

if /i "%~1"=="force" (
    echo Завис старый GORD — убиваю и запускаю заново...
    uv run --no-sync --extra gui waku gui --force
    exit /b %errorlevel%
)

if /i "%~1"=="status" (
    echo Запущенные GORD-процессы:
    powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -match 'python' -and $_.CommandLine -match 'waku.*gui' } | Select-Object ProcessId, @{N='Cmd';E={$_.CommandLine.Substring(0,[Math]::Min($_.CommandLine.Length,120))}} | Format-List"
    pause
    exit /b 0
)

echo Стартую GORD...
echo Если что-то висит:  gord force   - убить старый и запустить
echo                      gord kill    - убить все GORD-процессы
echo                      gord status  - показать запущенные
echo.
uv run --no-sync --extra gui waku gui