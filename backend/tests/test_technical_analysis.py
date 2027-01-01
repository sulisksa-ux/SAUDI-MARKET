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



def random_market_bars(n=900, seed=1):
    returns = np.random.default_rng(seed).normal(0.0006, 0.015, n)
    close = 100 * np.exp(np.cumsum(returns))
    open_ = np.r_[close[0], close[:-1]]
    return pd.DataFrame({
        "open": open_,
        "high": np.maximum(open_, close) * 1.01,
        "low": np.minimum(open_, close) * 0.99,
        "close": close,
    }, index=pd.date_range("2022-01-01", periods=n))


def test_no_lookahead_indicators_are_prefix_stable():
    frame = random_market_bars()
    short = calculate_indicators(frame.iloc[:600])
    full = calculate_indicators(frame)
    pd.testing.assert_series_equal(
        short["buy_signal"],
        full["buy_signal"].iloc[:600],
    )


def test_transaction_costs_reduce_strategy_return():
    frame = random_market_bars()
    free = run_backtest(frame, cost_per_side=0)
    charged = run_backtest(frame, cost_per_side=0.01)
    assert free["trades"] > 0
    assert charged["return_pct"] < free["return_pct"]


def test_recent_backtest_window_is_applied_after_indicator_warmup():
    frame = random_market_bars()
    result = run_backtest(frame, cost_per_side=0.002, last_bars=300)
    assert result["bars"] == 300
    assert result["trades"] >= 0


def test_position_weight_caps_at_maximum():
    from technical_analysis import MAX_POSITION_WEIGHT
    assert position_weight(100, 0.001) == MAX_POSITION_WEIGHT


def test_backtest_uses_requested_initial_capital_and_reports_equity():
    frame = prepare_ohlcv(sample_bars().to_dict("records"))
    result = run_backtest(frame, initial_capital=10_000)
    assert result["initial_capital"] == 10_000
    assert result["final_equity"] > 0
    assert result["cash_balance"] >= 0
    assert result["profit_loss"] == pytest.approx(result["final_equity"] - 10_000, abs=0.01)


def test_backtest_rejects_non_positive_initial_capital():
    frame = prepare_ohlcv(sample_bars().to_dict("records"))
    with pytest.raises(AnalysisDataError):
        run_backtest(frame, initial_capital=0)
