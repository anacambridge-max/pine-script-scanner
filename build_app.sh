#!/bin/bash
# Builds "Prime Scanner.app" (standalone: Python + all libraries inside) and
# installs it to /Applications. Run through BUILD_APP.command (double-click).
set -e
cd "$(dirname "$0")"
APP_NAME="Prime Scanner"
VENV=".venv-app"

echo "== 1/6 Python =="
PY=""
for c in python3.12 python3.11 python3.13 python3.10 python3.9 python3; do
  p="$(command -v "$c" 2>/dev/null || true)"
  [ -z "$p" ] && continue
  if "$p" -c 'import sys; sys.exit(0 if (3,9) <= sys.version_info[:2] < (3,14) else 1)' 2>/dev/null; then PY="$p"; break; fi
done
if [ -z "$PY" ]; then
  echo "ERROR: Python 3.9-3.13 not found. Install it from https://www.python.org/downloads/macos/ and run this again."
  exit 1
fi
echo "Using $PY ($("$PY" --version))"

echo "== 2/6 Build environment =="
[ -d "$VENV" ] || "$PY" -m venv "$VENV"
# shellcheck disable=SC1091
source "$VENV/bin/activate"
python -m pip install --quiet --upgrade pip
python -m pip install --quiet pandas numpy pytz requests "upstox-python-sdk>=2.23,<3" pywebview pyinstaller pillow

echo "== 3/6 Settings to bundle (seed.env) =="
if [ -f .env ]; then
  cp .env seed.env
  chmod 600 seed.env
  echo "seed.env created from .env (Upstox token + Supabase keys will be inside the app)."
else
  : > seed.env
  echo "WARNING: .env not found, app will ask for settings on first start (menu Scanner > Edit Settings)."
fi

echo "== 4/6 Icon =="
python app-build/make_icon.py app-build/icon

echo "== 5/6 PyInstaller =="
rm -rf build dist
pyinstaller --noconfirm --clean --windowed \
  --name "$APP_NAME" \
  --icon app-build/icon/AppIcon.icns \
  --osx-bundle-identifier com.akash.primescanner \
  --paths . \
  --add-data "worker/stock_aliases.json:worker" \
  --add-data "worker/hot_stock_exclusions.json:worker" \
  --add-data "seed.env:." \
  --collect-submodules worker \
  --collect-submodules engine \
  --collect-all upstox_client \
  --collect-submodules google.protobuf \
  --hidden-import websockets \
  --hidden-import pytz \
  app_main.py

APP="dist/$APP_NAME.app"
[ -d "$APP" ] || { echo "ERROR: $APP was not created"; exit 1; }

echo "== 6/6 Check + install =="
"$APP/Contents/MacOS/$APP_NAME" --selftest | tail -1
codesign --force --deep --sign - "$APP" 2>/dev/null || true
rm -rf "/Applications/$APP_NAME.app"
cp -R "$APP" "/Applications/$APP_NAME.app"
xattr -dr com.apple.quarantine "/Applications/$APP_NAME.app" 2>/dev/null || true

echo ""
echo "DONE. Installed: /Applications/$APP_NAME.app"
echo "Settings + data + log live in: ~/Library/Application Support/$APP_NAME"
open -R "/Applications/$APP_NAME.app"
