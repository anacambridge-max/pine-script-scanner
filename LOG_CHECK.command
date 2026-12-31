#!/bin/bash
# Double-click: worker baar baar reconnect kyun ho raha hai, iski jaanch (30 second). Token log se hata diye jaate hain.
cd "$(dirname "$0")"
APP_LOG="$HOME/Library/Application Support/Prime Scanner/scanner-app.log"
{
  echo "== $(date '+%Y-%m-%d %H:%M:%S')"
  echo "== Upstox / scanner wale programs"
  ps -Ao pid,etime,%cpu,%mem,command | grep -iE "prime scanner|scanner_worker|upstox|uvicorn|python" | grep -v grep | cut -c1-170 | sed "s#$HOME#~#g"
  echo "== Upstox ke khule connections (program, kitne)"
  IPS=$(dscacheutil -q host -a name api.upstox.com | awk '/ip_address/{print $2}' | paste -sd'|' -)
  [ -n "$IPS" ] && lsof -nP -iTCP -sTCP:ESTABLISHED 2>/dev/null | grep -E "$IPS" | awk '{print $1, $2}' | sort | uniq -c
  echo "== Internet (20 ping)"
  ping -c 20 -i 0.5 1.1.1.1 | tail -2
  echo "== Neend"
  pmset -g log 2>/dev/null | grep -E " (Sleep|Wake|DarkWake) " | tail -8 | cut -c1-140
  echo "== App log"
  tail -n 40000 "$APP_LOG" | grep -vE "BAR DROPPED|DAILY ARTICLES|Historical seed" | tail -n 500
} 2>&1 | sed -E 's/eyJ[A-Za-z0-9._-]+/<token>/g; s/(Bearer|apikey|token=|code=)[ =:]*[^ &]+/\1 <hidden>/g' | cut -c1-400 > log_check.txt
echo "HO GAYA. Claude ko bas 'ho gaya' likh do."
read -n 1 -s -r -p "Band karne ke liye koi key dabao..."
