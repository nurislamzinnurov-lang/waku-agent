@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
title GORD - agent cockpit
uv run --extra tui waku tui
