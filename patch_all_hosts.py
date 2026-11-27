#!/usr/bin/env python3
"""Patch ALL server host constants (plain + base64-encoded) in Constants.lu."""
import base64
import sys

sys.path.insert(0, '.')
from patch_lu import patch_string

src, dst = sys.argv[1], sys.argv[2]
data = open(src, 'rb').read()

API_HOST_B64 = base64.b64encode(b'192.168.31.218:8080').decode()
CHAT_HOST_B64 = base64.b64encode(b'192.168.31.218').decode()

patches = [
    # plain strings
    ("global.fruitcraft.co", "192.168.31.218:8080", 1),
    ("globalchat.fruitcraft.co", "192.168.31.218", 1),
    ("https://", "http://", -1),
    # base64-encoded hosts (default/local/test branches)
    ("aXJhbi5mcnVpdGNyYWZ0Lmly", API_HOST_B64, 1),            # iran.fruitcraft.ir
    ("aXJhbmNoYXQuZnJ1aXRjcmFmdC5pcg==", CHAT_HOST_B64, 1),   # iranchat.fruitcraft.ir
    ("ZnJ1aXQxLmFyaWFoYW1yYWguaXI=", API_HOST_B64, 1),        # fruit1.ariahamrah.ir
    ("ZnJ1aXQ0LmFyaWFoYW1yYWguaXI=", API_HOST_B64, 1),        # fruit4.ariahamrah.ir
]
total = 0
for old, new, expect in patches:
    data, n = patch_string(data, old, new, expect)
    total += n
    print(f'{old[:36]:38s} -> {new[:28]:30s} x{n}')
print('total patched:', total)
open(dst, 'wb').write(data)
print('wrote', dst)
