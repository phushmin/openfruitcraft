# APK patching pipeline

## How the patched client works

The game is a Solar2D (Corona) app. All game logic is **Lua 5.1 bytecode**
(`*.lu`) packed inside `assets/resource.car`. The pipeline:

```
Fruitcraft_base.apk
  └─ assets/resource.car ──(carlib.py)──► 362 .lu files
       └─ Constants.lu ──(unluac)──► Constants.lua      # decompile
            ├─ hand-fix Lua5.2-only "goto" constructs   # unluac emits them
            ├─ bake safe default hosts (http://192.168.31.218:8080)
            ├─ append fc_config.txt loader (runtime override)
            ├─ defensive guards (json.encode, getShopMultiplier, …)
            └─ luac 5.1 ──► Constants.lu                # recompile
                 └─(carlib.build)──► resource.car ──► zip, zipalign, apksigner
```

Result: a client whose server address can be changed by editing a JSON file
in the APK — and which never talks to the original servers.

## One-command rebuild

```bash
python3 tools/build_apk.py [--host H] [--chat H] [--chat-port P] [--secure]
```

Requires on PATH: `zipalign`, `apksigner` (Android build-tools) and a
`debug.keystore` next to the script (create your own — see README; the pass
is supplied via `--ks-pass`).

## Lua 5.1 compiler (luac) notes — IMPORTANT

The client's Lua runtime is **32-bit-style**: its chunk header declares a
4-byte `size_t`. A stock 64-bit `luac` emits 8-byte `size_t` and the client
rejects the chunk with *"bad header in precompiled chunk"*.

Build a compatible `luac` from Lua 5.1.5 sources with two small patches
(both already applied to the copy used for the shipped APK):

1. `ldump.c` — dump string lengths as **4-byte little-endian** values
   (`DumpSize32`) instead of native `size_t`.
2. `lundump.c` — `luaU_header` writes `4` instead of `sizeof(size_t)`.

```bash
curl -LO https://www.lua.org/ftp/lua-5.1.5.tar.gz && tar xzf lua-5.1.5.tar.gz
# apply the two patches above, then:
cd lua-5.1.5 && make luac
./src/luac -o Constants.lu -s Constants.lua
```

`-s` (strip) is optional; keeping debug info gives readable line numbers in
runtime error dialogs — recommended while developing.

### unluac pitfalls

`unluac` sometimes emits `goto`/`::label::` constructs that are **not valid
Lua 5.1** — they must be hand-converted back to structured `if/else`. More
importantly, its re-nesting of complex `if/else` chains can be **semantically
wrong** (it silently changes `elseif` chains into nested `else` blocks —
this broke `getShopMultiplier` for level ≥ 20). Always diff the decompiled
output of your recompiled bytecode against the original and re-derive
suspect functions by hand.

## What is patched in Constants

1. All server host constants (plain + base64-encoded) → private server.
2. `https://` → `http://` for the API path prefixes.
3. A config loader reading `assets/fc_config.txt` at startup (overrides the
   hosts at runtime).
4. `Utils.MyketGameHub`: `devApiSupported` → `devApiSkipped` (the Myket SDK
   NPEs on emulators).
5. Defensive guards: `json.encode` failure on the constants cache (log +
   skip), `getShopMultiplier` nil result (safe default), and a global
   network-listener crash guard that writes tracebacks to the app's
   `fc_debug.txt` (pull with `adb shell cat
   /data/data/com.tod.fruitcraft/app_data/fc_debug.txt`).

## resource.car format

Handled by `carlib.py` (parse/build, byte-identical roundtrip verified):
a header, a name table, and per-entry zlib-deflated chunks. Entry names are
Lua module paths (`Constants.lu`, `Views.CardView.lu`, …).

## Emulator setup (Genymotion)

```bash
adb connect 127.0.0.1:6555
adb install -r Fruitcraft_patched.apk
adb root && adb remount                     # optional /etc/hosts redirect
adb logcat -s Corona:V                      # watch the game live
```

The emulator VM must be able to reach the server IP — Genymotion NAT maps
`10.0.2.2` to the host, but the patched client targets the LAN IP directly,
so the host WiFi network must own that address.
