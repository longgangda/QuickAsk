#!/usr/bin/env bash
# Build portable Linux x64 archive for QuickAsk (PyQt6)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

PYTHON="${PYTHON:-python3}"

if [ ! -f "assets/quickask.png" ]; then
  echo "Generating QuickAsk PNG icon..."
  QT_QPA_PLATFORM=offscreen "$PYTHON" packaging/generate_icon.py
fi

"$PYTHON" -m PyInstaller --noconfirm --clean packaging/quickask.spec

DIST_DIR="$ROOT/dist/QuickAsk"
cat > "$DIST_DIR/install-desktop-entry.sh" << 'EOF'
#!/usr/bin/env bash
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$HOME/.local/share/applications"
cat > "$HOME/.local/share/applications/quickask.desktop" << DESKTOP
[Desktop Entry]
Type=Application
Name=QuickAsk
Comment=Lightweight floating desktop AI assistant
Exec="$APP_DIR/QuickAsk"
Icon=$APP_DIR/_internal/assets/quickask.png
Terminal=false
Categories=Utility;Development;
DESKTOP
echo "Installed desktop launcher: $HOME/.local/share/applications/quickask.desktop"
EOF
chmod +x "$DIST_DIR/install-desktop-entry.sh"

OUT_TAR="$ROOT/dist/QuickAsk-Linux-x64.tar.gz"
rm -f "$OUT_TAR"
tar -czf "$OUT_TAR" -C "$ROOT/dist" QuickAsk
echo "Build succeeded: $OUT_TAR"
