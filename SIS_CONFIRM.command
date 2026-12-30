#!/bin/bash
# Double-click: SIS PEHLI PASAND aur exit ka imtihaan, April 2026 se ab tak. Candles pehle se saved hain, isliye jaldi hoga.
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
echo "Test shuru. Window band mat karna."
set -o pipefail
{
  caffeinate -i python scripts/backtest_sis.py --from 2026-04-01 --out "$HOME/Downloads/sis-confirm-trades.csv" --summary "$HOME/Downloads/sis-confirm-summary.txt" &&
  caffeinate -i python scripts/backtest_exits.py
} 2>&1 | tee sis_confirm.log
if [ $? -eq 0 ]; then
  echo; echo "HO GAYA. Claude ko bas 'ho gaya' likh do."
else
  echo; echo "RUK GAYA. Claude ko batao."
fi
read -n 1 -s -r -p "Band karne ke liye koi key dabao..."
