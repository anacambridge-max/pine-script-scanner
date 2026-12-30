#!/bin/bash
# Double-click: SIS + SWING + HARA ka 1 Dec 2025 se aaj tak ka backtest (F&O stocks) + aaj ke SIS/Swing signals.
# Pehli baar 224 stocks ka 5-min data download hota hai (10-20 min), phir saved rehta hai.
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
python scripts/backtest_sis.py 2>&1 | tee sis_backtest.log
echo; echo "---- Aaj ke SIS / Swing signals ----"
python scripts/backtest_sis.py --date "$(date +%Y-%m-%d)" 2>&1 | tee -a sis_backtest.log
echo "Files: ~/Downloads/sis-backtest-summary.txt  ~/Downloads/sis-backtest-trades.csv  (log: sis_backtest.log)"
read -n 1 -s -r -p "Band karne ke liye koi key dabao..."
