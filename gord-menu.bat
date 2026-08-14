@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"

title GORD - агент, который улучшает себя

:menu
cls
echo.
echo  ============================================
echo    GORD - агент, который улучшает себя
echo    (github.com/nurislamzinnurov-lang/GORD)
echo  ============================================
echo.
echo   [1] Чат с агентом (TUI в стиле Hermes, DashScope x5 ключей)
echo   [2] Свой AI-агрегатор (порт 8787, OpenAI-совместимый)
echo   [3] Дашборд waku (порт 7777)
echo   [4] SELFIMPROVE - агент улучшает свою оболочку (dry run)
echo   [5] SELFIMPROVE - полный цикл (--apply)
echo   [6] SELFIMPROVE - полный цикл, параллельные агенты (--deep)
echo   [7] Сессии opencode (импорт + список)
echo   [8] Агрегаторы (router / HermesOps) - список и проверка
echo   [9] Менеджер агрегаторов: start/stop
echo   [10] Долгие циклы: поставить цель (waku goal "...")
echo   [11] Долгие циклы: продолжить прерванную задачу (waku resume)
echo   [12] GORD окно (завис? gord force / gord kill)
echo   [0] Выход
echo.
set /p c=Выбор: 

if "%c%"=="1" goto chat
if "%c%"=="2" goto router
if "%c%"=="3" goto dashboard
if "%c%"=="4" goto sop1
if "%c%"=="5" goto sop2
if "%c%"=="6" goto sop3
if "%c%"=="7" goto sessions
if "%c%"=="8" goto agglist
if "%c%"=="9" goto aggmenu
if "%c%"=="10" goto goal
if "%c%"=="11" goto resume
if "%c%"=="12" goto gord
if "%c%"=="0" exit /b
goto menu

:chat
echo Запуск TUI-чата... (команды: /quit /memory /resume /checkpoint /help)
uv run --extra tui waku tui
goto menu

:router
start "GORD-роутер" cmd /k "chcp 65001 >nul & uv run waku router"
echo Агрегатор стартует на http://127.0.0.1:8787/v1 ...
timeout /t 6 >nul
goto menu

:dashboard
start "GORD-дашборд" cmd /k "chcp 65001 >nul & uv run waku dashboard"
echo Дашборд стартует на http://127.0.0.1:7777 ...
timeout /t 4 >nul
goto menu

:sop1
echo SELFIMPROVE (dry run) - агент изучит себя и вернёт план улучшений...
call waku.bat selfimprove
echo.
pause
goto menu

:sop2
echo SELFIMPROVE (apply) - агент будет ПРАВИТЬ свой код. Начинаем...
call waku.bat selfimprove --apply
echo.
pause
goto menu

:sop3
echo SELFIMPROVE (deep) - параллельные агенты-исполнители. Начинаем...
call waku.bat selfimprove --apply --deep
echo.
pause
goto menu

:goal
set /p gl=Цель (например: разработать план модуля X): 
if "%gl%"=="" goto menu
call waku.bat goal %gl%
echo.
pause
goto menu

:resume
echo Продолжаем прерванную задачу из чекпойнта...
call waku.bat resume
echo.
pause
goto menu

:gord
echo [1] Обычный запуск    [2] Force (убить зависший)    [3] Kill (убить все)
set /p gc=Выбор (1/2/3): 
if "%gc%"=="2" call gord.bat force
if "%gc%"=="3" call gord.bat kill
if not "%gc%"=="2" if not "%gc%"=="3" call gord.bat
goto menu

:sessions
echo [a] импорт сессий opencode
echo [b] список августовских сессий
set /p sc=Выбор (a/b): 
if "%sc%"=="a" call waku.bat sessions import
if "%sc%"=="b" call waku.bat sessions list --after 2026-08-01
echo.
pause
goto menu

:agglist
call waku.bat aggregator list
echo.
pause
goto menu

:aggmenu
echo [1] start router    [2] stop router
echo [3] start hermesops [4] stop hermesops
set /p ag=Выбор: 
if "%ag%"=="1" call waku.bat aggregator start router
if "%ag%"=="2" call waku.bat aggregator stop router
if "%ag%"=="3" call waku.bat aggregator start hermesops
if "%ag%"=="4" call waku.bat aggregator stop hermesops
echo.
pause
goto menu
