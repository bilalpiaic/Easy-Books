# Easy-Books - update to the latest version.
# Your data lives in %EB_DATA_DIR% (default %USERPROFILE%\.easy-books), OUTSIDE
# this folder, so it is never touched. install-and-run.ps1 runs Alembic on
# launch to migrate your data forward safely.
param([switch]$Rebuild)
$ErrorActionPreference = 'Stop'
# Native git exit codes must not become terminating errors (PowerShell 7.4+).
if (Get-Variable -Name PSNativeCommandUseErrorActionPreference -ErrorAction SilentlyContinue) {
  $PSNativeCommandUseErrorActionPreference = $false
}
Set-Location $PSScriptRoot
Write-Host "Updating Easy-Books - your data is left untouched." -ForegroundColor Yellow

if (-not (Test-Path (Join-Path $PSScriptRoot '.git'))) {
  Write-Host "This folder is not a git checkout (no .git). Clone from GitHub to use update.ps1." -ForegroundColor Red
  exit 1
}

$InstallerDrift = @(
  'backend/uv.lock',
  'frontend/public/version.json',
  'frontend/package-lock.json',
  'package-lock.json',
  'mobile/package-lock.json'
)
function Discard-InstallerDrift {
  # uv sync can rewrite backend/uv.lock; older installers dirtied
  # frontend/public/version.json; npm install rewrites package-lock.json
  # when npm/OS differ. All three block git pull --ff-only (#138 + Debian).
  # Per-path: a missing file must not abort the rest of the list.
  foreach ($f in $InstallerDrift) {
    git checkout -- $f 2>$null | Out-Null
  }
}

Discard-InstallerDrift

# Local-only FloatingStack experiment never shipped upstream and breaks next build.
$mobileDir = Join-Path $PSScriptRoot 'frontend\src\components\mobile'
$floatingStack = Join-Path $mobileDir 'FloatingStack.tsx'
if (Test-Path $floatingStack) {
  Write-Host "Removing local-only frontend/src/components/mobile (breaks next build)." -ForegroundColor Yellow
  Remove-Item -Recurse -Force $mobileDir
}
$layout = Join-Path $PSScriptRoot 'frontend\src\app\(dashboard)\layout.tsx'
if ((Test-Path $layout) -and (Select-String -Path $layout -Pattern 'FloatingStack' -Quiet)) {
  Write-Host "Restoring layout.tsx (local FloatingStack import)." -ForegroundColor Yellow
  git checkout -- 'frontend/src/app/(dashboard)/layout.tsx' 2>$null | Out-Null
}

git fetch --quiet origin 2>$null | Out-Null
$before = (git rev-parse HEAD).Trim()
# Prefer tracking branch when configured; fall back to origin/main so the
# first update.bat after install still works when upstream is missing.
git rev-parse --abbrev-ref --symbolic-full-name '@{u}' 2>$null | Out-Null
if ($LASTEXITCODE -eq 0) {
  $pull = git pull --ff-only 2>&1
} else {
  $pull = git pull --ff-only origin main 2>&1
}
if ($LASTEXITCODE -ne 0) {
  Write-Host ""
  Write-Host "git pull --ff-only failed - local files are blocking the update:" -ForegroundColor Red
  git status -sb
  Write-Host ""
  Write-Host "Safe fix for a script install (discards local commits in this folder only):" -ForegroundColor Yellow
  Write-Host ("  git checkout -- " + ($InstallerDrift -join ' '))
  Write-Host "  git fetch origin; git reset --hard origin/main"
  Write-Host "  .\update.bat"
  Write-Host "Your data under %USERPROFILE%\.easy-books is never touched." -ForegroundColor Yellow
  exit 1
}

git branch --set-upstream-to=origin/main 2>$null | Out-Null

Discard-InstallerDrift
$after = (git rev-parse HEAD).Trim()
# First run after install is usually already at origin/main - do not force a
# multi-minute -Rebuild. install-and-run.ps1 still rebuilds when HEAD moved
# or standalone\server.js is missing. Pass -Rebuild to force anyway.
if ($Rebuild -or ($before -ne $after)) {
  & "$PSScriptRoot\install-and-run.ps1" -Rebuild
} else {
  & "$PSScriptRoot\install-and-run.ps1"
}
