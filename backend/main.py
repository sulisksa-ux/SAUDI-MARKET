import os
import csv
import io
from urllib.parse import urlsplit

import requests
import psycopg
from psycopg.rows import dict_row
from fastapi import FastAPI, HTTPException, Query, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(
    title="Saudi Market API",
    version="0.2.0",
    description="Local Saudi market analysis platform — analysis only"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:8092", "http://127.0.0.1:8092"],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

DB_URL = os.getenv("DATABASE_URL", "")
SAHMK_KEY = os.getenv("SAHMK_API_KEY", "").strip()
SAHMK_BASE = os.getenv("SAHMK_BASE_URL", "https://api.sahmk.sa/api/v1").rstrip("/")
IMPORT_TOKEN = os.getenv("COMPANY_IMPORT_TOKEN", "").strip()


def db_connect():
    """Parse URL into explicit fields for stable database connection."""
    u = urlsplit(DB_URL)
    if not u.hostname or not u.path.strip("/") or not u.username:
        raise RuntimeError("DATABASE_URL is incomplete")
    return psycopg.connect(
        host=u.hostname,
        port=u.port or 5432,
        dbname=u.path.lstrip("/"),
        user=u.username,
        password=u.password,
        connect_timeout=5,
    )


def ensure_schema():
    """Safe additive migration; does not drop or recreate existing data."""
    with db_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                ALTER TABLE companies
                  ADD COLUMN IF NOT EXISTS market TEXT NOT NULL DEFAULT 'Main Market',
                  ADD COLUMN IF NOT EXISTS listing_status TEXT NOT NULL DEFAULT 'unknown';
                CREATE INDEX IF NOT EXISTS idx_companies_name_en
                  ON companies (lower(name_en));
                CREATE INDEX IF NOT EXISTS idx_companies_sector
                  ON companies (sector);
            """)


@app.on_event("startup")
def startup():
    ensure_schema()


def db_check():
    with db_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
            return cur.fetchone()[0] == 1


@app.get("/health")
def health():
    try:
        connected = db_check()
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"database_not_ready: {type(exc).__name__}")
    return {
        "ok": True,
        "service": "saudi-market-api",
        "database": "connected" if connected else "error",
        "version": app.version,
    }


@app.get("/api/config/status")
def config_status():
    return {
        "provider": "SAHMK",
        "api_key_configured": bool(SAHMK_KEY),
        "company_import_enabled": bool(IMPORT_TOKEN),
        "mode": "analysis_only",
        "note": "Secrets are never returned by this endpoint."
    }


@app.get("/api/companies")
def companies(
    q: str = Query(default="", max_length=100),
    sector: str = Query(default="", max_length=100),
    market: str = Query(default="Main Market", max_length=50),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    clauses = ["market = %s"]
    params = [market]
    if q.strip():
        clauses.append("(symbol ILIKE %s OR name_en ILIKE %s OR COALESCE(name_ar,'') ILIKE %s)")
        term = f"%{q.strip()}%"
        params.extend([term, term, term])
    if sector.strip():
        clauses.append("sector = %s")
        params.append(sector.strip())
    where = " AND ".join(clauses)
    with db_connect() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f"SELECT COUNT(*) AS total FROM companies WHERE {where}", params)
            total = cur.fetchone()["total"]
            cur.execute(
                f"""SELECT symbol, name_ar, name_en, sector, market, listing_status,
                           source, updated_at
                    FROM companies WHERE {where}
                    ORDER BY symbol LIMIT %s OFFSET %s""",
                params + [limit, offset],
            )
            rows = cur.fetchall()
    return {"total": total, "limit": limit, "offset": offset, "items": rows}


@app.get("/api/sectors")
def sectors():
    with db_connect() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT sector, COUNT(*) AS companies_count
                FROM companies
                WHERE market = 'Main Market' AND sector IS NOT NULL AND sector <> ''
                GROUP BY sector ORDER BY sector
            """)
            return {"items": cur.fetchall()}


@app.post("/api/admin/companies/import-csv")
async def import_companies_csv(file: UploadFile = File(...), token: str = Query(default="")):
    """Import CSV. Required: symbol,name_en,sector; optional: name_ar,market,listing_status."""
    if not IMPORT_TOKEN or token != IMPORT_TOKEN:
        raise HTTPException(status_code=403, detail="Company import is not authorized.")
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Upload a CSV file.")
    raw = await file.read()
    if len(raw) > 5_000_000:
        raise HTTPException(status_code=413, detail="CSV file is too large (maximum 5 MB).")
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
        required = {"symbol", "name_en", "sector"}
        if not reader.fieldnames or not required.issubset({h.strip().lower() for h in reader.fieldnames}):
            raise ValueError("CSV headers must include symbol,name_en,sector")
        rows = []
        for row in reader:
            normalized = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
            symbol, name_en, sector = normalized.get("symbol", ""), normalized.get("name_en", ""), normalized.get("sector", "")
            if not symbol or not symbol.isdigit() or not name_en or not sector:
                continue
            rows.append((
                symbol, normalized.get("name_ar") or None, name_en, sector,
                normalized.get("market") or "Main Market",
                normalized.get("listing_status") or "listed",
            ))
    except (UnicodeDecodeError, csv.Error, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid CSV: {exc}")
    if not rows:
        raise HTTPException(status_code=400, detail="No valid company rows found.")
    with db_connect() as conn:
        with conn.cursor() as cur:
            cur.executemany("""
                INSERT INTO companies
                    (symbol, name_ar, name_en, sector, market, listing_status, source, updated_at)
                VALUES (%s,%s,%s,%s,%s,%s,'Saudi Exchange CSV import',NOW())
                ON CONFLICT (symbol) DO UPDATE SET
                    name_ar = COALESCE(EXCLUDED.name_ar, companies.name_ar),
                    name_en = EXCLUDED.name_en,
                    sector = EXCLUDED.sector,
                    market = EXCLUDED.market,
                    listing_status = EXCLUDED.listing_status,
                    source = EXCLUDED.source,
                    updated_at = NOW()
            """, rows)
    return {"ok": True, "imported_rows": len(rows), "source": "Saudi Exchange CSV import"}


def provider_get(path: str):
    if not SAHMK_KEY:
        raise HTTPException(status_code=424, detail="SAHMK_API_KEY is not configured.")
    try:
        response = requests.get(
            f"{SAHMK_BASE}{path}",
            headers={"X-API-Key": SAHMK_KEY},
            timeout=15,
        )
    except requests.RequestException as exc:
        raise HTTPException(status_code=502, detail=f"provider_connection_error: {type(exc).__name__}")
    if response.status_code == 429:
        raise HTTPException(status_code=429, detail="Provider rate limit reached. Do not retry repeatedly.")
    if response.status_code in (401, 403):
        raise HTTPException(status_code=502, detail="Provider rejected the API key or access permissions.")
    if not response.ok:
        raise HTTPException(status_code=502, detail=f"Provider returned HTTP {response.status_code}.")
    try:
        return response.json()
    except ValueError:
        raise HTTPException(status_code=502, detail="Provider returned a non-JSON response.")


@app.get("/api/provider/quote/{symbol}")
def quote(symbol: str):
    if not symbol.isdigit():
        raise HTTPException(status_code=400, detail="Use the numeric Saudi Exchange symbol, e.g. 2222.")
    return provider_get(f"/quote/{symbol}/")


@app.get("/api/provider/market-summary")
def market_summary():
    return provider_get("/market/summary/")


@app.get("/api/analysis/readiness")
def analysis_readiness():
    with db_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM companies WHERE market = 'Main Market'")
            company_count = cur.fetchone()[0]
    return {
        "technical_engine": "foundation_only",
        "main_market_companies_loaded": company_count,
        "historical_data": "not_connected_yet",
        "financial_statements": "not_connected_yet",
        "broker_connection": "not_connected",
        "trading_execution": False,
        "message": "Historical OHLCV data is required before technical indicators can be calculated reliably."
    }
