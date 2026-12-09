#!/bin/bash
# Double-click: AK PULLBACK + ORDER FLOW script ka pichle ~25 din ka backtest (F&O stocks) + aaj ke Eternal/Swiggy signals.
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
python scripts/backtest_ak.py --days 25 2>&1 | tee ak_backtest.log
echo; echo "---- Aaj (9 Dec) Eternal / Swiggy ----"
python scripts/backtest_ak.py --date 2026-12-09 --symbols ETERNAL,SWIGGY --out ~/Downloads/ak-today.csv 2>&1 | tee -a ak_backtest.log
echo "Files: ~/Downloads/ak-backtest.csv  (log: ak_backtest.log)"
read -n 1 -s -r -p "Band karne ke liye koi key dabao..."
