#!/bin/bash
# Keep the recorder running: restart after a crash, and stop the Mac idling to sleep while it runs.
# Start:  nohup spinoffs/live_books/run.sh >/dev/null 2>&1 &
# Stop:   kill "$(cat spinoffs/live_books/cache/run.pid)"
cd "$(dirname "$0")" || exit 1
mkdir -p cache
echo $$ > cache/run.pid
PY="../../.venv/bin/python"
trap 'kill $CHILD 2>/dev/null; exit 0' TERM INT
while true; do
  caffeinate -i "$PY" live.py record >> cache/stdout.log 2>&1 &
  CHILD=$!
  wait $CHILD
  echo "$(date -u +%FT%TZ) recorder exited ($?); restarting in 30 s" >> cache/recorder.log
  sleep 30
done
