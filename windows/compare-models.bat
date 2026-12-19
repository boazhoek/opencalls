@echo off
chcp 65001 >nul
cd /d "%~dp0.."
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
set OLLAMA="%LOCALAPPDATA%\Programs\Ollama\ollama.exe"
echo Close the admin first: it uses the same graphics card.
echo Downloading two small models (about 2 GB each, only the first time)...
%OLLAMA% pull qwen2.5:3b
%OLLAMA% pull llama3.2:3b
echo.
echo Comparing qwen2.5:3b, llama3.2:3b and gemma3:4b on the 11 test pages (15 to 30 minutes)...
".venv\Scripts\python.exe" run.py evaluate --engine crawl4ai --models qwen2.5:3b,llama3.2:3b,gemma3:4b --delay 1 > logs\model-compare.txt 2>&1
type logs\model-compare.txt
echo.
echo Done. Saved in logs\model-compare.txt
pause
