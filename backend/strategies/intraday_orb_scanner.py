"""Automated Intraday ORB + VWAP + 3x Volume Surge Scanner.

Implements the 3-document intraday blueprint:
1. Macro Bias: NIFTY 50 vs intraday VWAP & 15-min Opening Range (09:15-09:30 IST).
2. Universe: Liquid F&O / Large-Cap NSE stocks (Rs 150 - Rs 3,500).
3. Trigger: 15-min ORB Breakout/Breakdown + VWAP alignment + Volume surge.
4. Risk: 1% capital risk sizing, 1:1.5 (50% book + breakeven) and 1:2 targets.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd
import yfinance as yf

from backend.core.config import PROJECT_ROOT, settings
from backend.data.holiday_calendar import get_ist_now
from backend.data.universe import get_universe_symbols

logger = logging.getLogger("aura.intraday_orb")
LEDGER_FILE = PROJECT_ROOT / "data" / "snapshots" / "intraday_paper_ledger.json"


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
    log_intraday_picks(top_picks)

    if send_alert:
        from backend.core.pipeline import send_telegram_alert

        lines = [
            f"📌 *AURA Active Calls — Intraday ({now_ist.strftime('%d %b, %H:%M IST')})*",
            f"📈 *Market Bias:* `{market_bias}` | *Active Setups:* {len(top_picks)}\n",
        ]
        if not top_picks:
            lines.append("⚪ *No high-conviction calls triggered right now.*")
            lines.append("_Waiting for clean ORB + Volume confirmation._")
        else:
            for idx, p in enumerate(top_picks, 1):
                badge = "🟢 BUY" if p.direction == "LONG" else "🔴 SELL"
                exp_ret_pct = abs(p.target_2 - p.entry_price) / p.entry_price * 100.0
                lines.append(
                    f"*{idx}. {p.symbol.replace('.NS', '')}* — {badge} (`OPEN`)\n"
                    f"   • *Entry:* `₹{p.entry_price}` | *Stop Loss:* `₹{p.stop_loss}`\n"
                    f"   • *Targets:* `₹{p.target_1}` / `₹{p.target_2}` (*+{exp_ret_pct:.1f}%*)\n"
                    f"   • *Timeframe:* `Intraday` | *Qty (1% Risk):* `{p.qty}`\n"
                )
        send_telegram_alert("\n".join(lines))

    return {"bias": market_bias, "scanned": len(symbols), "picks": [p.to_dict() for p in top_picks]}


def _load_ledger() -> List[Dict[str, Any]]:
    if LEDGER_FILE.exists():
        try:
            with open(LEDGER_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return data
        except Exception:
            pass
    return []


def _save_ledger(rows: List[Dict[str, Any]]) -> None:
    LEDGER_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(LEDGER_FILE, "w", encoding="utf-8") as f:
        json.dump(rows, f, indent=2)


def log_intraday_picks(picks: List[IntradaySetup]) -> None:
    """Log today's suggested picks into the intraday paper-trading ledger."""
    if not picks:
        return
    today_str = get_ist_now().date().isoformat()
    ledger = _load_ledger()
    existing = {(r["date"], r["symbol"]) for r in ledger}
    for p in picks:
        if (today_str, p.symbol) not in existing:
            ledger.append({
                "date": today_str,
                "status": "OPEN",
                "pnl_rs": 0.0,
                "exit_price": None,
                "exit_reason": None,
                **p.to_dict(),
            })
    _save_ledger(ledger)


def grade_intraday_paper_trades(send_alert: bool = True) -> Dict[str, Any]:
    """Grade all OPEN intraday paper trades against today's High/Low/Close and report P&L."""
    ledger = _load_ledger()
    open_trades = [r for r in ledger if r.get("status") == "OPEN"]
    graded_today: List[Dict[str, Any]] = []

    for r in open_trades:
        sym = r["symbol"]
        try:
            df = yf.download(sym, period="1d", interval="1d", progress=False)
            if df.empty:
                continue
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            hi = float(df["High"].iloc[-1])
            lo = float(df["Low"].iloc[-1])
            cl = float(df["Close"].iloc[-1])

            direction = r["direction"]
            entry = float(r["entry_price"])
            sl = float(r["stop_loss"])
            t1 = float(r["target_1"])
            t2 = float(r["target_2"])
            qty = int(r["qty"])

            if direction == "LONG":
                if lo <= sl:
                    exit_p, reason = sl, "STOP_LOSS"
                elif hi >= t2:
                    exit_p, reason = t2, "TARGET_2 (1:2)"
                elif hi >= t1:
                    exit_p, reason = t1, "TARGET_1 (1:1.5)"
                else:
                    exit_p, reason = cl, "EOD_CLOSE"
                pnl = (exit_p - entry) * qty
            else:
                if hi >= sl:
                    exit_p, reason = sl, "STOP_LOSS"
                elif lo <= t2:
                    exit_p, reason = t2, "TARGET_2 (1:2)"
                elif lo <= t1:
                    exit_p, reason = t1, "TARGET_1 (1:1.5)"
                else:
                    exit_p, reason = cl, "EOD_CLOSE"
                pnl = (entry - exit_p) * qty

            r["status"] = "CLOSED"
            r["exit_price"] = round(exit_p, 2)
            r["exit_reason"] = reason
            r["pnl_rs"] = round(pnl, 2)
            graded_today.append(r)
        except Exception:
            continue

    _save_ledger(ledger)
    closed = [r for r in ledger if r.get("status") == "CLOSED"]
    cum_pnl = sum(float(r.get("pnl_rs", 0.0)) for r in closed)
    wins = sum(1 for r in closed if float(r.get("pnl_rs", 0.0)) > 0)
    wr = (wins / len(closed) * 100.0) if closed else 0.0

    if send_alert:
        from backend.core.pipeline import send_telegram_alert

        today_pnl = sum(float(r.get("pnl_rs", 0.0)) for r in graded_today)
        lines = [
            f"🏆 *AURA Closed Calls Track Record ({get_ist_now().strftime('%d %b %Y')})*",
            f"• *Accuracy:* `{wr:.1f}%` ({wins}/{len(closed)} Wins)",
            f"• *Today's P&L:* `₹{today_pnl:+,.2f}` | *Cumulative P&L:* `₹{cum_pnl:+,.2f}`\n",
        ]
        if not graded_today:
            lines.append("_No open calls to close today._")
        else:
            for r in graded_today:
                icon = "✅" if float(r.get("pnl_rs", 0.0)) > 0 else ("❌" if "STOP" in str(r.get("exit_reason")) else "⚪")
                ret_pct = ((float(r["exit_price"]) - float(r["entry_price"])) / float(r["entry_price"]) * 100.0)
                if r["direction"] == "SHORT":
                    ret_pct = -ret_pct
                lines.append(
                    f"{icon} *{r['symbol'].replace('.NS', '')}* (`{r['direction']}`): "
                    f"`₹{r['entry_price']}` → `₹{r['exit_price']}` (*{ret_pct:+.1f}%*) | `{r['exit_reason']}`"
                )
        send_telegram_alert("\n".join(lines))

    return {"graded_today": len(graded_today), "cumulative_pnl_rs": round(cum_pnl, 2), "win_rate_pct": round(wr, 1)}
