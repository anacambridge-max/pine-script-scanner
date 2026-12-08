#!/bin/bash
# Double-click: 30 Nov ke Bosch / Godfry / Ather pe Python ports ka candle-by-candle hisaab (TradingView se milane ke liye).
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
python scripts/parity_check.py --date 2026-11-30 --symbols BOSCHLTD,GODFRYPHLP,ATHERENERG 2>&1 | tee parity_check.log
status=${PIPESTATUS[0]}
if [ "$status" -eq 0 ]; then
  echo "OK. File: ~/Downloads/parity-2026-11-30.txt"
else
  echo "FAILED. Window ka poora text Claude ko bhejo (log: parity_check.log)."
fi
read -n 1 -s -r -p "Band karne ke liye koi key dabao..."
