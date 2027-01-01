"""Technical indicators and paper backtesting for Saudi daily OHLCV data.

This module never places orders. Signals are evaluated on completed daily bars;
simulated entries/exits are priced at the following session open.
"""
from __future__ import annotations

import math
import pandas as pd

RISK_FRACTION = 0.01
MAX_POSITION_WEIGHT = 0.20
ATR_MULTIPLIER = 3.0
REQUIRED_COLUMNS = ("open", "high", "low", "close")


class AnalysisDataError(ValueError):
    """Raised when OHLCV data cannot support a reliable calculation."""


def prepare_ohlcv(rows) -> pd.DataFrame:
    """Normalize DB rows into ascending, numeric OHLCV bars."""
    frame = pd.DataFrame(rows)
    if frame.empty:
        raise AnalysisDataError("No historical price data is available.")
    aliases = {c: c.lower() for c in frame.columns}
    frame = frame.rename(columns=aliases)
    missing = [c for c in REQUIRED_COLUMNS if c not in frame.columns]
    if missing:
        raise AnalysisDataError("Missing OHLC columns: " + ", ".join(missing))
    if "trade_date" in frame.columns:
        frame = frame.set_index("trade_date")
    elif "date" in frame.columns:
        frame = frame.set_index("date")
    else:
        raise AnalysisDataError("Historical rows must include trade_date.")
    frame.index = pd.to_datetime(frame.index)
    for col in REQUIRED_COLUMNS:
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    frame = frame.dropna(subset=list(REQUIRED_COLUMNS)).sort_index()
    frame = frame[~frame.index.duplicated(keep="last")]
    if (frame[["open", "high", "low", "close"]] <= 0).any().any():
        raise AnalysisDataError("OHLC prices must be positive.")
    if (frame["high"] < frame[["open", "low", "close"]].max(axis=1)).any():
        raise AnalysisDataError("High price is inconsistent with OHLC values.")
    if (frame["low"] > frame[["open", "high", "close"]].min(axis=1)).any():
        raise AnalysisDataError("Low price is inconsistent with OHLC values.")
    return frame


def calculate_indicators(frame: pd.DataFrame) -> pd.DataFrame:
    """Calculate SMA(50/200), Wilder-style RSI/ATR and prior 20-bar breakout."""
    d = frame.copy()
    close = d["close"]
    d["sma50"] = close.rolling(50, min_periods=50).mean()
    d["sma200"] = close.rolling(200, min_periods=200).mean()

    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    rsi = 100 * gain / (gain + loss).replace(0, float("nan"))
    rsi = rsi.mask((gain + loss) == 0, 50.0).mask((loss == 0) & (gain > 0), 100.0)
    d["rsi14"] = rsi

    previous_close = close.shift(1)
    true_range = pd.concat(
        [(d["high"] - d["low"]),
         (d["high"] - previous_close).abs(),
         (d["low"] - previous_close).abs()],
        axis=1,
    ).max(axis=1)
    d["atr14"] = true_range.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    d["prior_high20"] = d["high"].rolling(20, min_periods=20).max().shift(1)
    trend = (close > d["sma200"]) & (d["sma50"] > d["sma200"])
    d["buy_signal"] = trend & (close > d["prior_high20"]) & (d["rsi14"] < 75)
    return d


def position_weight(price: float, atr: float) -> float:
    """Position fraction targeting 1% capital risk, capped at 20% exposure."""
    if not math.isfinite(price) or not math.isfinite(atr) or price <= 0 or atr <= 0:
        return 0.0
    return min(MAX_POSITION_WEIGHT, RISK_FRACTION * price / (ATR_MULTIPLIER * atr))


def scan_latest(frame: pd.DataFrame, capital: float = 10_000) -> dict | None:
    if not math.isfinite(capital) or capital <= 0:
        raise AnalysisDataError("Capital must be greater than zero.")
    d = calculate_indicators(frame).dropna(subset=["sma200", "atr14", "prior_high20", "rsi14"])
    if d.empty:
        raise AnalysisDataError("At least 200 completed daily bars are required.")
    row = d.iloc[-1]
    if not bool(row["buy_signal"]):
        return None
    weight = position_weight(float(row["close"]), float(row["atr14"]))
    return {
        "date": row.name.date().isoformat(),
        "close": round(float(row["close"]), 4),
        "stop_reference": round(float(row["close"] - ATR_MULTIPLIER * row["atr14"]), 4),
        "position_weight_pct": round(weight * 100, 2),
        "amount": round(capital * weight, 2),
        "rsi14": round(float(row["rsi14"]), 2),
        "atr14": round(float(row["atr14"]), 4),
    }


def run_backtest(frame: pd.DataFrame, cost_per_side: float = 0.0018,
                 last_bars: int | None = None,
                 initial_capital: float = 10_000) -> dict:
    """Long-only close-confirmed strategy with next-open simulated fills.

    Stop is checked on daily close (not intraday touch); this limitation is
    disclosed in the returned metadata. No leverage or short selling.
    """
    if not math.isfinite(initial_capital) or initial_capital <= 0:
        raise AnalysisDataError("Initial capital must be greater than zero.")
    if not math.isfinite(cost_per_side) or cost_per_side < 0 or cost_per_side >= 0.1:
        raise AnalysisDataError("Transaction cost must be between 0 and 10% per side.")
    d = calculate_indicators(frame).dropna(subset=["sma200", "atr14", "prior_high20", "rsi14"])
    if last_bars is not None:
        if last_bars < 2:
            raise AnalysisDataError("Backtest window must contain at least two bars.")
        d = d.iloc[-last_bars:]
    if len(d) < 2:
        raise AnalysisDataError("Insufficient valid bars for backtesting.")

    cash, units, stop = float(initial_capital), 0.0, None
    pending = None
    pending_atr = None
    trades = 0
    equity = []

    for row in d.itertuples():
        # Fill yesterday's close signal at today's open using yesterday's ATR.
        if pending == "buy" and units == 0:
            fraction = position_weight(float(row.open), float(pending_atr))
            allocation = cash * fraction
            if allocation > 0:
                units = allocation / float(row.open)
                cash -= allocation * (1 + cost_per_side)
                stop = float(row.open) - ATR_MULTIPLIER * float(pending_atr)
                trades += 1
        elif pending == "sell" and units > 0:
            cash += units * float(row.open) * (1 - cost_per_side)
            units, stop = 0.0, None

        pending, pending_atr = None, None
        if units > 0:
            # Close-confirmed stop/trend exit; actual simulated fill is next open.
            if float(row.close) < stop or float(row.close) < float(row.sma200):
                pending = "sell"
            stop = max(stop, float(row.close) - ATR_MULTIPLIER * float(row.atr14))
        elif bool(row.buy_signal):
            pending = "buy"
            pending_atr = float(row.atr14)

        equity.append(cash + units * float(row.close))

    curve = pd.Series(equity, index=d.index, dtype=float)
    peak = curve.cummax().clip(lower=float(initial_capital))
    final_position_value = units * float(d["close"].iloc[-1])
    final_equity = cash + final_position_value
    buy_hold = float(d["close"].iloc[-1] / d["close"].iloc[0] - 1) * 100
    return {
        "initial_capital": round(float(initial_capital), 2),
        "final_equity": round(float(final_equity), 2),
        "cash_balance": round(float(cash), 2),
        "position_value": round(float(final_position_value), 2),
        "profit_loss": round(float(final_equity - initial_capital), 2),
        "return_pct": round(float((final_equity / initial_capital - 1) * 100), 2),
        "max_drawdown_pct": round(float((curve / peak - 1).min() * 100), 2),
        "trades": trades,
        "buy_hold_pct": round(buy_hold, 2),
        "bars": int(len(d)),
        "from_date": d.index[0].date().isoformat(),
        "to_date": d.index[-1].date().isoformat(),
        "cost_per_side_pct": round(cost_per_side * 100, 4),
        "execution_model": "next_session_open",
        "stop_model": "daily_close_confirmed_not_intraday",
        "disclaimer": "Historical simulation only; not a forecast or investment recommendation.",
    }
