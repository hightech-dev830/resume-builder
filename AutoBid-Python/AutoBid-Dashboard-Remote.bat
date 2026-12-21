@echo off
rem Double-click: the AutoBid dashboard for OTHER computers too (http://<this PC public IP>:8765/, with a password).
rem The first time it asks you to choose the password. Close this window to stop it.
cd /d "%~dp0"
title AutoBid dashboard (remote)
where python >nul 2>nul
if %errorlevel%==0 (
  python dashboard.py --remote
) else (
  "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" dashboard.py --remote
)
pause
