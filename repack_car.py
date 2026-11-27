#!/usr/bin/env python3
"""Repack resource.car from extracted .lu files — roundtrip test against original."""
import struct, zlib, os, sys, hashlib

def parse(data):
    data_start = struct.unpack_from('<I', data, 8)[0]
    off = 16
    entries = []
    while off < data_start:
        flag, foff, nlen = struct.unpack_from('<III', data, off)
        off += 12
        name = data[off:off+nlen].decode('latin-1')
        off += nlen
        off = (off + 3) & ~3
        rflag, comp, raw = struct.unpack_from('<III', data, foff)
        blob = data[foff+12:foff+12+raw]
        entries.append((name, flag, rflag, comp, raw, blob))
    tail = data[data_start:]  # includes mystery bytes + records? no: records are AT offsets >= data_start
    return entries, data_start

def build(entries, mystery=b'config.lu\x00\x00\x00'):
    # TOC
    toc = bytearray()
    # placeholder: header written later; offsets resolved after data layout known
    names = [(name, flag, rflag, raw, blob) for (name, flag, rflag, comp, raw, blob) in entries]
    # first pass: toc length depends only on names
    def toc_len():
        n = 0
        for name, flag, rflag, raw, blob in names:
            n += 12 + len(name) + ((4 - len(name) % 4) % 4 if len(name) % 4 else 0) + 0
        return n + 16
    # we need data offsets: data section starts at data_start; records sequential
    # iterate to fixed point: data_start = toc_len(); record i offset = prev end (+align?)
    # from observation: records NOT aligned (0x4764+0xae=0x4812, next at 0x4814 -> 2 pad!)
    # so pad records to 4 too? 0x37b8+0xf9f = 0x4757, next record 0x4758 (1 pad). and 0x4812->0x4814 (2 pad).
    # => records start at 4-aligned offsets? 0x37ac aligned, 0x4758 aligned, 0x4814 aligned, 0x48cc aligned. YES.
    data_start = toc_len()
    offsets = []
    pos = data_start + len(mystery)
    for name, flag, rflag, raw, blob in names:
        pos = (pos + 3) & ~3
        offsets.append(pos)
        pos += 12 + len(blob)
    # rebuild toc with real offsets
    toc = bytearray()
    for (name, flag, rflag, raw, blob), foff in zip(names, offsets):
        toc += struct.pack('<III', flag, foff, len(name))
        toc += name.encode('latin-1')
        while len(toc) % 4:
            toc += b'\x00'
    # data_start must equal 16 + len(toc) - 16 + 16? header is 16 bytes: 0..0x10
    data_start = 16 + len(toc) - 16 + 16  # = 16 + len(toc)? careful: toc starts at 16
    data_start = 16 + len(toc)
    # second pass with final data_start
    pos = data_start + len(mystery)
    offsets = []
    for name, flag, rflag, raw, blob in names:
        pos = (pos + 3) & ~3
        offsets.append(pos)
        pos += 12 + len(blob)
    toc = bytearray()
    for (name, flag, rflag, raw, blob), foff in zip(names, offsets):
        toc += struct.pack('<III', flag, foff, len(name))
        toc += name.encode('latin-1')
        while len(toc) % 4:
            toc += b'\x00'
    out = bytearray()
    out += b'rac\x01\x01\x00\x00\x00'
    out += struct.pack('<I', 16 + len(toc))
    out += struct.pack('<I', len(names))
    out += toc
    out += mystery
    for (name, flag, rflag, raw, blob), foff in zip(names, offsets):
        assert foff == len(out), (foff, len(out), name)
        out += struct.pack('<III', rflag, len(blob), len(blob))
        out += blob
    return bytes(out)

if __name__ == '__main__':
    data = open('extracted/assets/resource.car', 'rb').read()
    entries, ds = parse(data)
    print('entries:', len(entries), 'data_start:', hex(ds))
    # align blobs: original raw may include padding? blob lengths from raw field
    rebuilt = build(entries)
    open('repacked.car', 'wb').write(rebuilt)
    print('original size:', len(data), 'rebuilt:', len(rebuilt))
    same = data[:len(rebuilt)] == rebuilt
    print('identical prefix match:', same)
    if not same:
        # find first diff
        n = min(len(data), len(rebuilt))
        for i in range(n):
            if data[i] != rebuilt[i]:
                print('first diff at', hex(i))
                print('orig:', data[i-16:i+16].hex())
                print('new :', rebuilt[i-16:i+16].hex())
                break
