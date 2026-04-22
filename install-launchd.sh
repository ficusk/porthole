#!/bin/sh
# Install porthole as a macOS LaunchAgent.
# Generates ~/Library/LaunchAgents/us.fic.porthole.plist from this repo's
# location, bootstraps it, and prints the management commands.
# Re-running reinstalls cleanly.

set -eu

LABEL="us.fic.porthole"
REPO_DIR="$(cd "$(dirname "$0")" && pwd)"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DOMAIN="gui/$(id -u)"

mkdir -p "$HOME/Library/LaunchAgents"

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>$LABEL</string>
    <key>ProgramArguments</key>
    <array>
        <string>/usr/bin/python3</string>
        <string>$REPO_DIR/porthole.py</string>
    </array>
    <key>WorkingDirectory</key>
    <string>$REPO_DIR</string>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
    </dict>
    <key>StandardOutPath</key>
    <string>$HOME/Library/Logs/porthole.log</string>
    <key>StandardErrorPath</key>
    <string>$HOME/Library/Logs/porthole.log</string>
</dict>
</plist>
EOF

if launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; then
    launchctl bootout "$DOMAIN/$LABEL"
fi
launchctl bootstrap "$DOMAIN" "$PLIST"

cat <<EOF
installed: $PLIST
logs:      $HOME/Library/Logs/porthole.log

manage with:
  launchctl print    $DOMAIN/$LABEL
  launchctl kickstart -k $DOMAIN/$LABEL   # restart (e.g. after editing porthole.py)
  launchctl bootout  $DOMAIN/$LABEL       # uninstall
EOF
