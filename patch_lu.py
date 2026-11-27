#!/usr/bin/env python3
"""Patch Lua 5.1 bytecode string constants (length-prefixed, safe to resize)."""
import struct


def patch_string(data: bytes, old: str, new: str, expect: int = -1) -> tuple[bytes, int]:
    """Replace all occurrences of string constant `old` with `new` inside Lua 5.1 bytecode.
    Returns (new_data, replacements_made)."""
    count = 0
    out = bytearray()
    pos = 0
    token = bytes([4]) + struct.pack('<I', len(old) + 1) + old.encode() + b'\x00'
    repl = bytes([4]) + struct.pack('<I', len(new) + 1) + new.encode() + b'\x00'
    while True:
        i = data.find(token, pos)
        if i == -1:
            out += data[pos:]
            break
        out += data[pos:i]
        out += repl
        pos = i + len(token)
        count += 1
        if expect >= 0 and count >= expect:
            out += data[pos:]
            break
    return bytes(out), count


if __name__ == '__main__':
    import sys
    src, dst = sys.argv[1], sys.argv[2]
    data = open(src, 'rb').read()
    patches = [
        ("global.fruitcraft.co", "192.168.31.218:8080", 1),
        ("globalchat.fruitcraft.co", "192.168.31.218", 1),
        ("https://", "http://", -1),
    ]
    for old, new, expect in patches:
        data, n = patch_string(data, old, new, expect)
        print(f'patched {old!r} -> {new!r}: {n} occurrence(s)')
    open(dst, 'wb').write(data)
    print('wrote', dst)
