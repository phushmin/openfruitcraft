# Troubleshooting

The client caches a lot of server state in its Documents directory
(`/data/data/com.tod.fruitcraft/app_data/`). A stale or half-written cache
survives app updates and crashes the game **on the second launch** with
errors that look like server bugs. Symptom table:

| Symptom (logcat `-s Corona:V`) | Cause | Fix |
|---|---|---|
| `attempt to compare string with nil` in main chunk, second launch only | `constants.txt` cache lacks `version` (server response had no `LATEST_CONSTANTS_VERSION`) | server sends it; `adb shell pm clear com.tod.fruitcraft` once to reset caches |
| stuck at ~60 % loading, `json.encode` write error | constants cache encode failure | fixed in the patched client (guard logs to `fc_debug.txt`); clear app data |
| `attempt to perform arithmetic on field 'nectarPrice'` | player state missing `nectar_price`, or `getShopMultiplier` returning nil (level ≥ 20) | both fixed server- and client-side; clear app data |
| `attempt to index field 'cardShadow'` | `better_card_graphic` ab-flag true while assets are missing | server returns the live-server values (false) |
| *"Response did not contain required fields"* in leagues/tribes | response shape mismatch — see docs/PROTOCOL.md table | server returns live-identical shapes |
| Myket FATAL `NullPointerException … getGameId` | Myket SDK bug on emulators | patched: `devApiSupported` → `devApiSkipped` |
| connection error dialog, nothing in `server/access.log` | server process dead or unreachable | `server/keepalive.sh` supervisor; check with `curl http://<ip>:8080/health` |
| cards render without images | 480/770 card images are not in the APK — fetched from `cardpool/` | server serves them from `extracted/assets/` with level-fallback chain |
| *"player must see new loading page"* differences | splash style flag | `player/prepare` returns `better_splash_screen: true` |

## Useful commands

```bash
# reset ALL client caches (keeps the app installed)
adb shell pm clear com.tod.fruitcraft

# inspect client caches
adb shell "ls /data/data/com.tod.fruitcraft/app_data/"
adb shell "cat /data/data/com.tod.fruitcraft/app_data/constants.txt"

# client crash tracebacks (if the in-app guard missed it)
adb shell "cat /data/data/com.tod.fruitcraft/app_data/fc_debug.txt"

# who is the client talking to?
adb shell "cat /proc/net/tcp"          # remote addresses, hex
ss -tn | grep -E ':8080|:1337'         # on the server host
```

## Server-side logging

Every request/response/exception is logged with a decoded body to
`server/access.log` (see `server/requestlog.py`). Exceptions return error
code 100 with a full traceback in the log.
