# Open calls Gelderland: install everything on Windows and test it.
# Started by windows\setup.bat (double-click). Safe to run again.
# Writes everything it does to logs\setup-log.txt.

$ErrorActionPreference = 'Continue'
$here = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)   # the opencalls folder
Set-Location $here
New-Item -ItemType Directory -Force -Path (Join-Path $here 'logs'), (Join-Path $here 'data') | Out-Null
$log = Join-Path $here 'logs\setup-log.txt'
"Setup started $(Get-Date -Format s)" | Set-Content $log -Encoding UTF8
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$results = [ordered]@{}

function Say($text) { Write-Host ""; Write-Host "== $text" -ForegroundColor Cyan; "`r`n== $text" | Add-Content $log -Encoding UTF8 }
function Note($text) { Write-Host $text; $text | Add-Content $log -Encoding UTF8 }
function Run([string]$Exe, [string[]]$ArgList) {
    # run a program, show and log its output, return its exit code
    & $Exe @ArgList 2>&1 | ForEach-Object { $line = "$_"; Write-Host $line; Add-Content -Path $log -Value $line -Encoding UTF8 }
    return $LASTEXITCODE
}
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
}
function Have-Winget { [bool](Get-Command winget -ErrorAction SilentlyContinue) }
function Winget-Install([string]$id, [string[]]$extra = @()) {
    if (-not (Have-Winget)) { Note "winget is missing, cannot install $id automatically."; return $false }
    Note "Installing $id with winget..."
    $code = Run winget (@('install', '-e', '--id', $id, '--accept-package-agreements', '--accept-source-agreements', '--silent') + $extra)
    Refresh-Path
    return ($code -eq 0)
}

# ---------------------------------------------------------------- 1 Python
Say 'Step 1 of 6: Python'
$py = $null
foreach ($v in '3.12', '3.11', '3.13', '3.10') {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $p = (& py "-$v" -c "import sys; print(sys.executable)" 2>$null)
        if ($LASTEXITCODE -eq 0 -and $p) { $py = "$p".Trim(); break }
    }
}
if (-not $py) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notmatch 'WindowsApps') {
        $ok = (& $cmd.Source -c "import sys; print(sys.version_info >= (3, 10))" 2>$null)
        if ("$ok".Trim() -eq 'True') { $py = $cmd.Source }
    }
}
if (-not $py) {
    if (Winget-Install 'Python.Python.3.12' @('--scope', 'user')) {
        foreach ($c in "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe", "$env:ProgramFiles\Python312\python.exe") {
            if (Test-Path $c) { $py = $c; break }
        }
    }
}
if (-not $py) {
    Note 'Could not find or install Python 3.10 or newer. Install Python 3.12 from https://www.python.org/downloads/ (tick "Add to PATH") and run this again.'
    $results['Python'] = 'MISSING'
} else {
    Note "Using Python: $py"
    Run $py @('--version') | Out-Null
    $results['Python'] = 'ok'
}

# ---------------------------------------------------------------- 2 Git
Say 'Step 2 of 6: Git (needed for GitHub and for one test)'
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Winget-Install 'Git.Git' | Out-Null
    if (-not (Get-Command git -ErrorAction SilentlyContinue) -and (Test-Path "$env:ProgramFiles\Git\cmd\git.exe")) {
        $env:Path += ";$env:ProgramFiles\Git\cmd"
    }
}
if (Get-Command git -ErrorAction SilentlyContinue) { Run git @('--version') | Out-Null; $results['Git'] = 'ok' }
else { Note 'Git is missing: install it from https://git-scm.com/download/win'; $results['Git'] = 'MISSING' }

# ---------------------------------------------------------------- 3 Ollama
Say 'Step 3 of 6: Ollama'
$ollama = $null
$cmd = Get-Command ollama -ErrorAction SilentlyContinue
if ($cmd) { $ollama = $cmd.Source }
elseif (Test-Path "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe") { $ollama = "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" }
if (-not $ollama) {
    Winget-Install 'Ollama.Ollama' | Out-Null
    if (Test-Path "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe") { $ollama = "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" }
}
function Ollama-Up { try { Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/version' -TimeoutSec 3 | Out-Null; $true } catch { $false } }
if ($ollama) {
    Note "Using Ollama: $ollama"
    if (-not (Ollama-Up)) {
        Note 'Starting Ollama...'
        Start-Process -FilePath $ollama -ArgumentList 'serve' -WindowStyle Hidden
        for ($i = 0; $i -lt 30 -and -not (Ollama-Up); $i++) { Start-Sleep -Seconds 1 }
    }
    if (Ollama-Up) { $results['Ollama'] = 'ok' } else { Note 'Ollama is installed but does not answer.'; $results['Ollama'] = 'NOT RUNNING' }
} else { Note 'Ollama is missing: install it from https://ollama.com/download'; $results['Ollama'] = 'MISSING' }

# ---------------------------------------------------------------- 4 model
Say 'Step 4 of 6: the AI model llama3.1 (about 4.9 GB, only the first time)'
if ($results['Ollama'] -eq 'ok') {
    $list = (& $ollama list 2>&1 | Out-String)
    if ($list -match 'llama3\.1') { Note 'llama3.1 is already there.' }
    else { & $ollama pull llama3.1; Note "ollama pull finished with code $LASTEXITCODE" }
    $list = (& $ollama list 2>&1 | Out-String)
    Note $list
    $results['Model llama3.1'] = $(if ($list -match 'llama3\.1') { 'ok' } else { 'MISSING' })
} else { $results['Model llama3.1'] = 'skipped (no Ollama)' }

# ---------------------------------------------------------------- 5 packages
Say 'Step 5 of 6: Python packages (in a .venv folder here, a few minutes)'
$venvPy = Join-Path $here '.venv\Scripts\python.exe'
if ($py) {
    if (-not (Test-Path $venvPy)) { Run $py @('-m', 'venv', '.venv') | Out-Null }
    Run $venvPy @('-m', 'pip', 'install', '--upgrade', 'pip', '--progress-bar', 'off', '--disable-pip-version-check') | Out-Null
    $code = Run $venvPy @('-m', 'pip', 'install', '-r', 'requirements.txt', 'pyyaml', '--progress-bar', 'off', '--disable-pip-version-check')
    $results['Python packages'] = $(if ($code -eq 0) { 'ok' } else { "FAILED (pip code $code)" })
} else { $results['Python packages'] = 'skipped (no Python)' }

# 'Start admin.bat': double-click to open the admin from now on (kept if it is already there)
if (-not (Test-Path (Join-Path $here 'Start admin.bat'))) {
@'
@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
echo Starting the admin. Keep this window open; close it to stop.
echo Everything shown here is also saved in logs\admin-log.txt
start "" /b cmd /c "timeout /t 6 /nobreak >nul && start http://127.0.0.1:8000/admin"
powershell -NoProfile -ExecutionPolicy Bypass -Command "& '.venv\Scripts\python.exe' run.py admin 2>&1 | ForEach-Object { \"$_\" } | Tee-Object -FilePath logs\admin-log.txt"
pause
'@ -replace "`r?`n", "`r`n" | Set-Content (Join-Path $here 'Start admin.bat') -Encoding ASCII -NoNewline
}

# ---------------------------------------------------------------- 6 tests
Say 'Step 6 of 6: tests, then one real page'
if ($results['Python packages'] -eq 'ok') {
    foreach ($t in 'test_dates_eval', 'test_collect', 'test_pipeline', 'test_admin', 'test_sync') {
        Note "--- tests\$t.py"
        $code = Run $venvPy @("tests\$t.py")
        $results["Test $t"] = $(if ($code -eq 0) { 'ok' } else { "FAILED (code $code)" })
    }
    if ($results['Model llama3.1'] -eq 'ok') {
        Note '--- why did goshort.nl answer 404 last time?'
        Run $venvPy @('tests\diag_fetch.py', 'https://www.goshort.nl/en/industry/dutch-short-film-pitch-1') | Out-Null
        $url = 'https://www.coda-apeldoorn.nl/nieuws/41/open-call-coda-paper-art-2027'
        Note "--- run.py try $url  (the AI reads one real page; can take a few minutes)"
        $code = Run $venvPy @('run.py', 'try', $url, '--engine', 'both')
        $results['Real page with Ollama'] = $(if ($code -eq 0) { 'ok (see the log for what it found)' } else { "FAILED (code $code)" })
    }
} else { Note 'Skipped: the packages are not installed.' }

# ---------------------------------------------------------------- summary
Say 'Summary'
foreach ($k in $results.Keys) { Note ("{0,-28} {1}" -f $k, $results[$k]) }
Note ''
Note "Full log: $log"
Note "From now on, double-click 'Start admin.bat' to open the admin."
Write-Host ''
Read-Host 'Press Enter to close this window'
