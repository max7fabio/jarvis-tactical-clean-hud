@echo off
chcp 65001 >nul
cd /d "%~dp0"
title JARVIS Tactical Clean HUD v3.4.0 — MaxFabio Baere
python "%~dp0app_launcher.py"
if errorlevel 1 (
    echo.
    echo [ERRO] Nao foi possivel iniciar o JARVIS Tactical Clean HUD.
    pause
)
