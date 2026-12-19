@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
echo Starting the admin. Keep this window open; close it to stop.
echo Everything shown here is also saved in logs\admin-log.txt
start "" /b cmd /c "timeout /t 6 /nobreak >nul && start http://127.0.0.1:8000/admin"
set SYNC=
if exist "..\opencalls-data\.git" if exist "..\opencalls-site\.git" set SYNC=--data ..\opencalls-data --site ..\opencalls-site
if defined SYNC echo Synced with GitHub: Get latest data and Publish are at the top of the admin.
powershell -NoProfile -ExecutionPolicy Bypass -Command "& '.venv\Scripts\python.exe' run.py admin %SYNC% 2>&1 | ForEach-Object { \"$_\" } | Tee-Object -FilePath logs\admin-log.txt"
pause
