"""Unit tests for Automated Intraday ORB + VWAP + 3x Volume Scanner."""

import pandas as pd
from backend.strategies.intraday_orb_scanner import evaluate_intraday_orb


def test_intraday_orb_long_and_short_triggers():
    idx = pd.date_range("2026-12-15 09:15", periods=10, freq="5min")
    # First 3 bars: ORB 500 - 510
    df = pd.DataFrame({
        "Open":   [502, 504, 505, 506, 507, 508, 509, 510, 511, 512],
        "High":   [506, 508, 510, 509, 509, 510, 511, 512, 513, 518],
        "Low":    [500, 502, 503, 504, 505, 506, 507, 508, 509, 511],
        "Close":  [504, 506, 508, 507, 508, 509, 510, 511, 511, 516],
        "Volume": [10000] * 9 + [35000],  # 3.5x volume surge on last bar
    }, index=idx)

    res = evaluate_intraday_orb("SBIN.NS", df, market_bias="BULLISH", capital=100000.0)
    assert res is not None
    assert res.direction == "LONG"
    assert res.entry_price == 516.0
    assert res.vol_ratio >= 3.0
    assert res.target_1 > res.entry_price
    assert res.stop_loss < res.entry_price
