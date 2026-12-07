# AURA-NSE Pro Data Availability & Fallbacks (`DATA_NOTES.md`)

| Data Field | Availability | Source / Fallback Used | Caveats |
| :--- | :--- | :--- | :--- |
| **OHLCV Prices (5y + 15m)** | Available | `yfinance` (`.NS`), cached to `research/cache/*.parquet` | Currently listed NSE EQ symbols only (**survivorship bias**). Split/bonus adjusted; 1-day moves > 40% flagged and excluded if unadjusted. |
| **Volume & Traded Value** | Available | `yfinance` `Close * Volume` | Used for 60-day median traded value liquidity gates (₹10 Cr swing / ₹5 Cr positional). |
| **Delivery %** | Partial / Not Historical | `backend/data/delivery.py` (recent only) | Not available as 5-year daily historical series; omitted from historical backtests. |
| **Point-in-Time Fundamentals** | **Unavailable (5y PIT)** | Fallback: `-lite` price-only variants (`composite_lite`, `S2-lite`) | `Screener.in` & `yfinance` provide current/recent snapshots, not 5-year PIT announcement-dated quarterly financials. Never used for past dates. |
| **Earnings Announcement Dates** | **Unavailable (5y PIT)** | Fallback: `S5-proxy` (gap-up >= 4% with volume >= 3x) | Earnings blackout (`3 sessions`) skipped in historical simulation where dates are unavailable. |
| **Sectors** | Available | `backend/data/universe.py` (`get_sector_for_symbol`) | Static mapping; defaults to `Diversified` for unmapped symbols. |
| **Index Constituents (Nifty 500)** | Static List | `backend/data/universe.py` (`NIFTY_500_SYMBOLS`) | Point-in-time historical constituents unavailable; static cross-check used. |
| **ASM / GSM / T2T Lists** | **Unavailable (5y PIT)** | Not available historically | Documented; liquidity & circuit-lock filters (`open == high == low` with `gap >= 4.5%`) mitigate illiquid/circuit traps. |
| **Benchmarks (Nifty 50 / 500)** | Price Index Only | `^NSEI` (Nifty 50) & `^CRSLDX` (Nifty 500) | Total Return Index (TRI) not available on `yfinance`; price index used and noted. |
