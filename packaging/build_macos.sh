#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

PYTHON="$ROOT_DIR/.venv/bin/python"
PYINSTALLER="$ROOT_DIR/.venv/bin/pyinstaller"
APP_NAME="Model Feature Inspector"
APP_BUNDLE="$ROOT_DIR/dist/${APP_NAME}.app"
DMG_PATH="$ROOT_DIR/dist/Model-Feature-Inspector-macOS-arm64.dmg"

echo "==> 1. Generating macOS AppIcon.icns ..."
"$PYTHON" packaging/make_icon.py

echo "==> 2. Building standalone macOS .app via PyInstaller ..."
rm -rf build dist
"$PYINSTALLER" --clean --noconfirm packaging/mfi.spec

if [ ! -d "$APP_BUNDLE" ]; then
  echo "ERROR: Expected app bundle not found at $APP_BUNDLE" >&2
  exit 1
fi

echo "==> 3. Running frozen app self-test ..."
"$APP_BUNDLE/Contents/MacOS/ModelFeatureInspector" --self-test

echo "==> 4. Packaging drag-to-Applications DMG ..."
STAGE_DIR="$ROOT_DIR/build/dmg_stage"
rm -rf "$STAGE_DIR" "$DMG_PATH"
mkdir -p "$STAGE_DIR"
cp -R "$APP_BUNDLE" "$STAGE_DIR/"
ln -s /Applications "$STAGE_DIR/Applications"

hdiutil create \
  -volname "$APP_NAME" \
  -srcfolder "$STAGE_DIR" \
  -ov \
  -format UDZO \
  "$DMG_PATH"

echo ""
echo "✅ Build succeeded!"
echo "   App Bundle : $APP_BUNDLE"
echo "   DMG Image  : $DMG_PATH"
ls -lh "$DMG_PATH"
du -sh "$APP_BUNDLE"
