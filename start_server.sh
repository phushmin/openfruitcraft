#!/usr/bin/env bash
# Fruitcraft private server launcher
cd "$(dirname "$0")/server"
if [ -f /proc/net/route ]; then
  IP=$(ip -4 addr show | grep -oP '192\.168\.31\.\d+' | head -1)
  echo "LAN IP: ${IP:-unknown} (expected 192.168.31.218)"
fi
exec python3 run.py 8080 1337
