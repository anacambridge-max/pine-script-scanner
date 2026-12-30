#!/bin/bash
# Double-click: 'checklist + sector top-5' rule ka asli imtihaan, April 2026 se ab tak (April-September naya data hai).
# Ruk jaye to dobara double-click karo: jahan ruka tha wahin se aage badhega.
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
echo "Backtest shuru. 30-60 minute lag sakte hain. Window band mat karna, Mac charger par rakho."
caffeinate -i python scripts/backtest_edge.py --from 2026-04-01 --name edge-confirm 2>&1 | tee edge_confirm.log
if [ "${PIPESTATUS[0]}" -eq 0 ]; then
  echo; echo "HO GAYA. Claude ko bas 'ho gaya' likh do."
else
  echo; echo "RUK GAYA. Dobara double-click karo, ya Claude ko batao."
fi
read -n 1 -s -r -p "Band karne ke liye koi key dabao..."
