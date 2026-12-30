#!/bin/bash
# Double-click: T1 par aadha + cost SL + 15:15 exit ka 9 mahine ka test. Saved data, 1-2 minute.
cd "$(dirname "$0")"
[ -d ".venv" ] || python3 -m venv .venv
source .venv/bin/activate
python -m pip install -q -r requirements.txt
echo "Test shuru, 1-2 minute lagenge..."
caffeinate -i python scripts/backtest_exits.py 2>&1 | tee exit_test.log
if [ "${PIPESTATUS[0]}" -eq 0 ]; then echo; echo "HO GAYA. Claude ko bas 'ho gaya' likh do."; else echo; echo "RUK GAYA. Claude ko batao."; fi
read -n 1 -s -r -p "Band karne ke liye koi key dabao..."
