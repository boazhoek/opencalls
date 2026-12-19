# Let Claude Haiku read the websites: saves your Anthropic API key in
# data\settings.env (on this computer only, never uploaded) and tests it on
# the 11 saved test pages. Started by windows\use-claude.bat. Safe to run again.

$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)   # the opencalls folder
Set-Location $here
New-Item -ItemType Directory -Force -Path (Join-Path $here 'logs'), (Join-Path $here 'data') | Out-Null
$settings = Join-Path $here 'data\settings.env'
$py = Join-Path $here '.venv\Scripts\python.exe'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'

function Say($text) { Write-Host ""; Write-Host "== $text" -ForegroundColor Cyan }
function Plain([Security.SecureString]$s) {
    $b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }
}

if (-not (Test-Path $py)) {
    Write-Host "The program is not installed yet. Double-click windows\setup.bat first, then this one again." -ForegroundColor Red
    exit 1
}

# what is in settings.env now (keys stay, only the lines below change)
$lines = @()
if (Test-Path $settings) { $lines = @(Get-Content $settings -Encoding UTF8) }
$have = @{}
foreach ($l in $lines) { if ($l -match '^\s*([A-Z_]+)\s*=\s*(.*)$') { $have[$Matches[1]] = $Matches[2].Trim() } }

Say 'Your Anthropic API key'
Write-Host 'The key is saved only on this computer, in data\settings.env. It never goes to GitHub or into a chat.'
$key = ''
if ($have['ANTHROPIC_API_KEY'] -like 'sk-ant-*') {
    $again = Read-Host 'A key is already saved. Keep it? (Y = keep, N = paste a new one)'
    if ($again -notmatch '^[nN]') { $key = $have['ANTHROPIC_API_KEY'] }
}
if (-not $key) {
    Write-Host 'No key yet? Make one in the Claude Console: Settings > API keys > Create key.'
    Write-Host 'Add a few euros of credit there too (Billing); a month of reading costs about 3 euros.'
    $open = Read-Host 'Open that page in your browser now? (Y/N)'
    if ($open -match '^[yYjJ]') { Start-Process 'https://platform.claude.com/settings/keys' }
    $key = ((Plain (Read-Host 'Paste the key (starts with sk-ant-; it stays hidden while you paste) and press Enter' -AsSecureString)) -replace '[\uFEFF\u200B-\u200D\u2060\u00A0]', '').Trim()
    if (-not $key.StartsWith('sk-ant-')) {
        Write-Host "That does not look like an Anthropic key (they start with sk-ant-). Nothing was changed." -ForegroundColor Red
        exit 1
    }
}

$contact = ($have['CONTACT'] -replace '[\uFEFF\u200B-\u200D\u2060\u00A0]', '')
if (-not $contact -or $contact -eq 'your-email@example.com') {
    Say 'Your email address for websites'
    Write-Host 'Every website the program reads sees this address, so they can reach you if something bothers them.'
    Write-Host 'The email address you made for the site is the best choice.'
    $contact = ((Read-Host 'Email address') -replace '[\uFEFF\u200B-\u200D\u2060\u00A0]', '').Trim()
}

# write settings.env: the old lines, minus the ones we set, plus the new ones
$set = 'AI_MODEL', 'OLLAMA_MODEL', 'ANTHROPIC_API_KEY', 'EXTRACT_ENGINE', 'CONTACT'
$keep = @($lines | Where-Object { -not ($_ -match '^\s*([A-Z_]+)\s*=' -and $set -contains $Matches[1]) } |
          Where-Object { $_ -notmatch '^# Claude reads the websites' -and $_ -notmatch '^# Free fallback' })
$new = $keep + @(
    '# Claude reads the websites (set by windows\use-claude.bat)',
    'AI_MODEL=anthropic:claude-haiku-5-5',
    "ANTHROPIC_API_KEY=$key",
    'EXTRACT_ENGINE=builtin',
    "CONTACT=$contact",
    '# Free fallback without Claude: put a # before the AI_MODEL line above and remove it here',
    '#AI_MODEL=gemma3:4b'
)
[IO.File]::WriteAllLines($settings, [string[]]$new, (New-Object Text.UTF8Encoding($false)))
Write-Host "Saved in data\settings.env." -ForegroundColor Green

Say 'Testing Claude on the 11 saved test pages (no website is visited; costs less than one cent)'
$out = Join-Path $here 'logs\claude-test.txt'
$ok = Join-Path $here 'data\claude-ok.txt'
if (Test-Path $ok) { Remove-Item $ok -Force }
# Windows PowerShell treats anything Python writes to stderr as an error: do not stop on it
$ErrorActionPreference = 'Continue'
& $py -u run.py evaluate --engine builtin --out data\eval_claude.csv 2>&1 | ForEach-Object { "$_" } | Tee-Object -FilePath $out
$code = $LASTEXITCODE
$text = Get-Content $out -Raw -ErrorAction SilentlyContinue
if ($code -ne 0 -or $text -match 'AIError|authentication_error|credit balance|invalid x-api-key|answered 40[0-3]|No API key') {
    Write-Host ""
    Write-Host "The test did not finish. Most often: no credit yet on the account, or the key was copied incompletely." -ForegroundColor Red
    Write-Host "The full output is in logs\claude-test.txt. Fix it and double-click this file again."
    exit 1
}
Set-Content -Path $ok -Value ("Claude test passed " + (Get-Date -Format 'yyyy-MM-dd HH:mm')) -Encoding ASCII
Write-Host ""
Write-Host "Done. Claude now reads the websites. The result is saved in logs\claude-test.txt." -ForegroundColor Green
Write-Host "Next: Start admin.bat, then Run all sources. Or windows\put-online.bat to let GitHub do it every day."
