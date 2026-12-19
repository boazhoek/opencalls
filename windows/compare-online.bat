@echo off
chcp 65001 >nul
cd /d "%~dp0.."
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
echo Testing the online AI from data\settings.env on the 11 test pages, both ways of reading a page.
echo The pages are already saved, so no website is visited. A few minutes; costs less than one cent.
".venv\Scripts\python.exe" -u run.py evaluate --engine both --out data\eval_online.csv > logs\model-compare-online.txt 2>&1
type logs\model-compare-online.txt
echo.
echo Done. Saved in logs\model-compare-online.txt
pause
