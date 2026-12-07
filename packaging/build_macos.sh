#!/usr/bin/env bash
# Build portable macOS .app bundle zip for QuickAsk (PyQt6, Apple Silicon / Intel)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

PYTHON="${PYTHON:-python3}"
ARCH="$(uname -m)"
if [ "$ARCH" = "arm64" ]; then
  ZIP_NAME="QuickAsk-macOS-arm64.zip"
else
  ZIP_NAME="QuickAsk-macOS-x64.zip"
fi

if [ ! -f "assets/quickask.png" ]; then
  echo "Generating QuickAsk PNG icon..."
  QT_QPA_PLATFORM=offscreen "$PYTHON" packaging/generate_icon.py
fi

if [ ! -f "assets/quickask.icns" ] && command -v sips >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1; then
  echo "Building macOS .icns icon..."
  ICONSET="$(mktemp -d)/quickask.iconset"
  mkdir -p "$ICONSET"
  for sz in 16 32 128 256 512; do
    sips -z "$sz" "$sz" assets/quickask.png --out "$ICONSET/icon_${sz}x${sz}.png" >/dev/null
    sz2=$((sz * 2))
    sips -z "$sz2" "$sz2" assets/quickask.png --out "$ICONSET/icon_${sz}x${sz}@2x.png" >/dev/null
  done
  iconutil -c icns "$ICONSET" -o assets/quickask.icns
  rm -rf "$(dirname "$ICONSET")"
fi

"$PYTHON" -m PyInstaller --noconfirm --clean packaging/quickask.spec

OUT_ZIP="$ROOT/dist/$ZIP_NAME"
rm -f "$OUT_ZIP"
# 使用 ditto 保留 .app 内部符号链接与可执行权限
ditto -c -k --keepParent "$ROOT/dist/QuickAsk.app" "$OUT_ZIP"
echo "Build succeeded: $OUT_ZIP"
