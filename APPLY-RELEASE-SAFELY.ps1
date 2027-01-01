param(
    [string]$ProjectRoot = "C:\Users\user\Desktop\SAUDI-MARKET"
)

$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $ProjectRoot

if (-not (Test-Path -LiteralPath ".git")) { throw "Project folder is not a Git repository." }
if (-not (Test-Path -LiteralPath ".env")) { throw "Local .env is missing. No update was performed." }

$Remote = (git remote get-url origin).Trim()
if ($LASTEXITCODE -ne 0 -or $Remote -notmatch "github.com[:/]sulisksa-ux/SAUDI-MARKET(\.git)?$") {
    throw "The origin remote is not the expected SAUDI-MARKET repository."
}

$DockerCommand = Get-Command docker -ErrorAction SilentlyContinue
$Docker = if ($DockerCommand) { $DockerCommand.Source } else {
    Join-Path $env:LOCALAPPDATA "Programs\DockerDesktop\resources\bin\docker.exe"
}
if (-not (Test-Path -LiteralPath $Docker)) { throw "Docker CLI was not found. Start Docker Desktop first." }
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { throw "Git CLI was not found." }

$DbContainer = "saudi_market_db"
$Running = & $Docker inspect --format "{{.State.Running}}" $DbContainer 2>$null
if ($LASTEXITCODE -ne 0 -or $Running -ne "true") {
    throw "The existing database container is not running. No update was performed."
}

$Stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$BackupRoot = Join-Path $env:USERPROFILE "SAUDI-MARKET-backups\release-$Stamp"
$ProjectBackup = Join-Path $BackupRoot "project-files"
$DatabaseBackup = Join-Path $BackupRoot "saudi-market-postgres.dump"
$Archive = Join-Path $BackupRoot "github-main.zip"
$Stage = Join-Path $BackupRoot "release"

New-Item -ItemType Directory -Path $BackupRoot -Force | Out-Null

Write-Host "Creating a full project-file backup..."
& robocopy $ProjectRoot $ProjectBackup /E /COPY:DAT /R:1 /W:1 /XD (Join-Path $ProjectRoot ".git")
$copyCode = $LASTEXITCODE
if ($copyCode -ge 8) { throw "Project backup failed (robocopy exit code $copyCode)." }

Write-Host "Creating a PostgreSQL backup..."
& $Docker exec $DbContainer sh -lc 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f /tmp/saudi-market-release.dump'
if ($LASTEXITCODE -ne 0) { throw "PostgreSQL backup failed." }
$CopySpec = "{0}:/tmp/saudi-market-release.dump" -f $DbContainer
& $Docker cp $CopySpec $DatabaseBackup
if ($LASTEXITCODE -ne 0) { throw "Copying the PostgreSQL backup failed." }
& $Docker exec $DbContainer rm -f /tmp/saudi-market-release.dump
if ($LASTEXITCODE -ne 0) { throw "Could not remove the temporary dump inside the container." }

Write-Host "Fetching the approved GitHub main branch..."
git fetch origin main
if ($LASTEXITCODE -ne 0) { throw "Git fetch failed." }
git archive --format=zip --output="$Archive" origin/main
if ($LASTEXITCODE -ne 0) { throw "Could not create the release archive from origin/main." }

New-Item -ItemType Directory -Path $Stage -Force | Out-Null
Expand-Archive -LiteralPath $Archive -DestinationPath $Stage -Force

Write-Host "Updating project files while preserving local .env, Git metadata, and backups..."
& robocopy $Stage $ProjectRoot /E /COPY:DAT /R:1 /W:1 /XF ".env"
$copyCode = $LASTEXITCODE
if ($copyCode -ge 8) { throw "Copying the release files failed (robocopy exit code $copyCode)." }

Write-Host "Validating Docker Compose..."
& $Docker compose config --quiet
if ($LASTEXITCODE -ne 0) { throw "Docker Compose validation failed. The previous project files are backed up." }

Write-Host "Rebuilding the app without deleting or recreating database volumes..."
& $Docker compose up -d --build
if ($LASTEXITCODE -ne 0) { throw "Docker Compose rebuild failed. Database volume was not deleted." }

Start-Sleep -Seconds 8
$Health = Invoke-RestMethod "http://127.0.0.1:8093/health" -TimeoutSec 20
if (-not $Health.ok -or $Health.database -ne "connected") {
    throw "API health check did not confirm a connected database."
}
$Web = Invoke-WebRequest "http://127.0.0.1:8092/" -UseBasicParsing -TimeoutSec 20
if ($Web.StatusCode -ne 200) { throw "Web interface did not return HTTP 200." }

Write-Host ""
Write-Host "SAUDI-MARKET release applied successfully." -ForegroundColor Green
Write-Host "Web: http://127.0.0.1:8092"
Write-Host "API health: http://127.0.0.1:8093/health"
Write-Host "Project backup: $ProjectBackup"
Write-Host "Database backup: $DatabaseBackup"
Write-Host "Local .env was preserved. No Docker volumes were deleted."
