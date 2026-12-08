#!/bin/bash
# Double-click: kitne top gainers/losers hamara scanner pakadta hai (latest pine-filter-backtest-*-pt.csv se).
cd "$(dirname "$0")"
if [ ! -f ".env" ]; then
  echo ".env file nahi mili."
  read -n 1 -s -r -p "Band karne ke liye koi key dabao..."
  exit 1
fi
set -a
source .env
set +a
[ -d ".venv" ] || python3 -m venv .venv
source .venv/bin/activate
python -m pip install -q -r requirements.txt
PT=$(ls -t "$HOME"/Downloads/pine-filter-backtest-*-pt.csv 2>/dev/null | head -1)
OT=$(ls -t "$HOME"/Downloads/pine-filter-backtest-*-others.csv 2>/dev/null | head -1)
if [ -z "$PT" ]; then
  echo "Downloads mein pine-filter-backtest-...-pt.csv nahi mili. Pehle BACKTEST_FILTERS.command chalao."
  read -n 1 -s -r -p "Band karne ke liye koi key dabao..."
  exit 1
fi
OUT="$HOME/Downloads/pine-catch-rate-$(date +%F).xlsx"
python scripts/backtest_catch.py --pt "$PT" --others "$OT" --out "$OUT" 2>&1 | tee backtest_catch.log
status=${PIPESTATUS[0]}
if [ "$status" -eq 0 ]; then
  echo "OK. Excel: $OUT"
  open -R "$OUT"
else
  echo "FAILED. Window ka poora text Claude ko bhejo (log: backtest_catch.log)."
fi
read -n 1 -s -r -p "Band karne ke liye koi key dabao..."
