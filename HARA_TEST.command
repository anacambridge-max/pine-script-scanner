#!/bin/bash
# Double-click: kya top gainers/losers me HARA hota hi hai, aur HARA par trade lene se kya mila (April 2026 se). Saved candles, download nahi.
cd "$(dirname "$0")"
[ -d ".venv" ] || python3 -m venv .venv
source .venv/bin/activate
python -m pip install -q -r requirements.txt
echo "Test shuru, kuch minute lagenge..."
caffeinate -i python scripts/backtest_hara.py 2>&1 | tee hara_test.log
if [ "${PIPESTATUS[0]}" -eq 0 ]; then echo; echo "HO GAYA. Claude ko bas 'ho gaya' likh do."; else echo; echo "RUK GAYA. Claude ko batao."; fi
read -n 1 -s -r -p "Band karne ke liye koi key dabao..."
