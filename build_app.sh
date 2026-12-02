#!/bin/bash
# Builds Transcriber.app, a small launcher for dictate.py in this folder.
# Usage: ./build_app.sh [where]   (default: /Applications/Transcriber.app)
#
# The app runs the code in this folder, so edits to dictate.py or words.txt
# need no rebuild. Rebuilding makes macOS forget its permissions, so only do it
# when this script or launcher.c changes.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
APP="${1:-/Applications/Transcriber.app}"
UV="$(command -v uv)"

"$UV" sync --quiet --project "$HERE"
PYHOME="$("$HERE/.venv/bin/python" -c 'import sys; print(sys.base_prefix)')"
PYVER="$("$HERE/.venv/bin/python" -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')"

# The system audio helper for meeting notes lives in this folder, not in the
# app, so changing it needs no app rebuild (macOS credits its recording to the app).
mkdir -p "$HERE/build"
swiftc -O -o "$HERE/build/system-audio-tap" "$HERE/SystemAudioTap.swift"

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

cat > "$APP/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>Transcriber</string>
  <key>CFBundleDisplayName</key><string>Transcriber</string>
  <key>CFBundleIdentifier</key><string>local.transcriber</string>
  <key>CFBundleExecutable</key><string>Transcriber</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>NSMicrophoneUsageDescription</key>
  <string>Transcriber listens while you hold fn and turns your speech into text on this Mac.</string>
  <key>NSAudioCaptureUsageDescription</key>
  <string>Transcriber writes down the other side of your calls for meeting notes, on this Mac.</string>
</dict>
</plist>
EOF

clang -O2 -o "$APP/Contents/MacOS/Transcriber" "$HERE/launcher.c" \
  -DPROJECT="\"$HERE\"" \
  -I"$PYHOME/include/python$PYVER" -L"$PYHOME/lib" -lpython"$PYVER"

"$UV" run --quiet --project "$HERE" "$HERE/make_icon.py" "$APP/Contents/Resources/AppIcon.icns"
codesign --force --sign - "$APP"
echo "Built $APP"
