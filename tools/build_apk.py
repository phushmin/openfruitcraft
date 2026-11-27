#!/usr/bin/env python3
"""Rebuild resource.car with a patched Constants.lu and produce a signed APK.

Usage:
  python3 tools/build_apk.py [--host 192.168.31.218:8080] [--chat 192.168.31.218]
                             [--base Fruitcraft_base.apk] [--out Fruitcraft_patched.apk]

Pipeline:
  1. assets/fc_config.txt  (runtime server config read by the patched Constants)
  2. apk_src/Constants.lu  (Lua 5.1 bytecode, compiled from apk_src/Constants.lua)
  3. resource.car rebuilt via carlib (only Constants.lu replaced)
  4. zip updated + zipaligned + apksigner-signed with debug.keystore
"""
import argparse
import os
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from carlib import parse as car_parse, build as car_build  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--host', default='192.168.31.218:8080')
    ap.add_argument('--chat', default='192.168.31.218')
    ap.add_argument('--chat-port', type=int, default=1337)
    ap.add_argument('--secure', action='store_true')
    ap.add_argument('--base', default=os.path.join(ROOT, 'Fruitcraft_base.apk'))
    ap.add_argument('--out', default=os.path.join(ROOT, 'Fruitcraft_patched.apk'))
    ap.add_argument('--keystore', default=os.path.join(ROOT, 'debug.keystore'))
    ap.add_argument('--ks-pass', default='fruitcraft')
    args = ap.parse_args()

    work = os.path.join(ROOT, 'build_tmp')
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)

    # 1. runtime config file
    import json
    cfg = {"api_host": args.host, "chat_host": args.chat,
           "chat_port": args.chat_port, "secure": bool(args.secure)}
    cfg_path = os.path.join(work, 'fc_config.txt')
    open(cfg_path, 'w').write(json.dumps(cfg, indent=2))

    # 2. patched Constants bytecode (apk_src/Constants.lu must be pre-compiled;
    #    if missing, compile from apk_src/Constants.lua with luac 5.1)
    const_lu = os.path.join(ROOT, 'apk_src', 'Constants.lu')
    assert os.path.exists(const_lu), 'run: luac -o apk_src/Constants.lu -s apk_src/Constants.lua'

    # 3. rebuild resource.car
    with zipfile.ZipFile(args.base) as z:
        car_data = z.read('assets/resource.car')
    entries, _ = car_parse(car_data)
    patched = open(const_lu, 'rb').read()
    out_entries = [(n, f, (patched if n == 'Constants.lu' else b))
                   for (n, f, rf, c, r, b) in entries]
    car_path = os.path.join(work, 'resource.car')
    open(car_path, 'wb').write(car_build(out_entries))
    print(f'resource.car rebuilt: {len(out_entries)} entries')

    # 4. rewrite APK (replace resource.car, add fc_config.txt — no duplicate entries)
    tmp_apk = os.path.join(work, 'unsigned.apk')
    with zipfile.ZipFile(args.base) as zin, \
            zipfile.ZipFile(tmp_apk, 'w', zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            if item.filename == 'assets/resource.car':
                continue
            if item.filename == 'META-INF/*' or item.filename.startswith('META-INF/'):
                continue  # drop old signatures
            zout.writestr(item, zin.read(item.filename))
        zout.write(car_path, 'assets/resource.car')
        zout.write(cfg_path, 'assets/fc_config.txt')
    print('apk rewritten with resource.car + assets/fc_config.txt')

    # zipalign + sign
    aligned = os.path.join(work, 'aligned.apk')
    subprocess.run(['zipalign', '-f', '4', tmp_apk, aligned], check=True)
    subprocess.run(['apksigner', 'sign', '--ks', args.keystore,
                    '--ks-pass', f'pass:{args.ks_pass}',
                    '--key-pass', f'pass:{args.ks_pass}',
                    '--out', args.out, aligned], check=True)
    shutil.rmtree(work, ignore_errors=True)
    print(f'signed APK written: {args.out}')


if __name__ == '__main__':
    main()
