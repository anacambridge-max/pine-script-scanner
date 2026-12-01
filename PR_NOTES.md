# PR: Pine Script ports (PxS1 + Morning Movers FIX)

## Added (no existing file changed)
- engine/pine_common.py: indicator helpers (SMA, EMA, RMA, ATR, RSI), daily context from previous session, IST intraday helpers.
- engine/pxs1_confluence.py: Python port of "PRIME x S1 Confluence + W | NSE 5m".
- engine/morning_prime_s1.py: Python port of "NSE Morning Movers | PRIME + S1 (fixed)" (BUY side, PRIME + S1 = BOTH).
- tests/test_pine_ports.py: synthetic-data tests for PRIME, S1, TOP PICK, BOTH and Nifty filter.

## Not in this PR
- Worker (engine/prime_engine.py, worker/scanner_worker.py) is NOT switched to these ports.
- Dashboard API routes still use SUPABASE_SERVICE_ROLE_KEY server-side. Fix before exposing the Vercel deployment publicly.
- Not yet verified against TradingView 5m data.

## Tests
python -m pytest tests/test_pine_ports.py
