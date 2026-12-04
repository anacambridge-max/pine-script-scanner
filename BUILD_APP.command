#!/bin/bash
cd "$(dirname "$0")"
chmod +x build_app.sh
echo "Prime Scanner app build shuru... (5-10 minute lag sakte hain)"
echo ""
bash ./build_app.sh 2>&1 | tee build_app.log
status=${PIPESTATUS[0]}
echo ""
if [ "$status" -eq 0 ]; then
  echo "BUILD OK. Ab Applications se 'Prime Scanner' kholo."
else
  echo "BUILD FAILED. Is window ka poora text copy karke Claude ko bhejo (log: build_app.log)."
fi
echo ""
read -n 1 -s -r -p "Band karne ke liye koi key dabao..."
