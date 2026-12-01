#!/bin/bash
# Stop the recorder and remove both launchd jobs. Recorded data in cache/ is kept.
for job in recorder daily; do
  launchctl bootout "gui/$(id -u)/local.live-books.$job" 2>/dev/null || true
  rm -f "$HOME/Library/LaunchAgents/local.live-books.$job.plist"
done
pkill -f "live.py record" 2>/dev/null || true
echo "removed"
