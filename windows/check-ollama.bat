@echo off
chcp 65001 >nul
cd /d "%~dp0.."
echo Checking where the AI runs (a few seconds)...
(
echo ===== ollama ps
"%LOCALAPPDATA%\Programs\Ollama\ollama.exe" ps
echo.
echo ===== graphics card
nvidia-smi --query-gpu=name,memory.total,memory.used,utilization.gpu --format=csv
echo.
echo ===== last lines of the Ollama log
powershell -NoProfile -Command "Get-Content -Tail 120 \"$env:LOCALAPPDATA\Ollama\server.log\""
) > logs\ollama-check.txt 2>&1
type logs\ollama-check.txt
echo.
echo Done. Saved in logs\ollama-check.txt
pause
