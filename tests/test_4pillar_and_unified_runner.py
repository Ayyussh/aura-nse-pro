"""Tests for the 4-Pillar Institutional Engine, Safeguards & Unified PAPER/LIVE Runner."""

from backend.strategies.institutional_4pillar import FourPillarEngine
from backend.execution.unified_runner import UnifiedTradingRunner


def test_four_pillar_approval_and_vetoes():
    engine = FourPillarEngine()

    # Valid candidate
    ok_sig = engine.evaluate_candidate(
        symbol="TCS.NS",
        sector="IT",
        price=3500.0,
        atr_14=50.0,
        fundamental_score=82.0,
        sentiment_score=0.45,
        backtest_ev_r=0.35,
        regime_ok=True,
        event_veto=False,
        days_to_earnings=15,
        open_positions=[{"symbol": "INFY.NS", "sector": "IT"}],
        hold_winners=False,
    )
    assert ok_sig.passed is True
    assert ok_sig.stop_loss == 3400.0
    assert ok_sig.target_price == 3675.0

    # Earnings blackout veto
    blackout_sig = engine.evaluate_candidate(
        symbol="WIPRO.NS",
        sector="IT",
        price=500.0,
        atr_14=10.0,
        fundamental_score=75.0,
        sentiment_score=0.2,
        backtest_ev_r=0.3,
        regime_ok=True,
        days_to_earnings=2,
    )
    assert blackout_sig.passed is False
    assert any("Earnings blackout" in r for r in blackout_sig.rejection_reasons)

    # Sector cap veto (already 2 IT positions)
    cap_sig = engine.evaluate_candidate(
        symbol="HCLTECH.NS",
        sector="IT",
        price=1500.0,
        atr_14=25.0,
        fundamental_score=80.0,
        sentiment_score=0.3,
        backtest_ev_r=0.4,
        regime_ok=True,
        open_positions=[
            {"symbol": "TCS.NS", "sector": "IT"},
            {"symbol": "INFY.NS", "sector": "IT"},
        ],
    )
    assert cap_sig.passed is False
    assert any("Sector cap reached" in r for r in cap_sig.rejection_reasons)


def test_trailing_stop_and_drawdown_lock():
    engine = FourPillarEngine(daily_max_loss_pct=2.0, weekly_max_loss_pct=5.0)

    # Trailing stop moves to breakeven at +1R
    sl = engine.compute_trailing_stop(
        entry_price=100.0, initial_stop=95.0, current_price=105.0, ema_20=102.0
    )
    assert sl >= 100.0

    # Drawdown lock triggers on -2.5% daily loss
    locked, reason = engine.check_drawdown_lock(daily_pnl_pct=-2.5, weekly_pnl_pct=-2.5)
    assert locked is True
    assert "Daily drawdown lock" in reason


def test_unified_runner_paper_execution_and_telegram_commands():
    runner = UnifiedTradingRunner(mode="PAPER")
    assert "ACTIVE" in runner.handle_telegram_command("/status")
    assert "Paused" in runner.handle_telegram_command("/pause")

    sig = runner.engine.evaluate_candidate(
        symbol="RELIANCE.NS",
        sector="Energy",
        price=2500.0,
        atr_14=40.0,
        fundamental_score=78.0,
        sentiment_score=0.3,
        backtest_ev_r=0.4,
        regime_ok=True,
    )
    # Blocked while paused
    res_paused = runner.execute_signals([sig])
    assert res_paused["status"] == "LOCKED"

    # Resume and execute in PAPER mode
    runner.handle_telegram_command("/resume")
    res_exec = runner.execute_signals([sig])
    assert res_exec["status"] == "EXECUTED"
    assert res_exec["mode"] == "PAPER"
    assert res_exec["orders_count"] == 1
    assert res_exec["orders"][0]["is_paper"] is True


def test_unified_runner_alert_only_mode(monkeypatch):
    sent_messages = []
    monkeypatch.setattr(
        "backend.core.pipeline.send_telegram_alert",
        lambda msg: sent_messages.append(msg) or True,
    )

    runner = UnifiedTradingRunner(mode="ALERT_ONLY")
    sig = runner.engine.evaluate_candidate(
        symbol="INFY.NS",
        sector="IT",
        price=1800.0,
        atr_14=30.0,
        fundamental_score=85.0,
        sentiment_score=0.4,
        backtest_ev_r=0.35,
        regime_ok=True,
    )
    res = runner.execute_signals([sig])
    assert res["status"] == "ALERTED"
    assert res["mode"] == "ALERT_ONLY"
    assert res["orders_count"] == 1
    assert res["orders"][0]["status"] == "ALERT_SENT"
    assert len(sent_messages) == 1
    assert "INFY.NS" in sent_messages[0]


def test_two_step_funnel_triggers():
    from backend.strategies.institutional_4pillar import FourPillarEngine

    ok_bounce, tag1 = FourPillarEngine.check_two_step_funnel(
        price=105.0, low=99.8, ema_20=100.0, sma_50=95.0, sma_200=85.0,
        high_20=108.0, high_52w=115.0, volume=160000, vol_avg_20=100000,
    )
    assert ok_bounce is True
    assert "20-EMA Bounce" in tag1

    ok_bo, tag2 = FourPillarEngine.check_two_step_funnel(
        price=112.0, low=108.0, ema_20=105.0, sma_50=100.0, sma_200=90.0,
        high_20=110.0, high_52w=114.0, volume=220000, vol_avg_20=100000,
    )
    assert ok_bo is True
    assert "52W-High Breakout" in tag2
