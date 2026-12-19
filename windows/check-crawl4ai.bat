@echo off
chcp 65001 >nul
cd /d "%~dp0.."
set PYTHONUTF8=1
echo Testing Crawl4AI on one page (a few minutes)...
".venv\Scripts\python.exe" run.py try https://www.coda-apeldoorn.nl/nieuws/41/open-call-coda-paper-art-2027 --engine crawl4ai > logs\crawl4ai-check.txt 2>&1
type logs\crawl4ai-check.txt
echo.
echo Done. Saved in logs\crawl4ai-check.txt
pause
