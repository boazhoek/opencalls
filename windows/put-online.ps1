# Put Open Calls online, on GitHub, for free. Started by windows\put-online.bat.
# Safe to run again: what already exists is kept and only brought up to date.
#
# Makes three repositories in your GitHub account:
#   opencalls       public   this code, and the daily run
#   opencalls-data  PRIVATE  the database and sources.csv
#   opencalls-site  public   the website (GitHub Pages)
# and puts the data and site folders next to this one, so the admin syncs.
# You do two things yourself: sign in to GitHub in your browser, and make one
# token there. Everything is written to logs\put-online-log.txt (no secrets).

$ErrorActionPreference = 'Continue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12   # GitHub needs TLS 1.2
$here = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)   # the opencalls folder
$parent = Split-Path -Parent $here
Set-Location $here
New-Item -ItemType Directory -Force -Path (Join-Path $here 'logs') | Out-Null
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$env:GH_PROMPT_DISABLED = ''
$py = Join-Path $here '.venv\Scripts\python.exe'
$settings = Join-Path $here 'data\settings.env'
$CODE = 'opencalls'; $DATA = 'opencalls-data'; $SITE = 'opencalls-site'
$dataDir = Join-Path $parent $DATA
$siteDir = Join-Path $parent $SITE
Start-Transcript -Path (Join-Path $here 'logs\put-online-log.txt') -Append | Out-Null

function Say($text) { Write-Host ""; Write-Host "== $text" -ForegroundColor Cyan }
function Fail($text) {
    Write-Host ""
    Write-Host $text -ForegroundColor Red
    Write-Host "Nothing is lost: fix it and double-click windows\put-online.bat again. Log: logs\put-online-log.txt"
    Stop-Transcript | Out-Null
    exit 1
}
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
}
function Need([string]$exe, [string]$wingetId) {
    if (Get-Command $exe -ErrorAction SilentlyContinue) { return }
    Write-Host "Installing $wingetId ..."
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) { Fail "winget is missing, so $wingetId cannot be installed automatically. Install it by hand, then run this again." }
    winget install -e --id $wingetId --accept-package-agreements --accept-source-agreements --silent
    Refresh-Path
    if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { Fail "$wingetId was installed, but Windows does not find it yet. Close this window and double-click put-online.bat again." }
}
function Plain([Security.SecureString]$s) {
    $b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }
}
function Setting([string]$name) {
    if (-not (Test-Path $settings)) { return '' }
    foreach ($l in Get-Content $settings -Encoding UTF8) {
        if ($l -match "^\s*$name\s*=\s*(.*)$") { return ($Matches[1] -replace '[\uFEFF\u200B-\u200D\u2060\u00A0]', '').Trim() }
    }
    return ''
}
function Repo-Exists([string]$name) {
    # a 'Could not resolve' message here only means: not made yet
    $null = cmd /c "gh repo view $owner/$name --json name >nul 2>&1"
    return ($LASTEXITCODE -eq 0)
}
function Set-Secret([string]$repo, [string]$name, [string]$value) {
    # through stdin, so the value never shows up in a command line or the log
    $value | gh secret set $name -R "$owner/$repo" | Out-Null
    if ($LASTEXITCODE -ne 0) { Fail "Could not save the secret $name in $repo." }
    Write-Host "   secret $name in $repo"
}
function Set-Var([string]$repo, [string]$name, [string]$value) {
    gh variable set $name -R "$owner/$repo" --body $value | Out-Null
    if ($LASTEXITCODE -ne 0) { Fail "Could not save the setting $name in $repo." }
    Write-Host "   setting $name = $value in $repo"
}
function Commit-All([string]$dir, [string]$message) {
    Push-Location $dir
    git add -A
    git diff --cached --quiet
    if ($LASTEXITCODE -ne 0) { git commit -q -m $message }
    Pop-Location
}
function Publish-Repo([string]$dir, [string]$name, [string]$visibility) {
    Push-Location $dir
    if (Repo-Exists $name) {
        git remote get-url origin 2>$null | Out-Null
        if ($LASTEXITCODE -ne 0) { git remote add origin "https://github.com/$owner/$name.git" }
        git push -u origin main
    } else {
        gh repo create "$owner/$name" "--$visibility" --source . --remote origin --push
    }
    $ok = ($LASTEXITCODE -eq 0)
    Pop-Location
    if (-not $ok) { Fail "Could not put $name on GitHub. If it says 'rejected', the repository on GitHub has changes this folder lacks: tell Claude." }
    Write-Host "   $name is on GitHub ($visibility)" -ForegroundColor Green
}
function Init-Repo([string]$dir) {
    if (-not (Test-Path (Join-Path $dir '.git'))) {
        Push-Location $dir
        git init -q -b main
        Pop-Location
    }
}

# ---------------------------------------------------------------- 0 checks
Say 'Step 1 of 7: checks'
if (-not (Test-Path $py)) { Fail "The program is not installed yet. Double-click windows\setup.bat first." }
if ((Setting 'ANTHROPIC_API_KEY') -notlike 'sk-ant-*') { Fail "No Claude key yet. Double-click windows\use-claude.bat first, then this one." }
$adminRunning = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -match 'run\.py.*admin' }
if ($adminRunning) { Fail "The admin is still open. Close its black window first (the database must not change while it is copied)." }
Need 'git' 'Git.Git'
Need 'gh' 'GitHub.cli'
Write-Host "   git and the GitHub tool are there."

# ---------------------------------------------------------------- 1 sign in
Say 'Step 2 of 7: sign in to GitHub (in your browser)'
gh auth status 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Host 'A code appears below and your browser opens: sign in to GitHub there and type the code.'
    Write-Host 'No GitHub account yet? Make one on that page (free).'
    gh auth login --hostname github.com --git-protocol https --web --scopes workflow
    if ($LASTEXITCODE -ne 0) { Fail "Signing in to GitHub did not finish." }
} else {
    $scopes = (gh auth status 2>&1 | Out-String)
    if ($scopes -notmatch 'workflow') {
        Write-Host 'GitHub needs one more permission (to put the daily run online). Your browser opens once more.'
        gh auth refresh --hostname github.com --scopes workflow
    }
}
gh auth setup-git | Out-Null
$owner = (gh api user --jq .login).Trim()
$ownerId = (gh api user --jq .id).Trim()
if (-not $owner) { Fail "Could not read your GitHub name." }
Write-Host "   signed in as $owner" -ForegroundColor Green
if (-not (git config --global user.name)) { git config --global user.name $owner }
if (-not (git config --global user.email)) { git config --global user.email "$ownerId+$owner@users.noreply.github.com" }

# ---------------------------------------------------------------- 2 code
Say 'Step 3 of 7: the code (public repository opencalls)'
$wf = Join-Path $here '.github\workflows'
New-Item -ItemType Directory -Force -Path $wf | Out-Null
Copy-Item (Join-Path $here 'templates\workflows\run.yml') (Join-Path $wf 'run.yml') -Force
$old = Join-Path $wf 'weekly.yml'
if (Test-Path $old) { Remove-Item $old -Force; Write-Host '   removed the old weekly run (it is daily now: run.yml)' }
Init-Repo $here
Push-Location $here
git add -A
# the public repository must never hold your keys or data
$tracked = (git ls-files) -join "`n"
if ($tracked -match '(?m)(^|/)settings\.env$|\.sqlite|subscribers\.txt|(^|/)\.venv/') {
    Pop-Location
    Fail "Safety stop: a private file (settings.env, the database or the email list) would become public. Nothing was uploaded. Tell Claude."
}
Pop-Location
Commit-All $here 'Open calls: code and the daily run'
Publish-Repo $here $CODE 'public'

# ---------------------------------------------------------------- 3 data
Say 'Step 4 of 7: the data (PRIVATE repository opencalls-data)'
New-Item -ItemType Directory -Force -Path $dataDir | Out-Null
$fresh = -not (Test-Path (Join-Path $dataDir '.git'))
if ($fresh -and (Repo-Exists $DATA)) {
    # it exists on GitHub already (an earlier try): take that one
    Remove-Item $dataDir -Recurse -Force
    gh repo clone "$owner/$DATA" $dataDir
    $fresh = $false
}
if ($fresh) {
    Copy-Item -Path (Join-Path $here 'templates\data-repo\*') -Destination $dataDir -Recurse -Force
    $dwf = Join-Path $dataDir '.github\workflows'
    New-Item -ItemType Directory -Force -Path $dwf | Out-Null
    Copy-Item (Join-Path $here 'templates\workflows\apply-review.yml') (Join-Path $dwf 'apply-review.yml') -Force
    Copy-Item (Join-Path $here 'data\sources.csv') $dataDir -Force
    $db = Join-Path $here 'data\opencalls.sqlite'
    if (Test-Path $db) {
        # fold the write-ahead log into the file, then copy it
        & $py -c "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.execute('PRAGMA wal_checkpoint(TRUNCATE)'); c.close()" $db
        Copy-Item $db (Join-Path $dataDir 'opencalls.sqlite') -Force
        Write-Host '   your database (all reviews so far) goes along'
    }
    $seen = Join-Path $here 'data\seen.json'
    if (Test-Path $seen) { Copy-Item $seen (Join-Path $dataDir 'overheid-seen.json') -Force }
    Init-Repo $dataDir
    Commit-All $dataDir 'Open calls: data'
}
Publish-Repo $dataDir $DATA 'private'

# ---------------------------------------------------------------- 4 site
Say 'Step 5 of 7: the website (public repository opencalls-site)'
New-Item -ItemType Directory -Force -Path $siteDir | Out-Null
$fresh = -not (Test-Path (Join-Path $siteDir '.git'))
if ($fresh -and (Repo-Exists $SITE)) {
    Remove-Item $siteDir -Recurse -Force
    gh repo clone "$owner/$SITE" $siteDir
    $fresh = $false
}
if ($fresh) {
    Copy-Item (Join-Path $here 'templates\site-repo\README.md') $siteDir -Force
    Copy-Item (Join-Path $here 'frontend\index.html') $siteDir -Force
    New-Item -ItemType File -Force -Path (Join-Path $siteDir '.nojekyll') | Out-Null
    Init-Repo $siteDir
    Commit-All $siteDir 'Open calls: website'
}
Publish-Repo $siteDir $SITE 'public'
gh api -X POST "repos/$owner/$SITE/pages" -f "build_type=legacy" -f "source[branch]=main" -f "source[path]=/" 2>$null | Out-Null
$siteUrl = "https://$owner.github.io/$SITE/"
Write-Host "   GitHub Pages is on: $siteUrl" -ForegroundColor Green
$env:SITE_URL = $siteUrl
& $py run.py publish --data $dataDir --site $siteDir --message 'First publish'
if ($LASTEXITCODE -ne 0) { Write-Host '   (the approved calls go up with the first daily run instead)' -ForegroundColor Yellow }

# ---------------------------------------------------------------- 5 token
Say 'Step 6 of 7: one key for the daily run'
$secretList = (gh secret list -R "$owner/$CODE" 2>$null | Out-String)
$tokenNeeded = -not ($secretList -match '(?m)^DATA_REPO_TOKEN\s')
if (-not $tokenNeeded) {
    $again = Read-Host 'The daily run already has its key. Make a new one? (Y/N, usually N)'
    if ($again -match '^[yYjJ]') { $tokenNeeded = $true }
}
if ($tokenNeeded) {
    Write-Host 'The daily run needs permission to save into opencalls-data and opencalls-site, and only those two.'
    Write-Host 'Your browser opens on GitHub. Fill in:'
    Write-Host '   Token name:          opencalls daily run'
    Write-Host '   Expiration:          the longest it offers (put the date in your calendar: the run stops then)'
    Write-Host '   Repository access:   Only select repositories > opencalls-data and opencalls-site'
    Write-Host '   Permissions:         Repository permissions > Contents: Read and write, Issues: Read and write'
    Write-Host '   Then Generate token, and copy it.'
    Read-Host 'Press Enter to open the page'
    Start-Process 'https://github.com/settings/personal-access-tokens/new'
    $token = ((Plain (Read-Host 'Paste the token (starts with github_pat_; it stays hidden) and press Enter' -AsSecureString)) -replace '[\uFEFF\u200B-\u200D\u2060\u00A0]', '').Trim()
    if (-not $token.StartsWith('github_pat_')) { Fail "That does not look like a fine-grained token (they start with github_pat_)." }
    $check = $null
    try {
        $check = Invoke-RestMethod -Uri "https://api.github.com/repos/$owner/$DATA" -Headers @{ Authorization = "Bearer $token"; 'User-Agent' = 'opencalls-setup' }
    } catch { }
    if (-not $check) { Fail "The token cannot see opencalls-data. Check 'Only select repositories' and try again." }
    Set-Secret $CODE 'DATA_REPO_TOKEN' $token
    Set-Secret $CODE 'SITE_REPO_TOKEN' $token
    Set-Secret $DATA 'SITE_REPO_TOKEN' $token
    $token = $null
}

# ---------------------------------------------------------------- 6 settings
Say 'Step 7 of 7: settings for the daily run'
Set-Var $CODE 'DATA_REPO' "$owner/$DATA"
Set-Var $CODE 'SITE_REPO' "$owner/$SITE"
Set-Var $CODE 'AI_MODEL' 'anthropic:claude-haiku-5-5'
Set-Var $CODE 'SITE_URL' $siteUrl
Set-Var $DATA 'CODE_REPO' "$owner/$CODE"
Set-Var $DATA 'SITE_REPO' "$owner/$SITE"
Set-Secret $CODE 'ANTHROPIC_API_KEY' (Setting 'ANTHROPIC_API_KEY')
$contact = Setting 'CONTACT'
if ($contact) { Set-Secret $CODE 'CONTACT_EMAIL' $contact }
foreach ($m in 'SMTP_HOST', 'SMTP_PORT', 'SMTP_USER', 'SMTP_PASSWORD', 'DIGEST_FROM', 'IMAP_USER', 'IMAP_PASSWORD', 'IMAP_FOLDER') {
    $v = Setting $m
    if ($v) { Set-Secret $CODE $m $v }
}
$subs = Join-Path $here 'data\subscribers.txt'
if (Test-Path $subs) {
    $to = (Get-Content $subs -Encoding UTF8 | ForEach-Object { ($_ -split '#')[0].Trim() } | Where-Object { $_ -match '@' }) -join ','
    if ($to) { Set-Secret $CODE 'DIGEST_TO' $to }
}
# so the admin finds the synced folders and puts the right links in the feed
$lines = @()
if (Test-Path $settings) { $lines = @(Get-Content $settings -Encoding UTF8 | Where-Object { $_ -notmatch '^\s*SITE_URL\s*=' }) }
$lines += "SITE_URL=$siteUrl"
[IO.File]::WriteAllLines($settings, [string[]]$lines, (New-Object Text.UTF8Encoding($false)))

Say 'Starting the first daily run on GitHub'
Start-Sleep -Seconds 5
gh workflow enable run.yml -R "$owner/$CODE" 2>$null | Out-Null
gh workflow run run.yml -R "$owner/$CODE"
if ($LASTEXITCODE -ne 0) { Write-Host '   Could not start it now; it starts by itself tomorrow morning.' -ForegroundColor Yellow }

Set-Content -Path (Join-Path $here 'data\online.txt') -Value "Online since $(Get-Date -Format 'yyyy-MM-dd'): $siteUrl" -Encoding ASCII
Write-Host ""
Write-Host "All done." -ForegroundColor Green
Write-Host "   The daily run:   https://github.com/$owner/$CODE/actions   (the first one is running now; about an hour)"
Write-Host "   Review on phone: https://github.com/$owner/$DATA/issues"
Write-Host "   The website:     $siteUrl   (can take a few minutes the first time)"
Write-Host "   Start admin.bat now syncs with GitHub by itself: Get latest data, then review, then Publish."
Stop-Transcript | Out-Null
Start-Process "https://github.com/$owner/$CODE/actions"
