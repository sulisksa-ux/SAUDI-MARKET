CREATE TABLE IF NOT EXISTS companies (
    symbol VARCHAR(12) PRIMARY KEY,
    name_ar TEXT,
    name_en TEXT,
    sector TEXT,
    source TEXT NOT NULL DEFAULT 'manual',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS daily_prices (
    id BIGSERIAL PRIMARY KEY,
    symbol VARCHAR(12) NOT NULL REFERENCES companies(symbol),
    trade_date DATE NOT NULL,
    open NUMERIC(18,6),
    high NUMERIC(18,6),
    low NUMERIC(18,6),
    close NUMERIC(18,6),
    volume BIGINT,
    source TEXT NOT NULL,
    is_delayed BOOLEAN,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(symbol, trade_date, source)
);

CREATE INDEX IF NOT EXISTS idx_daily_prices_symbol_date
    ON daily_prices(symbol, trade_date DESC);

-- Additive catalog metadata migration. Safe for existing databases.
ALTER TABLE companies
    ADD COLUMN IF NOT EXISTS market TEXT NOT NULL DEFAULT 'Main Market',
    ADD COLUMN IF NOT EXISTS listing_status TEXT NOT NULL DEFAULT 'unknown';

CREATE INDEX IF NOT EXISTS idx_companies_name_en ON companies (lower(name_en));
CREATE INDEX IF NOT EXISTS idx_companies_sector ON companies (sector);
