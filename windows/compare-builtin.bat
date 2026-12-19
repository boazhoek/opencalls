@echo off
chcp 65001 >nul
cd /d "%~dp0.."
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
echo Close the admin first: it uses the same graphics card.
echo Comparing the simpler engine (one question per page) with gemma3:4b, llama3.2:3b and llama3.1
echo on the test pages. The pages are already saved, so no site is visited. About 30-40 minutes.
".venv\Scripts\python.exe" -u run.py evaluate --engine builtin --models gemma3:4b,llama3.2:3b,llama3.1 --out data\eval_builtin.csv > logs\model-compare-builtin.txt 2>&1
type logs\model-compare-builtin.txt
echo.
echo Done. Saved in logs\model-compare-builtin.txt
pause
