#!/bin/bash
# Double-click: app late khula ho to aaj ke Top BUY / Top SELL / SIS / PT ke results candles se nikalo (3-5 minute).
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
caffeinate -i python scripts/today_result.py --check 2026-12-30 2>&1 | tee today_result.log
if [ "${PIPESTATUS[0]}" -eq 0 ]; then echo; echo "HO GAYA. Claude ko bas 'ho gaya' likh do."; else echo; echo "RUK GAYA. Claude ko batao."; fi
read -n 1 -s -r -p "Band karne ke liye koi key dabao..."
