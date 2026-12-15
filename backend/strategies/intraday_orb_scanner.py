"""Automated Intraday ORB + VWAP + 3x Volume Surge Scanner.

Implements the 3-document intraday blueprint:
1. Macro Bias: NIFTY 50 vs intraday VWAP & 15-min Opening Range (09:15-09:30 IST).
2. Universe: Liquid F&O / Large-Cap NSE stocks (Rs 150 - Rs 3,500).
3. Trigger: 15-min ORB Breakout/Breakdown + VWAP alignment + Volume surge.
4. Risk: 1% capital risk sizing, 1:1.5 (50% book + breakeven) and 1:2 targets.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, asdict
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd
import yfinance as yf

from backend.core.config import settings
from backend.data.holiday_calendar import get_ist_now
from backend.data.universe import get_universe_symbols

logger = logging.getLogger("aura.intraday_orb")


@dataclass
class IntradaySetup:
    symbol: str
    direction: str  # LONG or SHORT
    entry_price: float
    stop_loss: float
    target_1: float
    target_2: float
    qty: int
    vol_ratio: float
    vwap: float
    orb_high: float
    orb_low: float

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def compute_vwap(df: pd.DataFrame) -> pd.Series:
    """Compute intraday VWAP from 5-min OHLCV bars."""
    tp = (df["High"] + df["Low"] + df["Close"]) / 3.0
    vol = df["Volume"].replace(0, np.nan)
    return (tp * vol).cumsum() / vol.cumsum()


def evaluate_intraday_orb(
    symbol: str,
    df_5m: pd.DataFrame,
    market_bias: str,
    capital: float = 100000.0,
    risk_pct: float = 0.01,
    vol_mult: float = 2.0,
) -> Optional[IntradaySetup]:
    """Evaluate a single stock's 5-min intraday bars for ORB + VWAP + Volume surge."""
    if df_5m.empty or len(df_5m) < 6:
        return None

    # First 3 bars (09:15 - 09:30) form the 15-min Opening Range
    orb_bars = df_5m.iloc[:3]
    orb_high = float(orb_bars["High"].max())
    orb_low = float(orb_bars["Low"].min())

    vwap_series = compute_vwap(df_5m)
    last = df_5m.iloc[-1]
    close_p = float(last["Close"])
    vwap_p = float(vwap_series.iloc[-1]) if pd.notna(vwap_series.iloc[-1]) else close_p

    # Price band filter (Rs 150 - Rs 3,500)
    if not (150.0 <= close_p <= 3500.0):
        return None

    # Circuit lock check
    if float(last["Open"]) == float(last["High"]) == float(last["Low"]):
        return None

    avg_vol = float(df_5m["Volume"].iloc[:-1].tail(20).mean())
    vol_ratio = float(last["Volume"]) / avg_vol if avg_vol > 0 else 0.0
    if vol_ratio < vol_mult:
        return None

    if market_bias == "BULLISH" and close_p > orb_high and close_p > vwap_p:
        sl = round(min(vwap_p, float(last["Low"])) * 0.999, 2)
        risk = max(0.5, close_p - sl)
        qty = max(1, int((capital * risk_pct) // risk))
        return IntradaySetup(
            symbol=symbol,
            direction="LONG",
            entry_price=round(close_p, 2),
            stop_loss=sl,
            target_1=round(close_p + 1.5 * risk, 2),
            target_2=round(close_p + 2.0 * risk, 2),
            qty=qty,
            vol_ratio=round(vol_ratio, 2),
            vwap=round(vwap_p, 2),
            orb_high=round(orb_high, 2),
            orb_low=round(orb_low, 2),
        )

    if market_bias == "BEARISH" and close_p < orb_low and close_p < vwap_p:
        sl = round(max(vwap_p, float(last["High"])) * 1.001, 2)
        risk = max(0.5, sl - close_p)
        qty = max(1, int((capital * risk_pct) // risk))
        return IntradaySetup(
            symbol=symbol,
            direction="SHORT",
            entry_price=round(close_p, 2),
            stop_loss=sl,
            target_1=round(close_p - 1.5 * risk, 2),
            target_2=round(close_p - 2.0 * risk, 2),
            qty=qty,
            vol_ratio=round(vol_ratio, 2),
            vwap=round(vwap_p, 2),
            orb_high=round(orb_high, 2),
            orb_low=round(orb_low, 2),
        )

    return None


def run_intraday_orb_scan(limit: int = 750, send_alert: bool = True) -> Dict[str, Any]:
    """Scan top liquid NSE F&O / institutional stocks on 5-min bars and dispatch Telegram alert."""
    now_ist = get_ist_now()
    nifty = yf.download("^NSEI", period="1d", interval="5m", progress=False)
    if isinstance(nifty.columns, pd.MultiIndex):
        nifty.columns = nifty.columns.get_level_values(0)

    market_bias = "BULLISH"
    if not nifty.empty and len(nifty) >= 3:
        n_vwap = compute_vwap(nifty)
        if float(nifty["Close"].iloc[-1]) < float(n_vwap.iloc[-1]):
            market_bias = "BEARISH"

    symbols = get_universe_symbols(limit=limit, mode="all")
    setups: List[IntradaySetup] = []

    batch_size = 150
    for idx in range(0, len(symbols), batch_size):
        batch = symbols[idx : idx + batch_size]
        try:
            raw = yf.download(batch, period="1d", interval="5m", group_by="ticker", progress=False, threads=True)
            for sym in batch:
                try:
                    df_s = raw[sym].dropna(subset=["Close"]) if len(batch) > 1 else raw.dropna(subset=["Close"])
                    res = evaluate_intraday_orb(sym, df_s, market_bias, capital=settings.INITIAL_CAPITAL)
                    if res is not None:
                        setups.append(res)
                except Exception:
                    continue
        except Exception:
            continue

    setups.sort(key=lambda x: x.vol_ratio, reverse=True)
    top_picks = setups[:3]

    if send_alert:
        from backend.core.pipeline import send_telegram_alert

        lines = [
            f"⚡ *AURA Intraday ORB + VWAP Scanner ({now_ist.strftime('%H:%M IST')})*",
            f"📊 *Market Bias:* `{market_bias}` | *Scanned:* {len(symbols)} F&O/Liquid Stocks",
            f"🎯 *Top Picks:* {len(top_picks)}\n",
        ]
        if not top_picks:
            lines.append("🚫 *No 15-min ORB + Volume Surge setups triggered yet.*")
            lines.append("_Capital preservation active. Do not force trades._")
        else:
            for idx, p in enumerate(top_picks, 1):
                lines.append(
                    f"*{idx}. {p.symbol}* — `{p.direction}` (Vol: `{p.vol_ratio}x`)\n"
                    f"   Entry: `₹{p.entry_price}` | SL: `₹{p.stop_loss}` | Qty (1% risk): `{p.qty}`\n"
                    f"   T1 (1:1.5): `₹{p.target_1}` | T2 (1:2): `₹{p.target_2}`\n"
                    f"   VWAP: `₹{p.vwap}` | ORB: `₹{p.orb_low} - ₹{p.orb_high}`\n"
                )
        send_telegram_alert("\n".join(lines))

    return {"bias": market_bias, "scanned": len(symbols), "picks": [p.to_dict() for p in top_picks]}
