#!/bin/sh
# Build the Paiste menu-bar app. It is not installed and it is not started.
set -eu
HERE=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
ROOT=$(CDPATH= cd -- "$HERE/../.." && pwd)
APP="$HERE/paisty.app"
PY="${PAISTY_PYTHON_PREFIX:-}"
if [ -z "$PY" ]; then
  PY=$(ls -d "$HOME/.local/share/uv/python"/cpython-3.12*-macos-aarch64-none 2>/dev/null | tail -1)
fi
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/py/hailports/clip" "$APP/Contents/Resources/py/contrib/clip" "$APP/Contents/Resources/python"
cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>__VERSION__</string>
  <key>CFBundleVersion</key><string>__BUILD__</string>
  <key>PaistyFeedURL</key><string>__FEED__</string>
  <key>PaistyEdPublicKey</key><string>__PUBKEY__</string>
  <key>PaistyFeedToken</key><string>__FEEDTOKEN__</string>
  <key>CFBundleExecutable</key><string>paisty</string>
  <key>CFBundleIdentifier</key><string>com.hailports.paiste</string>
  <key>CFBundleName</key><string>paisty</string>
  <key>CFBundleDisplayName</key><string>paisty</string>
  <key>CFBundleIconFile</key><string>paisty</string>
  <key>LSUIElement</key><true/>
  <key>CFBundleURLTypes</key><array><dict><key>CFBundleURLName</key><string>com.hailports.paiste.activate</string><key>CFBundleURLSchemes</key><array><string>paisty</string></array></dict></array>
  <key>NSScreenCaptureUsageDescription</key><string>paisty reads the front window when the app does not expose its text.</string>
</dict>
</plist>
PLIST
VERSION="${PAISTY_VERSION:-1.1.$(git -C "$HERE" rev-list --count HEAD 2>/dev/null || echo 0)}"
BUILD="${PAISTY_BUILD:-$(git -C "$HERE" rev-list --count HEAD 2>/dev/null || echo 1)}"
FEED="${PAISTY_FEED:-https://www.paisty.com/api/update/paisty-update.json}"
FEEDTOKEN="${PAISTY_FEED_TOKEN:-}"
PUBKEY="${PAISTY_ED_PUBLIC_KEY:-$(cat "$HERE/update-public-key.txt" 2>/dev/null || true)}"
PLIST_PATH="$APP/Contents/Info.plist"
sed -e "s|__VERSION__|$VERSION|" -e "s|__BUILD__|$BUILD|" -e "s|__FEED__|$FEED|" -e "s|__PUBKEY__|$PUBKEY|" -e "s|__FEEDTOKEN__|$FEEDTOKEN|" "$PLIST_PATH" > "$PLIST_PATH.tmp" && mv "$PLIST_PATH.tmp" "$PLIST_PATH"
swiftc -O -framework Cocoa -framework ApplicationServices -framework ScreenCaptureKit -framework Vision -framework CryptoKit -framework IOKit -o "$APP/Contents/MacOS/paisty" "$HERE/PaisteMenu.swift" "$HERE/PastePath.swift" "$HERE/ReplyHint.swift" "$HERE/Onboard.swift" "$HERE/Updater.swift" "$HERE/Pulse.swift" "$HERE/License.swift" "$HERE/SetupGate.swift" "$HERE/VoiceCompare.swift"
sh "$HERE/icon.sh" "$APP"
cp "$ROOT/hailports/__init__.py" "$ROOT/hailports/llm.py" "$ROOT/hailports/chat_badge.py" "$ROOT/hailports/config.py" "$ROOT/hailports/promptui.py" "$APP/Contents/Resources/py/hailports/"
cp "$ROOT/hailports/clip/"*.py "$APP/Contents/Resources/py/hailports/clip/"
cp "$HERE/run" "$APP/Contents/Resources/py/contrib/clip/run"
chmod 755 "$APP/Contents/Resources/py/contrib/clip/run"
cp "$HERE/chrome_bridge.py" "$APP/Contents/Resources/py/contrib/clip/chrome_bridge.py"
if [ -n "${PY:-}" ] && [ -x "$PY/bin/python3" ]; then
  cp -R "$PY/bin" "$PY/lib" "$APP/Contents/Resources/python/"
fi
cat > "$APP/Contents/MacOS/paiste-run" <<'SH'
#!/bin/sh
HERE=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
RES="$HERE/../Resources"
export PYTHONPATH="$RES/py${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONNOUSERSITE=1
exec "$RES/python/bin/python3" "$RES/py/contrib/clip/run" "$@"
SH
chmod 755 "$APP/Contents/MacOS/paiste-run"
cat > "$APP/Contents/MacOS/paisty-bridge" <<'SH'
#!/bin/sh
HERE=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
RES="$HERE/../Resources"
export PYTHONPATH="$RES/py${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONNOUSERSITE=1
export PYTHONSAFEPATH=1
cd "$RES" || exit 1
mkdir -p "$HOME/.config/paiste"
exec "$RES/python/bin/python3" "$RES/py/contrib/clip/chrome_bridge.py" >>"$HOME/.config/paiste/bridge.log" 2>&1
SH
chmod 755 "$APP/Contents/MacOS/paisty-bridge"
echo "built $APP"
