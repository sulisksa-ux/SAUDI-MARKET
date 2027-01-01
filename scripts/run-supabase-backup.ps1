$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

if (-not (Test-Path ".env")) {
    throw "Missing local .env file. Copy .env.example to .env and configure it first."
}

python -m pip install -r scripts/requirements-backup.txt
if ($LASTEXITCODE -ne 0) { throw "Could not install backup dependencies." }

python scripts/backup_supabase.py
if ($LASTEXITCODE -ne 0) { throw "Supabase backup failed. Review the error above." }
