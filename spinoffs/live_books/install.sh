#!/bin/bash
# Install two macOS launchd jobs for this user (no sudo):
#   local.live-books.recorder  runs run.sh at login and keeps it alive (crash, reboot, logout)
#   local.live-books.daily     runs `live.py daily` at 09:00 local (or on wake): health check, then the one eval
# Remove with ./uninstall.sh
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
AGENTS="$HOME/Library/LaunchAgents"
mkdir -p "$AGENTS" "$DIR/cache"
UID_=$(id -u)

# stop a recorder started by hand (nohup ./run.sh), so two never write at once
if [ -f "$DIR/cache/run.pid" ] && kill -0 "$(cat "$DIR/cache/run.pid")" 2>/dev/null; then
  kill "$(cat "$DIR/cache/run.pid")"; sleep 2
fi
pkill -f "live.py record" 2>/dev/null || true

cat > "$AGENTS/local.live-books.recorder.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>local.live-books.recorder</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$DIR/run.sh</string></array>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardErrorPath</key><string>$DIR/cache/launchd.err</string>
</dict></plist>
EOF

cat > "$AGENTS/local.live-books.daily.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>local.live-books.daily</string>
  <key>ProgramArguments</key><array><string>$DIR/../../.venv/bin/python</string><string>$DIR/live.py</string><string>daily</string></array>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>9</integer><key>Minute</key><integer>0</integer></dict>
  <key>StandardOutPath</key><string>$DIR/cache/daily.out</string>
  <key>StandardErrorPath</key><string>$DIR/cache/daily.err</string>
</dict></plist>
EOF

for job in recorder daily; do
  launchctl bootout "gui/$UID_/local.live-books.$job" 2>/dev/null || true
  launchctl bootstrap "gui/$UID_" "$AGENTS/local.live-books.$job.plist"
done
echo "installed; status: launchctl print gui/$UID_/local.live-books.recorder | grep state"
