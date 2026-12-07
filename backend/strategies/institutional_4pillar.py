"""AURA 4-Pillar Institutional Strategy & Risk Safeguards Engine.

Replaces legacy swing-breakout and discount-hunting logic with a unified,
capital-preserving framework:
1. Fundamentals: Quality compounder metrics (ROE, ROCE, low D/E, positive CFO).
2. Public Sentiment & Event Blackout: Corporate Event Shield + news sentiment +
   3-5 day pre-earnings blackout window.
3. Backtested Analytics & Regime: Macro regime gate (NIFTY > 200-SMA, calm VIX)
   and positive post-cost expectancy.
4. Safeguards & Unified Execution: Sector caps (max 2 per sector), trailing
   stop-loss (breakeven at +1R), daily/weekly drawdown lock, and PAPER/LIVE OMS.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, asdict
from datetime import date, datetime
from typing import Any, Dict, List, Optional

logger = logging.getLogger("aura.4pillar")


@dataclass
class FourPillarSignal:
    symbol: str
    sector: str
    passed: bool
    entry_price: float
    stop_loss: float
    target_price: float
    fundamental_score: float
    sentiment_score: float
    backtest_ev_r: float
    rejection_reasons: List[str]
    trailing_stop_rule: str = "Move SL to breakeven at +1R; trail 20-EMA thereafter"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class FourPillarEngine:
    """Evaluates equities across Fundamentals, Sentiment, Analytics, and Risk."""

    MAX_PER_SECTOR = 2
    EARNINGS_BLACKOUT_DAYS = 4

    def __init__(
        self,
        daily_max_loss_pct: float = 2.0,
        weekly_max_loss_pct: float = 5.0,
    ):
        self.daily_max_loss_pct = daily_max_loss_pct
        self.weekly_max_loss_pct = weekly_max_loss_pct
        self.paused = False

    def check_drawdown_lock(
        self, daily_pnl_pct: float, weekly_pnl_pct: float
    ) -> tuple[bool, str]:
        """Return (is_locked, reason) if daily or weekly loss limit is breached."""
        if self.paused:
            return True, "Trading manually paused via /pause or kill-switch."
        if daily_pnl_pct <= -abs(self.daily_max_loss_pct):
            return True, (
                f"Daily drawdown lock triggered ({daily_pnl_pct:.2f}% <= -{self.daily_max_loss_pct:.2f}%)."
            )
        if weekly_pnl_pct <= -abs(self.weekly_max_loss_pct):
            return True, (
                f"Weekly drawdown lock triggered ({weekly_pnl_pct:.2f}% <= -{self.weekly_max_loss_pct:.2f}%)."
            )
        return False, "OK"

    def check_sector_cap(
        self, sector: str, open_positions: List[Dict[str, Any]]
    ) -> tuple[bool, str]:
        """Ensure at most MAX_PER_SECTOR open positions in the same sector."""
        count = sum(
            1 for p in open_positions if str(p.get("sector", "")).lower() == sector.lower()
        )
        if count >= self.MAX_PER_SECTOR:
            return False, f"Sector cap reached for {sector} ({count}/{self.MAX_PER_SECTOR})."
        return True, "OK"

    def check_earnings_blackout(
        self, days_to_earnings: Optional[int]
    ) -> tuple[bool, str]:
        """Block new entries within EARNINGS_BLACKOUT_DAYS of quarterly results."""
        if days_to_earnings is not None and 0 <= days_to_earnings <= self.EARNINGS_BLACKOUT_DAYS:
            return False, (
                f"Earnings blackout active: results in {days_to_earnings} day(s) "
                f"(min {self.EARNINGS_BLACKOUT_DAYS}d buffer)."
            )
        return True, "OK"

    @staticmethod
    def compute_trailing_stop(
        entry_price: float,
        initial_stop: float,
        current_price: float,
        ema_20: Optional[float] = None,
        sma_50: Optional[float] = None,
        hold_winners: bool = False,
    ) -> float:
        """Compute updated trailing stop-loss: breakeven at +1R, then trail 20-EMA (or 50-SMA for long-term winners)."""
        risk = entry_price - initial_stop
        if risk <= 0:
            return initial_stop

        r_multiple = (current_price - entry_price) / risk
        new_stop = initial_stop

        if r_multiple >= 1.0:
            # Lock in breakeven (+0.05% buffer)
            new_stop = max(new_stop, round(entry_price * 1.0005, 2))
        if hold_winners and r_multiple >= 2.0 and sma_50 is not None and sma_50 > new_stop:
            new_stop = round(sma_50, 2)
        elif not hold_winners and r_multiple >= 1.5 and ema_20 is not None and ema_20 > new_stop:
            new_stop = round(ema_20, 2)

        return min(new_stop, round(current_price * 0.995, 2)) if current_price > new_stop else new_stop

    @staticmethod
    def check_two_step_funnel(
        price: float,
        low: float,
        ema_20: float,
        sma_50: float,
        sma_200: float,
        high_20: float,
        high_52w: float,
        volume: float,
        vol_avg_20: float,
    ) -> tuple[bool, str]:
        """Reddit/YouTube Two-Step Funnel: 20-EMA Bounce (Vol > 1.5x) OR 52W-High Breakout (Vol > 2x)."""
        if price <= sma_200 or vol_avg_20 <= 0:
            return False, "Price <= 200-SMA or invalid volume."

        ema_bounce = (
            price > sma_50
            and low <= ema_20 * 1.005
            and price > ema_20
            and volume > 1.5 * vol_avg_20
        )
        if ema_bounce:
            return True, "20-EMA Bounce (Vol > 1.5x)"

        breakout_52w = (
            price > high_20
            and price >= 0.97 * high_52w
            and volume > 2.0 * vol_avg_20
        )
        if breakout_52w:
            return True, "52W-High Breakout (Vol > 2.0x)"

        return False, "No Two-Step Funnel trigger (20-EMA Bounce or 52W-High 2x Vol Breakout)."

    def evaluate_candidate(
        self,
        symbol: str,
        sector: str,
        price: float,
        atr_14: float,
        fundamental_score: float,
        sentiment_score: float,
        backtest_ev_r: float,
        regime_ok: bool,
        event_veto: bool = False,
        days_to_earnings: Optional[int] = None,
        open_positions: Optional[List[Dict[str, Any]]] = None,
        roe_pct: Optional[float] = None,
        hold_winners: bool = True,
    ) -> FourPillarSignal:
        """Evaluate a stock across all 4 pillars and risk safeguards."""
        reasons: List[str] = []

        if not regime_ok:
            reasons.append("Macro regime unfavorable (NIFTY < 200-SMA or elevated VIX).")
        if event_veto:
            reasons.append("Corporate Event Shield veto (governance/regulatory risk).")
        if fundamental_score < 65.0:
            reasons.append(f"Fundamental score {fundamental_score:.1f} < 65.0 minimum.")
        if roe_pct is not None and roe_pct < 20.0:
            reasons.append(f"ROE {roe_pct:.1f}% < 20.0% high-growth leader minimum.")
        if sentiment_score < 0.0:
            reasons.append(f"Negative public sentiment ({sentiment_score:.2f}).")
        if backtest_ev_r < 0.20:
            reasons.append(f"Backtested post-cost EV {backtest_ev_r:.2f}R < 0.20R.")

        eb_ok, eb_msg = self.check_earnings_blackout(days_to_earnings)
        if not eb_ok:
            reasons.append(eb_msg)

        if open_positions is not None:
            sec_ok, sec_msg = self.check_sector_cap(sector, open_positions)
            if not sec_ok:
                reasons.append(sec_msg)

        stop_loss = round(max(0.05, price - 2.0 * atr_14), 2)
        target_price = round(price * 2.0, 2) if hold_winners else round(price + 3.5 * atr_14, 2)
        trailing_rule = (
            "Move SL to breakeven at +1R; trail 50-SMA for 6-18M winners"
            if hold_winners
            else "Move SL to breakeven at +1R; trail 20-EMA thereafter"
        )

        return FourPillarSignal(
            symbol=symbol,
            sector=sector,
            passed=len(reasons) == 0,
            entry_price=round(price, 2),
            stop_loss=stop_loss,
            target_price=target_price,
            fundamental_score=round(fundamental_score, 2),
            sentiment_score=round(sentiment_score, 2),
            backtest_ev_r=round(backtest_ev_r, 2),
            rejection_reasons=reasons,
            trailing_stop_rule=trailing_rule,
        )
