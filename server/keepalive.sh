#!/usr/bin/env bash
# Keeps the Fruitcraft server running: restarts it if it dies.
# Usage:   setsid nohup ./keepalive.sh >/dev/null 2>&1 &
API_PORT="${1:-8080}"
CHAT_PORT="${2:-1337}"
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"
while true; do
  if ! ss -tln 2>/dev/null | grep -q ":$API_PORT "; then
    echo "[$(date '+%F %T')] starting server on $API_PORT/$CHAT_PORT" >> server.log
    python3 run.py "$API_PORT" "$CHAT_PORT" >> server.log 2>&1
    echo "[$(date '+%F %T')] server exited, restarting in 2s" >> server.log
  fi
  sleep 2
done
