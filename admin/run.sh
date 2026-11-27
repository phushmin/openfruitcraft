#!/usr/bin/env bash
# Start the Fruitcraft admin panel on 0.0.0.0:8081.
# The admin password is generated on first run and printed to the console
# (also stored in admin/admin_config.json, chmod 600).
cd "$(dirname "$0")/.." || exit 1
exec python3 admin/admin.py
