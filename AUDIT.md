# AURA-NSE Pro Research Audit (`AUDIT.md`)

## 1. Existing Data Sources in Use
- **Prices & Volume:** `yfinance` (`*.NS` tickers, split/dividend adjusted) and `Upstox API v2/v3` (`backend/data/upstox.py`) for live quotes.
- **Universe:** `backend/data/symbol_master.py` + `backend/data/universe.py` providing **2,764 NSE EQ-series symbols** (currently listed only; no delisted symbols).
- **Fundamentals:** `Screener.in` web scraper (`backend/fundamental/screener_client.py`) + `yfinance` `.info`. Current-snapshot only (not point-in-time historical quarterly series over 5 years).
- **Corporate Events & Sentiment:** `backend/data/corporate_events.py` (keyword scan) and Gemini LLM (`backend/llm/analyst.py`).
- **Benchmarks:** `^NSEI` (Nifty 50 price index) and `^CRSLDX` (Nifty 500 price index) via `yfinance`.

## 2. What `institutional_4pillar.py` Computes
`FourPillarEngine.evaluate_candidate()` evaluates a stock across sequential hard gates:
1. **Macro Regime Gate:** `regime_ok == True` (Nifty > 200-SMA & calm VIX).
2. **Corporate Event Shield:** `event_veto == False`.
3. **Fundamental Quality:** `fundamental_score >= 65.0` and `roe_pct >= 20.0`.
4. **Public Sentiment:** `sentiment_score >= 0.0`.
5. **Backtested EV:** `backtest_ev_r >= 0.20`.
6. **Earnings Blackout:** `days_to_earnings > 4`.
7. **Sector Cap:** `open_positions` in sector `< 2`.
8. **Two-Step Funnel (`check_two_step_funnel`):** `20-EMA Bounce (Vol > 1.5x)` or `52W-High Breakout (Vol > 2.0x)`.

## 3. Why `institutional_4pillar.py` Likely Returns Zero Signals
- **Conjunctive Gate Multiplication:** Requiring 8+ independent binary gates simultaneously (`regime_ok` AND `fundamental_score >= 65` AND `roe >= 20` AND `sentiment >= 0` AND `ev_r >= 0.20` AND `20-EMA bounce / 52W-high 2x vol`) collapses the joint pass rate to near zero.
- **Strict ROE >= 20% + 2x Volume:** Many cyclical/banking/infra leaders have ROE 14–19% and break out on 1.3–1.8x volume, getting vetoed before scoring.
- **S0 Legacy Baseline:** In `research/strategies.py`, S0 instruments these exact gates with per-gate pass/fail counters (`funnel_counts.csv`) to measure which gate binds.
