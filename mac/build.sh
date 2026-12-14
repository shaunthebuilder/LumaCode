#!/bin/bash
# Build LumaCode.app, zip it at the repo root, install to /Applications.
set -euo pipefail
cd "$(dirname "$0")"
VERSION=0.7
APP=build/LumaCode.app
ROOT=..

swift build -c release
BIN="$(swift build -c release --show-bin-path)/LumaCode"

rm -rf build && mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN" "$APP/Contents/MacOS/LumaCode"
strip -x "$APP/Contents/MacOS/LumaCode"

# Icon
ICONSET=build/AppIcon.iconset
mkdir -p "$ICONSET"
swiftc -O make_icon.swift -o build/make_icon
build/make_icon build/icon1024.png
for s in 16 32 128 256 512; do
  sips -z $s $s build/icon1024.png --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
  d=$((s * 2))
  sips -z $d $d build/icon1024.png --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/AppIcon.icns"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>LumaCode</string>
  <key>CFBundleDisplayName</key><string>LumaCode</string>
  <key>CFBundleExecutable</key><string>LumaCode</string>
  <key>CFBundleIdentifier</key><string>io.github.shaunthebuilder.lumacode.app</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
</dict>
</plist>
PLIST

codesign --force --deep --sign - "$APP"

if strings "$APP/Contents/MacOS/LumaCode" | grep -q "/Users/"; then
  echo "FAIL: binary contains a /Users/ path" >&2
  exit 1
fi
echo "strings check passed"

rm -f "$ROOT"/LumaCode-*.zip
ditto -c -k --keepParent "$APP" "$ROOT/LumaCode-$VERSION.zip"
echo "zip: $(du -h "$ROOT/LumaCode-$VERSION.zip" | cut -f1)"

# One copy on the Mac: /Applications. Updating it in place needs no admin; only the first install does.
DEST="/Applications/LumaCode.app"
if [ -d "$DEST" ]; then
  rsync -a --delete "$APP/" "$DEST/"
else
  cp -R "$APP" "$DEST"
fi
rm -rf build
echo "installed to $DEST"
