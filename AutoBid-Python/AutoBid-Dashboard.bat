@echo off
rem Double-click: the AutoBid dashboard opens in your browser (close this window to stop it).
cd /d "%~dp0"
title AutoBid dashboard
where python >nul 2>nul
if %errorlevel%==0 (
  python dashboard.py
) else (
  "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" dashboard.py
)
pause
