import os
import csv
import io
from urllib.parse import urlsplit

import psycopg
from sahmk import SahmkClient, SahmkError
from fastapi.encoders import jsonable_encoder
from psycopg.rows import dict_row
from fastapi import FastAPI, HTTPException, Query, UploadFile, File, Header
from fastapi.middleware.cors import CORSMiddleware
from validation import validate_symbol
from technical_analysis import AnalysisDataError, prepare_ohlcv, scan_latest, run_backtest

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
DB_HOST = os.getenv("DB_HOST", "").strip()
DB_PORT = int(os.getenv("DB_PORT", "5432"))
DB_NAME = os.getenv("DB_NAME", "").strip()
DB_USER = os.getenv("DB_USER", "").strip()
DB_PASSWORD = os.getenv("DB_PASSWORD", "")
SAHMK_KEY = os.getenv("SAHMK_API_KEY", "").strip()
SAHMK_BASE = os.getenv("SAHMK_BASE_URL", "https://api.sahmk.sa/api/v1").rstrip("/")
IMPORT_TOKEN = os.getenv("COMPANY_IMPORT_TOKEN", "").strip()


def db_connect():
    """Prefer discrete settings so special characters in passwords are safe."""
    if DB_HOST and DB_NAME and DB_USER:
        return psycopg.connect(host=DB_HOST, port=DB_PORT, dbname=DB_NAME,
                               user=DB_USER, password=DB_PASSWORD, connect_timeout=5)
    u = urlsplit(DB_URL)
    if not u.hostname or not u.path.strip("/") or not u.username:
        raise RuntimeError("Database connection settings are incomplete")
    return psycopg.connect(host=u.hostname, port=u.port or 5432,
                           dbname=u.path.lstrip("/"), user=u.username,
                           password=u.password, connect_timeout=5)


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
async def import_companies_csv(file: UploadFile = File(...), token: str = Header(default="", alias="X-Admin-Token")):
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


def provider_call(method_name: str, *args, **kwargs):
    """Call the official SAHMK SDK without exposing provider credentials."""
    if not SAHMK_KEY:
        raise HTTPException(status_code=424, detail="SAHMK_API_KEY is not configured.")
    try:
        with SahmkClient(SAHMK_KEY, base_url=SAHMK_BASE, timeout=15, retries=1) as client:
            return jsonable_encoder(getattr(client, method_name)(*args, **kwargs))
    except SahmkError as exc:
        if exc.status_code == 429:
            raise HTTPException(status_code=429, detail="SAHMK rate limit reached.")
        if exc.status_code in (401, 403):
            raise HTTPException(status_code=424, detail="SAHMK rejected the key or the current plan does not include this data.")
        if exc.status_code == 404:
            raise HTTPException(status_code=404, detail="The requested market data was not found.")
        raise HTTPException(status_code=502, detail="SAHMK provider request failed.")


@app.get("/api/provider/quote/{symbol}")
def quote(symbol: str):
    validate_symbol(symbol)
    return provider_call("quote", symbol)


@app.get("/api/provider/market-summary")
def market_summary(index: str = Query(default="TASI", pattern="^(TASI|NOMU)$")):
    return provider_call("market_summary", index=index)


@app.get("/api/provider/historical/{symbol}")
def historical(
    symbol: str,
    from_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    to_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    interval: str = Query(default="1d", pattern="^(1d|1w|1mo|15min|30min|60min|5min|1min)$"),
    limit: int = Query(default=500, ge=1, le=2000),
    offset: int = Query(default=0, ge=0),
):
    validate_symbol(symbol)
    return provider_call("historical", symbol, from_date=from_date, to_date=to_date,
                         interval=interval, limit=limit, offset=offset)


@app.get("/api/provider/financials/{symbol}")
def financials(
    symbol: str,
    statement_type: str = Query(default="all", alias="type", pattern="^(all|income|balance|cashflow)$"),
    period: str = Query(default="annual", pattern="^(annual|quarterly)$"),
):
    validate_symbol(symbol)
    return provider_call("financials", symbol, type=statement_type, period=period)


@app.get("/api/provider/ratios/{symbol}")
def ratios(
    symbol: str,
    history: str = Query(default="latest", pattern="^(latest|3y|5y|10y|max)$"),
    period: str = Query(default="annual", pattern="^(annual|quarterly)$"),
):
    validate_symbol(symbol)
    return provider_call("ratios", symbol, history=history, period=period)


@app.get("/api/provider/companies")
def provider_companies(
    market: str = Query(default="TASI", pattern="^(TASI|NOMU)$"),
    search: str = Query(default="", max_length=100),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    return provider_call("companies", search=search or None, market=market, limit=limit, offset=offset)


@app.post("/api/admin/provider/sync-daily/{symbol}")
def sync_daily_history(
    symbol: str,
    from_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    to_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    admin_token: str = Header(default="", alias="X-Admin-Token"),
):
    """Fetch daily OHLCV and upsert it locally; never deletes existing prices."""
    validate_symbol(symbol)
    if not IMPORT_TOKEN or admin_token != IMPORT_TOKEN:
        raise HTTPException(status_code=403, detail="This operation is not authorized.")
    data = provider_call("historical", symbol, from_date=from_date, to_date=to_date,
                         interval="1d", limit=2000, offset=0)
    bars = data.get("data", []) if isinstance(data, dict) else []
    if not bars:
        return {"ok": True, "symbol": symbol, "saved": 0, "message": "No daily bars returned."}
    metadata = data.get("metadata") or {}
    delayed = data.get("is_delayed", metadata.get("is_delayed"))
    saved = 0
    with db_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO companies (symbol, name_en, sector, source)
                VALUES (%s, NULL, 'غير مصنف', 'SAHMK catalog')
                ON CONFLICT (symbol) DO NOTHING
            """, (symbol,))
            for bar in bars:
                trade_date = bar.get("date")
                if not trade_date:
                    continue
                cur.execute("""
                    INSERT INTO daily_prices
                        (symbol, trade_date, open, high, low, close, volume, source, is_delayed)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,'SAHMK',%s)
                    ON CONFLICT (symbol, trade_date, source) DO UPDATE SET
                        open=EXCLUDED.open, high=EXCLUDED.high, low=EXCLUDED.low,
                        close=EXCLUDED.close, volume=EXCLUDED.volume,
                        is_delayed=EXCLUDED.is_delayed
                """, (symbol, trade_date, bar.get("open"), bar.get("high"), bar.get("low"),
                      bar.get("close"), bar.get("volume"), delayed))
                saved += 1
    return {"ok": True, "symbol": symbol, "saved": saved, "source": "SAHMK",
            "is_delayed": delayed, "note": "Existing database rows were upserted, not deleted."}


@app.post("/api/admin/companies/sync-provider")
def sync_provider_companies(
    market: str = Query(default="TASI", pattern="^(TASI|NOMU)$"),
    admin_token: str = Header(default="", alias="X-Admin-Token"),
):
    """Import the provider's current listed-company directory; never delete local rows."""
    if not IMPORT_TOKEN or admin_token != IMPORT_TOKEN:
        raise HTTPException(status_code=403, detail="This operation is not authorized.")
    imported = 0
    offset = 0
    page_size = 500
    while True:
        page = provider_call("companies", market=market, limit=page_size, offset=offset)
        rows = page.get("results") or page.get("items") or page.get("companies") or []
        if not rows:
            break
        mapped = []
        for item in rows:
            symbol = str(item.get("symbol") or "").strip()
            if not symbol.isdigit():
                continue
            mapped.append((
                symbol,
                item.get("name_ar") or item.get("name") or None,
                item.get("name_en") or item.get("english_name") or item.get("name") or None,
                item.get("sector") or item.get("sector_name") or "غير مصنف",
                "Main Market" if market == "TASI" else "Nomu",
                item.get("status") or item.get("listing_status") or "listed",
            ))
        if mapped:
            with db_connect() as conn:
                with conn.cursor() as cur:
                    cur.executemany("""
                        INSERT INTO companies
                            (symbol, name_ar, name_en, sector, market, listing_status, source, updated_at)
                        VALUES (%s,%s,%s,%s,%s,%s,'SAHMK company directory',NOW())
                        ON CONFLICT (symbol) DO UPDATE SET
                            name_ar=COALESCE(EXCLUDED.name_ar, companies.name_ar),
                            name_en=COALESCE(EXCLUDED.name_en, companies.name_en),
                            sector=COALESCE(NULLIF(EXCLUDED.sector, 'غير مصنف'), companies.sector),
                            market=EXCLUDED.market,
                            listing_status=EXCLUDED.listing_status,
                            source='SAHMK company directory',
                            updated_at=NOW()
                    """, mapped)
            imported += len(mapped)
        if len(rows) < page_size:
            break
        offset += page_size
    return {"ok": True, "market": market, "imported_or_updated": imported,
            "note": "Local companies not returned by the provider were retained."}


@app.get("/api/prices/{symbol}")
def local_daily_prices(
    symbol: str,
    limit: int = Query(default=250, ge=1, le=2000),
):
    validate_symbol(symbol)
    with db_connect() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT trade_date, open, high, low, close, volume, source, is_delayed
                FROM daily_prices WHERE symbol=%s
                ORDER BY trade_date DESC LIMIT %s
            """, (symbol, limit))
            rows = cur.fetchall()
    return {"symbol": symbol, "count": len(rows), "items": rows}


@app.get("/api/analysis/readiness")
def analysis_readiness():
    with db_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM companies WHERE market = 'Main Market'")
            company_count = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM daily_prices")
            price_rows = cur.fetchone()[0]
    return {
        "technical_engine": "enabled",
        "main_market_companies_loaded": company_count,
        "historical_price_rows": price_rows,
        "historical_data": "SAHMK historical endpoint available; daily local sync is admin-protected",
        "financial_statements": "SAHMK endpoint available; plan-gated",
        "broker_connection": "not_connected",
        "trading_execution": False,
        "message": "The technical engine is available. Sync at least 200 completed daily OHLCV bars for each symbol before analysis."
    }



def load_local_ohlcv(symbol: str, limit: int):
    """Read locally stored daily OHLCV; never call an alternate data vendor."""
    with db_connect() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT trade_date, open, high, low, close, volume
                FROM (
                    SELECT trade_date, open, high, low, close, volume
                    FROM daily_prices
                    WHERE symbol=%s AND open IS NOT NULL AND high IS NOT NULL
                      AND low IS NOT NULL AND close IS NOT NULL
                    ORDER BY trade_date DESC
                    LIMIT %s
                ) recent
                ORDER BY trade_date ASC
            """, (symbol, limit))
            return cur.fetchall()


@app.get("/api/analysis/signals/{symbol}")
def technical_signal(symbol: str, capital: float = Query(default=10000, gt=0, le=100000000)):
    """Scan the latest completed locally stored daily bar; analysis only."""
    validate_symbol(symbol)
    rows = load_local_ohlcv(symbol, 2000)
    try:
        frame = prepare_ohlcv(rows)
        result = scan_latest(frame, capital=capital)
    except AnalysisDataError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {
        "symbol": symbol,
        "signal": result,
        "bars_available": len(frame),
        "source": "local_daily_prices",
        "execution": False,
        "disclaimer": "Research signal only; not a recommendation or order."
    }


@app.get("/api/analysis/backtest/{symbol}")
def technical_backtest(
    symbol: str,
    limit: int = Query(default=2000, ge=250, le=2000),
    cost_bps: float = Query(default=18, ge=0, le=500),
    capital: float = Query(default=10000, gt=0, le=100000000),
):
    """Run a historical simulation on local daily bars; no broker interaction."""
    validate_symbol(symbol)
    rows = load_local_ohlcv(symbol, limit)
    try:
        frame = prepare_ohlcv(rows)
        result = run_backtest(frame, cost_per_side=cost_bps / 10000, initial_capital=capital)
    except AnalysisDataError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {
        "symbol": symbol,
        "source": "local_daily_prices",
        "result": result,
        "execution": False
    }
