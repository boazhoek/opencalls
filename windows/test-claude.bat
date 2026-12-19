@echo off
chcp 65001 >nul
cd /d "%~dp0.."
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
echo Adding your reviewed calls to the test set, then testing Claude on all of it.
echo Pages come from the stored text, so no website is visited. Costs a few cents at most.
set DB=data\opencalls.sqlite
if exist "..\opencalls-data\opencalls.sqlite" set DB=..\opencalls-data\opencalls.sqlite
".venv\Scripts\python.exe" -u run.py golden --db "%DB%" > logs\claude-test.txt 2>&1
".venv\Scripts\python.exe" -u run.py evaluate --engine builtin --out data\eval_claude.csv >> logs\claude-test.txt 2>&1
type logs\claude-test.txt
echo.
echo Saved in logs\claude-test.txt. Ask Claude to read it.
pause
