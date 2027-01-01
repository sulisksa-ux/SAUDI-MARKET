import numpy as np
import pandas as pd
import pytest

from technical_analysis import (
    AnalysisDataError, calculate_indicators, position_weight,
    prepare_ohlcv, run_backtest, scan_latest,
)


def sample_bars(n=260):
    dates = pd.bdate_range("2024-01-01", periods=n)
    close = np.linspace(20, 40, n) + np.sin(np.arange(n) / 5) * 0.25
    return pd.DataFrame({
        "trade_date": dates,
        "open": close * 0.999,
        "high": close * 1.01,
        "low": close * 0.99,
        "close": close,
        "volume": np.full(n, 100000),
    })


def test_prepare_ohlcv_orders_and_validates_rows():
    frame = prepare_ohlcv(sample_bars().iloc[::-1].to_dict("records"))
    assert frame.index.is_monotonic_increasing
    assert len(frame) == 260


def test_prepare_ohlcv_rejects_inconsistent_high():
    rows = sample_bars().to_dict("records")
    rows[-1]["high"] = 1
    with pytest.raises(AnalysisDataError):
        prepare_ohlcv(rows)


def test_indicators_include_expected_columns():
    frame = prepare_ohlcv(sample_bars().to_dict("records"))
    result = calculate_indicators(frame)
    assert {"sma50", "sma200", "rsi14", "atr14", "prior_high20", "buy_signal"} <= set(result.columns)
    assert result["sma200"].notna().sum() > 0


def test_position_weight_is_bounded_and_handles_invalid_atr():
    assert position_weight(100, 1) <= 0.20
    assert position_weight(100, 0) == 0


def test_backtest_returns_metrics_without_orders():
    frame = prepare_ohlcv(sample_bars().to_dict("records"))
    result = run_backtest(frame)
    assert "return_pct" in result
    assert "max_drawdown_pct" in result
    assert result["execution_model"] == "next_session_open"


def test_backtest_rejects_invalid_cost():
    frame = prepare_ohlcv(sample_bars().to_dict("records"))
    with pytest.raises(AnalysisDataError):
        run_backtest(frame, cost_per_side=-0.01)


def test_scan_requires_sufficient_history():
    frame = prepare_ohlcv(sample_bars(100).to_dict("records"))
    with pytest.raises(AnalysisDataError):
        scan_latest(frame)
