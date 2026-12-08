#!/bin/bash
# Double-click: replays PX / Morning Movers / Brahmos V9 / Rest Then Run over the last 30 sessions and saves an Excel in Downloads.
cd "$(dirname "$0")"
if [ ! -f ".env" ]; then
  echo ".env file nahi mili. Pehle wali jagah (jahan start_scanner.sh hai) se chalao."
  read -n 1 -s -r -p "Band karne ke liye koi key dabao..."
  exit 1
fi
set -a
source .env
set +a
if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
source .venv/bin/activate
python -m pip install -q -r requirements.txt
echo "Backtest shuru... (data download + replay, 10-40 minute lag sakte hain, window band mat karna)"
OUT="$HOME/Downloads/pine-backtest-$(date +%F).xlsx"
python scripts/backtest_pine.py --days 30 --out "$OUT" 2>&1 | tee backtest.log
status=${PIPESTATUS[0]}
echo ""
if [ "$status" -eq 0 ]; then
  echo "BACKTEST OK. Excel: $OUT"
  open -R "$OUT"
else
  echo "BACKTEST FAILED. Is window ka poora text copy karke Claude ko bhejo (log: backtest.log)."
fi
read -n 1 -s -r -p "Band karne ke liye koi key dabao..."
