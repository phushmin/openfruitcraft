# OpenFruitcraft — Private Server & Patched Client

A complete, self-hosted reimplementation of the **Fruitcraft** game backend,
plus a patched Android client that connects to *your* server only. Everything
here was produced by reverse engineering `Fruitcraft_base.apk` (a Corona /
Solar2D Lua game).

> ⚠️ For private, educational use with your own game sessions. Do not use it
> to attack the live service.

---

## Repository layout

```
fruitcraft_hack/
├── README.md                  ← this file
├── docs/
│   ├── PROTOCOL.md            ← wire protocol, XOR key, endpoint reference
│   ├── PATCHING.md            ← APK rebuild pipeline, server config file
│   └── TROUBLESHOOTING.md     ← client cache pitfalls & fixes
├── server/                    ← THE PRIVATE SERVER (Python + SQLite)
│   ├── run.py                 ← entry point:  HTTP 8080 + chat TCP 1337
│   ├── keepalive.sh           ← auto-restart supervisor
│   ├── api.py                 ← all game endpoints (Flask)
│   ├── db.py                  ← SQLite schema + tiny migrations
│   ├── gamedata.py            ← static game data loader + battle math
│   ├── packs.py               ← card pack rules (mirrors the Shop UI)
│   ├── codec.py               ← XOR + base64 request/response codec
│   ├── chat.py                ← NoobHub-compatible TCP chat relay
│   ├── requestlog.py          ← detailed request/response/error logging
│   └── data/                  ← static game data (cards, fruits, i18n, ...)
├── admin/                     ← web admin panel (Flask, port 8081)
├── tests/
│   └── test_server.py         ← 100+ end-to-end checks, 13 scenarios
├── tools/
│   └── build_apk.py           ← one-command APK rebuild & re-sign
├── apk_src/                   ← patched Lua sources compiled into the APK
│   ├── Constants.lua          ← decompiled + goto-fixed + config override
│   └── fc_config.txt          ← runtime server config (assets/fc_config.txt)
├── decompiled/                ← all 362 decompiled Lua files (reference)
├── carlib.py                  ← resource.car parser/builder (byte-exact)
├── patch_lu.py                ← Lua bytecode string patcher
├── fruitcraft_api.py          ← Python client for testing/live research
├── Fruitcraft_base.apk        ← original APK (input for the pipeline)
└── Fruitcraft_patched.apk     ← ready-to-install patched APK
```

## Quick start

### 1. Run the server

```bash
cd server
setsid nohup ./keepalive.sh 8080 1337 >/dev/null 2>&1 &   # auto-restarting
curl http://127.0.0.1:8080/health                          # {"status":"ok",...}
```

Requirements: Python 3.10+, Flask (`pip install flask`). No other deps.

### 2. Install the patched APK

`Fruitcraft_patched.apk` is pre-built and pre-signed. Install it directly:

```bash
adb install Fruitcraft_patched.apk
```

The client defaults to `192.168.31.218:8080` (API) and `192.168.31.218:1337`
(chat). **To point it at a different server, you do NOT need to touch Lua** —
see [Repointing the client](#repointing-the-client) below.

### 3. Admin panel

```bash
bash admin/run.sh        # http://localhost:8081 — password printed on first run
```

Features: full player editing (gold/level/cards/...), account blocking (kills
sessions instantly), tribe management, gift codes, card database with real
game images, constants editor, access-log viewer.

### 4. Tests

```bash
python3 server/run.py 8080 1337 &     # or the keepalive supervisor
python3 tests/test_server.py          # 13 scenarios, 100+ checks
```

Covers: registration & starter state (2 cards @ power 40, 3000 gold, 180
nectar), pack rules per the Shop UI, shop items, tribe create/join/members +
required response fields, rankings shapes, ladder progress-bundle (client
crash fix), phone verification (fixed code 1234), quest battle flow, card
image storage (cardpool), splash flag, account blocking, chat hub, module
downloads.

---

## Repointing the client

The patched client reads **`assets/fc_config.txt`** (plain JSON) from its own
APK at every startup:

```json
{
  "api_host":  "192.168.31.218:8080",
  "chat_host": "192.168.31.218",
  "chat_port": 1337,
  "secure":    false
}
```

To change servers, rebuild in one command (no Lua decompiling needed):

```bash
python3 tools/build_apk.py --host 10.0.0.5:8080 --chat 10.0.0.5 --out My.apk
```

The script rewrites `resource.car` (with the config-aware `Constants.lu`),
adds `fc_config.txt`, zipaligns and signs with a debug keystore
(`apksigner sign --ks debug.keystore ...`). Build your own keystore with
`keytool -genkeypair -v -keystore debug.keystore -alias androiddebugkey
-storepass <your-pass> -keypass <your-pass> -dname "CN=Android Debug"` —
keep the password private, it is not part of this repo.

Deep-patching Lua (only needed if the game logic itself must change) is
documented in [docs/PATCHING.md](docs/PATCHING.md), including the Lua 5.1
`luac` build notes (the client requires 4-byte `size_t` bytecode).

## Defense in depth: no traffic ever reaches the live servers

1. **Client patch** — every host constant in `Constants` (plain and
   base64-encoded variants) is rewritten to the private server; `https://`
   prefixes become `http://`.
2. **Emulator `/etc/hosts`** (optional, belt & braces) — maps the game's
   domains to the private server IP:
   ```bash
   adb root && adb remount
   adb shell "echo '192.168.31.218 global.fruitcraft.co' >> /etc/hosts"
   # + iran.fruitcraft.ir, globalchat.fruitcraft.co, iranchat.fruitcraft.ir,
   #   fruit1.ariahamrah.ir, fruit4.ariahamrah.ir
   ```

Verified with `ss -tn` on the host and `/proc/net/tcp` on the device: only
the private server's ports are contacted. Ad/SDK traffic (AppsFlyer, Tapsell,
Chartboost) is unrelated to the game API.

## Game features implemented

Registration & device-ID login (`FRUITPASSPORT` cookie), full player state,
quest battles & PvP scouting with anti-replay (`q` counter + `check` md5),
card cooldowns & paid cool-off (exact client formula), card packs (all 10
types incl. Monsters & Angels), shop items (IAP catalog), card enhancement /
evolution / nectarify / potionize, gold building & bank, tribes (create, find,
recommended, join requests, members, donate, kick/promote), leagues &
rankings (global/local/rising/league/tribe), auctions (bid/sellnow/follow),
messages & push (chat TCP relay + NoobHub protocol), daily wheel, ads reward
stub, achievements (base64 blob), tutorial state, module/i18n download
pipeline, captcha & image storage stubs, card images (480/770 images are not
in the APK — served from `cardpool/` with fallback chains).

## Documentation

- [docs/PROTOCOL.md](docs/PROTOCOL.md) — wire format, XOR key, all endpoints
- [docs/PATCHING.md](docs/PATCHING.md) — APK pipeline, Lua toolchain, config
- [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) — cache pitfalls
- [admin/README.md](admin/README.md) — admin panel
