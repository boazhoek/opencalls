# Connect the newsletter inbox: the Gmail address you subscribe to
# newsletters with, and an app password for it. Saved in data\settings.env
# (this computer only) and, when the site is online, as GitHub secrets for
# the daily run. Started by windows\connect-inbox.bat. Safe to run again.

$ErrorActionPreference = 'Continue'
$here = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $here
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

Say 'The newsletter inbox'
Write-Host 'Best: a Gmail address only for the site, that you subscribe to newsletters with.'
Write-Host 'The program only reads, never changes or deletes mail, and only the folder you name.'
$user = ((Read-Host 'Gmail address') -replace '[\uFEFF\u200B-\u200D\u2060\u00A0]', '').Trim()
if ($user -notmatch '@') { Write-Host 'That is not an email address. Nothing changed.' -ForegroundColor Red; exit 1 }

Write-Host ''
Write-Host 'Gmail needs an app password for this (not your normal password):'
Write-Host '  1. 2-Step Verification must be on for this Google account.'
Write-Host '  2. On the page that opens, make an app password, name it "open calls", copy the 16 letters.'
$open = Read-Host 'Open the app password page now? (Y/N)'
if ($open -match '^[yYjJ]') { Start-Process 'https://myaccount.google.com/apppasswords' }
$pass = ((Plain (Read-Host 'Paste the app password (it stays hidden) and press Enter' -AsSecureString)) -replace '[\uFEFF\u200B-\u200D\u2060\u00A0]', '' -replace ' ', '').Trim()
if ($pass.Length -lt 16) { Write-Host 'An app password is 16 letters. Nothing changed.' -ForegroundColor Red; exit 1 }

Write-Host ''
Write-Host 'Which folder? Press Enter for the whole inbox (right for an address only for the site).'
Write-Host 'Using your own Gmail? Make a filter that gives newsletters the label Opencalls, and type Opencalls.'
$folder = (Read-Host 'Folder or label').Trim()
if (-not $folder) { $folder = 'INBOX' }

# save: old lines minus the ones we set, plus the new ones
$lines = @()
if (Test-Path $settings) { $lines = @(Get-Content $settings -Encoding UTF8) }
$set = 'IMAP_HOST', 'IMAP_USER', 'IMAP_PASSWORD', 'IMAP_FOLDER'
$keep = @($lines | Where-Object { -not ($_ -match '^\s*([A-Z_]+)\s*=' -and $set -contains $Matches[1]) } |
          Where-Object { $_ -notmatch '^# Newsletter inbox' })
$new = $keep + @('# Newsletter inbox (set by windows\connect-inbox.bat)', 'IMAP_HOST=imap.gmail.com',
                 "IMAP_USER=$user", "IMAP_PASSWORD=$pass", "IMAP_FOLDER=$folder")
[IO.File]::WriteAllLines($settings, [string[]]$new, (New-Object Text.UTF8Encoding($false)))
Write-Host 'Saved in data\settings.env.' -ForegroundColor Green

Say 'Testing the sign-in'
& $py run.py inbox --check 2>&1 | ForEach-Object { "$_" } | Where-Object { $_ -notmatch 'DependencyWarning|warnings.warn' }
if ($LASTEXITCODE -ne 0) {
    Write-Host 'Could not sign in. Check the address, that the app password was copied whole, and the folder name.' -ForegroundColor Red
    exit 1
}

if (Test-Path (Join-Path $here 'data\online.txt')) {
    Say 'Giving the daily run on GitHub the same inbox'
    $owner = (gh api user --jq .login 2>$null)
    if ($owner) {
        foreach ($pair in @(@('IMAP_USER', $user), @('IMAP_PASSWORD', $pass), @('IMAP_FOLDER', $folder))) {
            $pair[1] | gh secret set $pair[0] -R "$($owner.Trim())/opencalls" | Out-Null
            Write-Host "   secret $($pair[0])"
        }
    } else {
        Write-Host '   Not signed in to GitHub here: run windows\put-online.bat once to pass it on.' -ForegroundColor Yellow
    }
}
$pass = $null
Write-Host ''
Write-Host 'Done. Newsletters are read every day from now on; their calls appear in Review as "newsletter: ...".' -ForegroundColor Green
