# One-time tidy-up of the opencalls folder (started by "Organize folder.bat").
# Moves your data into data\, logs into logs\, and removes the old copies of
# the Windows scripts (the new ones are in windows\ and "Start admin.bat").
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $root
Write-Host "Tidying $root" -ForegroundColor Cyan

# the database must not be in use
$db = Join-Path $root 'opencalls.sqlite'
if (Test-Path $db) {
    try { $f = [IO.File]::Open($db, 'Open', 'ReadWrite', 'None'); $f.Close() }
    catch {
        Write-Host "The admin is still open. Close its black window, then run this again." -ForegroundColor Yellow
        Read-Host 'Press Enter to close'; exit 1
    }
}
foreach ($d in 'data', 'logs', 'windows') { New-Item -ItemType Directory -Force -Path $d | Out-Null }

function MoveTo($name, $dir) {
    if (Test-Path $name) {
        Move-Item -Force -Path $name -Destination (Join-Path $dir (Split-Path -Leaf $name))
        Write-Host "  moved $name -> $dir\"
    }
}
# your data (the copy in the folder itself is the real one)
if (Test-Path $db) {
    foreach ($side in '', '-wal', '-shm') { Remove-Item -Force -ErrorAction SilentlyContinue "data\opencalls.sqlite$side" }
}
foreach ($n in 'opencalls.sqlite', 'opencalls.sqlite-wal', 'opencalls.sqlite-shm', 'sources.csv', 'golden.csv',
               'calls.csv', 'eval_results.csv', 'new_calls.csv', 'seen.json', 'review.md') { MoveTo $n 'data' }
if (Test-Path 'eval_cache') { if (Test-Path 'data\eval_cache') { Remove-Item -Recurse -Force 'data\eval_cache' }; MoveTo 'eval_cache' 'data' }
foreach ($n in 'setup-log.txt', 'admin-log.txt', 'crawl4ai-check.txt', 'ollama-check.txt', 'model-compare.txt') { MoveTo $n 'logs' }

# old copies of the scripts
foreach ($n in 'setup-windows.bat', 'setup-windows.ps1', 'start-admin.bat', 'check-crawl4ai.bat',
               'check-ollama.bat', 'compare-models.bat', '__pycache__') {
    if (Test-Path $n) { Remove-Item -Recurse -Force $n; Write-Host "  removed old $n" }
}
Write-Host ''
Write-Host 'Done. From now on:' -ForegroundColor Cyan
Write-Host "  Start admin.bat     open the admin"
Write-Host "  windows\            setup and check scripts"
Write-Host "  data\               your database, sources.csv, exports"
Write-Host "  logs\               what the scripts printed"
Read-Host 'Press Enter to close'
