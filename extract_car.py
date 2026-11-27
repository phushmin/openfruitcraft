#!/usr/bin/env python3
"""Robust extract: scan TOC for validated name entries, then read data records."""
import struct, zlib, os, sys, re

src, outdir = sys.argv[1], sys.argv[2]
data = open(src, 'rb').read()
data_start = struct.unpack_from('<I', data, 8)[0]
toc = data[16:data_start]

entries = {}
for m in re.finditer(rb'[\x20-\x7e]{4,200}', toc):
    p = m.start()
    name = m.group().decode('latin-1')
    if p < 4:
        continue
    nlen = struct.unpack_from('<I', toc, p-4)[0]
    foff = struct.unpack_from('<I', toc, p-8)[0]
    flag = struct.unpack_from('<I', toc, p-12)[0]
    if nlen == len(name) and data_start <= foff < len(data) and flag in (0, 1, 2):
        entries[name] = (foff, flag)

print(f'validated entries: {len(entries)}')
os.makedirs(outdir, exist_ok=True)
ok = fail = 0
fails = []
for name, (foff, flag) in entries.items():
    try:
        rflag, comp, raw = struct.unpack_from('<III', data, foff)
        blob = data[foff+12:foff+12+raw]
        if blob[:4] != b'\x1bLua':
            try:
                blob = zlib.decompress(data[foff+12:foff+12+comp])
            except Exception:
                pass
        out = os.path.join(outdir, name.replace('\\', '/'))
        os.makedirs(os.path.dirname(out), exist_ok=True)
        open(out, 'wb').write(blob)
        ok += 1
    except Exception as e:
        fail += 1
        fails.append((name, hex(foff), str(e)))
print(f'ok={ok} fail={fail}')
for f in fails[:10]:
    print('FAIL', f)
