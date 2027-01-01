param(
    [string]$ProjectRoot = "C:\\Users\\user\\Desktop\\SAUDI-MARKET"
)

$ErrorActionPreference = "Stop"
Set-Location $ProjectRoot

function Assert-LastExitCode([string]$Action) {
    if ($LASTEXITCODE -ne 0) { throw "$Action failed (exit code $LASTEXITCODE)." }
}

if (-not (Test-Path ".git")) { throw "This folder is not a Git repository." }
if (-not (Test-Path ".env")) { throw "Local .env is missing. Restore your existing local settings before updating." }

$Branch = (git branch --show-current).Trim()
if ($Branch -ne "main") { throw "Switch to the main branch first. Current branch: $Branch" }

$Remote = (git remote get-url origin).Trim()
if ($Remote -notmatch "github.com[:/]sulisksa-ux/SAUDI-MARKET(\.git)?$") {
    throw "The origin remote is not the expected SAUDI-MARKET repository."
}

$Changes = git status --porcelain
if ($Changes) {
    Write-Host $Changes
    throw "Working tree has local changes. Commit or safely back them up before updating."
}

$DbContainer = "saudi_market_db"
$Running = docker inspect --format "{{.State.Running}}" $DbContainer 2>$null
if ($LASTEXITCODE -ne 0 -or $Running -ne "true") {
    throw "The existing database container is not running. No update was performed."
}

$Stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$BackupDir = Join-Path $env:USERPROFILE "SAUDI-MARKET-backups\pre-hybrid-$Stamp"
New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null

Copy-Item ".env" (Join-Path $BackupDir ".env") -Force
Write-Host "Saved local .env backup: $BackupDir"

$ContainerDump = "/tmp/saudi-market-pre-hybrid.dump"
$HostDump = Join-Path $BackupDir "saudi-market-postgres.dump"

docker exec $DbContainer sh -lc 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f /tmp/saudi-market-pre-hybrid.dump'
Assert-LastExitCode "PostgreSQL backup"

$CopySpec = "{0}:{1}" -f $DbContainer, $ContainerDump
docker cp $CopySpec $HostDump
Assert-LastExitCode "Copy PostgreSQL backup to Windows"

docker exec $DbContainer rm -f $ContainerDump
Assert-LastExitCode "Remove temporary database backup"

Write-Host "Database backup completed: $HostDump"
Write-Host "Fetching latest project files..."

git fetch origin
Assert-LastExitCode "Git fetch"

git pull --ff-only origin main
Assert-LastExitCode "Git pull"

# The old .env was tracked in Git. Restore the local copy after pulling its removal.
Copy-Item (Join-Path $BackupDir ".env") ".env" -Force

docker compose config --quiet
Assert-LastExitCode "Docker Compose configuration check"

Write-Host "Rebuilding SAUDI-MARKET services without deleting volumes..."
docker compose up -d --build
Assert-LastExitCode "Docker Compose rebuild"

Start-Sleep -Seconds 8
try {
    $Health = Invoke-RestMethod "http://127.0.0.1:8093/health" -TimeoutSec 15
    if (-not $Health.ok -or $Health.database -ne "connected") {
        throw "API health check did not confirm a connected database."
    }
    $Web = Invoke-WebRequest "http://127.0.0.1:8092/" -UseBasicParsing -TimeoutSec 15
    if ($Web.StatusCode -ne 200) { throw "Web interface did not return HTTP 200." }
} catch {
    Write-Host "Health check failed. Recent API logs:"
    docker compose logs --tail 80 api
    throw
}

Write-Host ""
Write-Host "SAUDI-MARKET update completed successfully." -ForegroundColor Green
Write-Host "API: http://127.0.0.1:8093/health"
Write-Host "Web: http://127.0.0.1:8092"
Write-Host "Database backup: $HostDump"
Write-Host "Environment backup: $(Join-Path $BackupDir '.env')"
Write-Host "No Docker volumes were deleted."
