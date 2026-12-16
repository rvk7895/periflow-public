#!/bin/sh
# Install periflowd as a macOS LaunchAgent: it starts at login, restarts if
# it exits, and reconnects to its peers by itself.
#
#   packaging/macos/install-launchagent.sh            # build, install, start
#   packaging/macos/install-launchagent.sh uninstall  # stop and remove
#
# launchd runs ~/Applications/periflow.app, a small signed launcher
# (launcher.c) that spawns the periflow python as its child. macOS then shows
# and grants Accessibility to "periflow" (bundle id dev.periflow.periflowd)
# instead of to the shared python3.x binary.
#
# The app is signed ad hoc (no Apple developer certificate needed). macOS
# ties the Accessibility grant to that exact signature, so the binary is only
# rebuilt when its inputs change; a rebuild means granting Accessibility again.
#
# Log: ~/Library/Logs/periflowd.log
set -eu

LABEL=dev.periflow.periflowd
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
APP="$HOME/Applications/periflow.app"
DOMAIN="gui/$(id -u)"
HERE=$(cd "$(dirname "$0")" && pwd)

if [ "${1:-}" = uninstall ]; then
    launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
    rm -f "$PLIST"
    rm -rf "$APP"
    echo "removed $LABEL and $APP"
    echo "also remove 'periflow' from System Settings > Privacy & Security > Accessibility"
    exit 0
fi

SCRIPT=$(command -v periflowd) || { echo "periflowd not on PATH; install periflow first" >&2; exit 1; }
SCRIPT=$(realpath "$SCRIPT")  # the uv/pipx tool's own script, not the ~/.local/bin link
PYTHON=$(head -1 "$SCRIPT" | sed 's/^#!//')  # the tool venv's python: keep the venv path
[ -x "$PYTHON" ] || { echo "cannot find the python in $SCRIPT's shebang" >&2; exit 1; }
CONFIG="$HOME/.config/periflow/periflow.toml"
[ -f "$CONFIG" ] || { echo "missing $CONFIG" >&2; exit 1; }
LOG="$HOME/Library/Logs/periflowd.log"

# -- build the launcher app ---------------------------------------------------
BUILD=$(mktemp -d)
trap 'rm -rf "$BUILD"' EXIT
clang -O2 -Wall -Werror \
    -DPERIFLOW_PYTHON="\"$PYTHON\"" -DPERIFLOW_SCRIPT="\"$SCRIPT\"" \
    -o "$BUILD/periflowd" "$HERE/launcher.c"

BIN="$APP/Contents/MacOS/periflowd"
if [ -f "$APP/Contents/.build-src" ] && cmp -s "$BUILD/periflowd" "$APP/Contents/.build-src"; then
    echo "launcher unchanged: keeping the signed app (Accessibility grant stays valid)"
    REBUILT=no
else
    rm -rf "$APP"
    mkdir -p "$APP/Contents/MacOS"
    cp "$BUILD/periflowd" "$BIN"
    cp "$BUILD/periflowd" "$APP/Contents/.build-src"  # unsigned copy, for the change check
    cat > "$APP/Contents/Info.plist" <<INFO
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleIdentifier</key><string>$LABEL</string>
    <key>CFBundleName</key><string>periflow</string>
    <key>CFBundleDisplayName</key><string>periflow</string>
    <key>CFBundleExecutable</key><string>periflowd</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>0.1.0</string>
    <key>CFBundleVersion</key><string>1</string>
    <key>LSBackgroundOnly</key><true/>
    <key>LSMinimumSystemVersion</key><string>12.0</string>
</dict>
</plist>
INFO
    codesign --force --sign - --identifier "$LABEL" "$APP"
    REBUILT=yes
fi
codesign --verify --strict "$APP"

# -- the LaunchAgent ----------------------------------------------------------
mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>$LABEL</string>
    <key>AssociatedBundleIdentifiers</key><string>$LABEL</string>
    <key>ProgramArguments</key>
    <array>
        <string>$BIN</string>
        <string>--config</string>
        <string>$CONFIG</string>
    </array>
    <key>RunAtLoad</key><true/>
    <key>KeepAlive</key><true/>
    <key>ThrottleInterval</key><integer>10</integer>
    <key>ProcessType</key><string>Interactive</string>
    <key>StandardOutPath</key><string>$LOG</string>
    <key>StandardErrorPath</key><string>$LOG</string>
</dict>
</plist>
PLIST

launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
launchctl bootstrap "$DOMAIN" "$PLIST"
echo "installed $LABEL"
echo "  app:    $APP (rebuilt: $REBUILT)"
echo "  python: $PYTHON"
echo "  log:    $LOG"
if [ "$REBUILT" = yes ]; then
    echo "Grant Accessibility: System Settings > Privacy & Security > Accessibility,"
    echo "click +, pick $APP. launchd retries every 10 s, so it starts on its own after."
fi
