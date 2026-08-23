@echo off
title GORD - restart (clean)
chcp 65001 >nul
cd /d "%~dp0"

echo [1/3] Killing all waku processes...
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'waku' -and $_.Name -match 'python|uv' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; Start-Sleep -Seconds 2"
taskkill /F /IM msedgewebview2.exe >nul 2>&1
Start-Sleep -Seconds 1

echo [2/3] Starting fresh GORD...
start "" "%~dp0.venv\Scripts\pythonw.exe" -m waku gui --force

echo [3/3] Waiting for port 64700...
for /L %%i in (1,1,30) do (
    powershell -NoProfile -Command "$t=''; if (Test-Path '%~dp0.waku\gui.token') { $t=(Get-Content '%~dp0.waku\gui.token' -Raw).Trim() }; try { $r = Invoke-WebRequest -Uri ('http://127.0.0.1:64700/api/health?t='+[uri]::EscapeDataString($t)) -TimeoutSec 2; if ($r.StatusCode -eq 200) { Write-Output OK; exit 0 } } catch { exit 1 }" >nul 2>&1
    if %errorlevel% EQU 0 (
        echo GORD is UP. http://127.0.0.1:64700
        exit /b 0
    )
    timeout /t 1 /nobreak >nul
)
echo WARNING: health check failed after 30s
exit /b 1