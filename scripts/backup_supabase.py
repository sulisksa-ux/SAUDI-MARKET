#!/usr/bin/env python3
"""Create an encrypted PostgreSQL custom-format backup and upload it to private Supabase Storage.

Secrets are read from process environment first, then from the repository-root .env file.
The encryption key is never uploaded. This script never changes the source database.
"""
from __future__ import annotations

import base64
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAGIC = b"SMBK1"


def load_env_file() -> None:
    env_file = ROOT / ".env"
    if not env_file.is_file():
        return
    for raw_line in env_file.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name, value = name.strip(), value.strip()
        if value and value[0:1] in ("'", '"') and value[-1:] == value[0:1]:
            value = value[1:-1]
        if name and name not in os.environ:
            os.environ[name] = value


def required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required setting: {name}")
    return value


def main() -> int:
    load_env_file()
    container = os.getenv("BACKUP_DB_CONTAINER", "saudi_market_db").strip()
    db_name = required("POSTGRES_DB")
    db_user = required("POSTGRES_USER")
    project_url = required("SUPABASE_URL").rstrip("/")
    service_key = required("SUPABASE_SERVICE_ROLE_KEY")
    bucket = os.getenv("SUPABASE_BACKUP_BUCKET", "saudi-market-backups").strip()
    encryption_key = base64.b64decode(required("BACKUP_ENCRYPTION_KEY"), validate=True)
    if len(encryption_key) != 32:
        raise RuntimeError("BACKUP_ENCRYPTION_KEY must decode to exactly 32 bytes.")
    if not bucket or "/" in bucket:
        raise RuntimeError("SUPABASE_BACKUP_BUCKET must be a bucket name, not a path.")

    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as exc:
        raise RuntimeError("Install scripts/requirements-backup.txt before running backups.") from exc

    command = [
        "docker", "exec", "-i", container,
        "pg_dump", "-U", db_user, "-d", db_name, "-Fc",
    ]
    dump = subprocess.run(command, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout
    if not dump:
        raise RuntimeError("pg_dump returned an empty backup.")

    from secrets import token_bytes
    nonce = token_bytes(12)
    encrypted = MAGIC + nonce + AESGCM(encryption_key).encrypt(nonce, dump, MAGIC)

    now = datetime.now(timezone.utc)
    relative_path = f"saudi-market/{now:%Y/%m/%d}/saudi-market-{now:%Y%m%dT%H%M%SZ}.dump.enc"
    local_dir = ROOT / "backups"
    local_dir.mkdir(parents=True, exist_ok=True)
    local_file = local_dir / Path(relative_path).name
    local_file.write_bytes(encrypted)

    object_path = "/".join(urllib.parse.quote(part, safe="") for part in relative_path.split("/"))
    bucket_path = urllib.parse.quote(bucket, safe="")
    url = f"{project_url}/storage/v1/object/{bucket_path}/{object_path}"
    request = urllib.request.Request(
        url,
        data=encrypted,
        method="POST",
        headers={
            "Authorization": f"Bearer {service_key}",
            "apikey": service_key,
            "Content-Type": "application/octet-stream",
            "x-upsert": "false",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            if response.status not in (200, 201):
                raise RuntimeError(f"Supabase Storage upload returned HTTP {response.status}.")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Supabase Storage upload failed with HTTP {exc.code}. Check the private bucket and credentials.") from None

    print("Backup completed.")
    print(f"Encrypted local file: {local_file}")
    print(f"Supabase object: {bucket}/{relative_path}")
    print(f"Encrypted bytes: {len(encrypted)}")
    print("The database was read only; no rows, tables, or volumes were changed.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except subprocess.CalledProcessError as exc:
        print(f"Backup command failed (exit code {exc.returncode}). Check that the database container is running.", file=sys.stderr)
        raise SystemExit(1)
    except Exception as exc:
        print(f"Backup failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
