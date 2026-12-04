"""Unified PAPER / LIVE Execution Runner & Telegram Control Handler.

Routes every 4-Pillar signal through the exact same risk, sizing, and OMS
pipeline. Supports TRADING_MODE=PAPER (default) or LIVE, plus Telegram
commands (/status, /pause, /resume, /kill).
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List

from backend.core.config import settings
from backend.execution.oms import UpstoxOrderManager, OrderResult
from backend.strategies.institutional_4pillar import FourPillarEngine, FourPillarSignal

logger = logging.getLogger("aura.unified_runner")


class UnifiedTradingRunner:
    """Single execution loop for both PAPER and LIVE modes."""

    def __init__(self, mode: str | None = None):
        self.mode = (mode or settings.TRADING_MODE or "ALERT_ONLY").upper()
        self.oms = UpstoxOrderManager(mode="PAPER" if self.mode == "ALERT_ONLY" else self.mode)
        self.engine = FourPillarEngine(
            daily_max_loss_pct=settings.DAILY_MAX_LOSS_PCT,
            weekly_max_loss_pct=settings.WEEKLY_MAX_LOSS_PCT,
        )

    def handle_telegram_command(self, command: str) -> str:
        """Process /status, /pause, /resume, or /kill from Telegram."""
        cmd = command.strip().lower()
        if cmd == "/pause":
            self.engine.paused = True
            return "⏸️ *AURA Paused*: New trade entries are halted."
        if cmd == "/resume":
            self.engine.paused = False
            return "▶️ *AURA Resumed*: New trade entries are enabled."
        if cmd == "/kill":
            self.engine.paused = True
            return "🛑 *AURA KILL-SWITCH ACTIVATED*: Trading halted. Review open positions immediately."
        if cmd == "/status":
            state = "PAUSED" if self.engine.paused else "ACTIVE"
            return (
                f"📊 *AURA Status*\n"
                f"• Mode: `{self.mode}`\n"
                f"• State: `{state}`\n"
                f"• Daily Loss Lock: `-{self.engine.daily_max_loss_pct}%`\n"
                f"• Weekly Loss Lock: `-{self.engine.weekly_max_loss_pct}%`"
            )
        return "❓ Unknown command. Available: `/status`, `/pause`, `/resume`, `/kill`"

    def execute_signals(
        self,
        signals: List[FourPillarSignal],
        daily_pnl_pct: float = 0.0,
        weekly_pnl_pct: float = 0.0,
        capital: float | None = None,
        backtest_summary: str | None = None,
    ) -> Dict[str, Any]:
        """Execute approved 4-Pillar signals through PAPER or LIVE OMS."""
        locked, lock_reason = self.engine.check_drawdown_lock(daily_pnl_pct, weekly_pnl_pct)
        if locked:
            logger.warning(f"Execution blocked by drawdown lock: {lock_reason}")
            return {"status": "LOCKED", "reason": lock_reason, "orders": []}

        avail_capital = capital or settings.INITIAL_CAPITAL
        risk_budget = avail_capital * (settings.MAX_RISK_PER_TRADE_PCT / 100.0)
        orders: List[Dict[str, Any]] = []

        for sig in signals:
            if not sig.passed:
                continue
            risk_per_share = max(0.05, sig.entry_price - sig.stop_loss)
            qty = max(1, int(risk_budget // risk_per_share))

            if self.mode == "ALERT_ONLY":
                from backend.core.pipeline import send_telegram_alert

                bt_line = f"• *Backtest (45D/60D):* {backtest_summary}\n" if backtest_summary else ""
                msg = (
                    f"📢 *AURA 4-Pillar Signal Alert*\n\n"
                    f"🎯 *{sig.symbol}* ({sig.sector})\n"
                    f"• *Entry:* ₹{sig.entry_price:,.2f}\n"
                    f"• *Stop Loss:* ₹{sig.stop_loss:,.2f}\n"
                    f"• *Target:* ₹{sig.target_price:,.2f}\n"
                    f"• *Suggested Qty:* {qty}\n"
                    f"• *Fundamentals:* {sig.fundamental_score}/100 | *Sentiment:* {sig.sentiment_score:+.2f} | *EV:* +{sig.backtest_ev_r}R\n"
                    f"{bt_line}"
                    f"• *Trailing Rule:* {sig.trailing_stop_rule}\n\n"
                    f"_Alert-only mode active. No order placed automatically._"
                )
                sent = send_telegram_alert(msg)
                orders.append({
                    "symbol": sig.symbol,
                    "status": "ALERT_SENT" if sent else "ALERT_LOGGED",
                    "quantity": qty,
                    "entry_price": sig.entry_price,
                    "stop_loss": sig.stop_loss,
                    "target_price": sig.target_price,
                })
            else:
                res: OrderResult = self.oms.place_gtt_oco_order(
                    symbol=sig.symbol,
                    quantity=qty,
                    entry_price=sig.entry_price,
                    target_price=sig.target_price,
                    stop_loss_price=sig.stop_loss,
                )
                orders.append(res.to_dict())

        return {
            "status": "ALERTED" if self.mode == "ALERT_ONLY" else "EXECUTED",
            "mode": self.mode,
            "orders_count": len(orders),
            "orders": orders,
        }
