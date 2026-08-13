@echo off
setlocal enabledelayedexpansion
chcp 65001 >nul
cd /d "%~dp0"

echo ======================================================
echo   GORD - установка
echo   Один раз: ставит uv и Python, собирает GORD,
echo   создает ярлык на рабочем столе и запускает окно.
echo ======================================================
echo.

where uv >nul 2>nul
if errorlevel 1 (
  if exist "%USERPROFILE%\.local\bin\uv.exe" (
    set "PATH=%USERPROFILE%\.local\bin;%PATH%"
  ) else (
    echo [1/3] Ставлю uv (менеджер Python)...
    powershell -NoProfile -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
    if errorlevel 1 (
      echo.
      echo Ошибка установки uv. Проверь интернет и запусти install.bat снова.
      pause
      exit /b 1
    )
    set "PATH=%USERPROFILE%\.local\bin;%PATH%"
  )
) else (
  echo [1/3] uv уже установлен.
)

echo [2/3] Собираю GORD (скачается Python и зависимости, ~1-2 минуты)...
uv sync --extra tui --extra gui
if errorlevel 1 (
  echo.
  echo Ошибка сборки. Проверь интернет, затем запусти install.bat снова.
  pause
  exit /b 1
)

echo [3/3] Создаю ярлык GORD на рабочем столе...
powershell -NoProfile -ExecutionPolicy ByPass -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\GORD.lnk'); $s.TargetPath='%~dp0gord.bat'; $s.WorkingDirectory='%~dp0'; $s.Save()"

echo.
echo ======================================================
echo   Готово! Открываю GORD и кладу инструкцию рядом.
echo   Первый запуск: вкладка Настройки - вставь API-ключ.
echo ======================================================
echo.
start "" "%~dp0gord.bat"
start "" "%~dp0README-GORD.md"
timeout /t 2 >nul
exit /b 0