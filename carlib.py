#!/usr/bin/env python3
"""Shared library for parsing/building Corona resource.car (rac format).

Layout (reverse engineered):
  header: 'rac' 01 01 00 00 00 | u32 data_start | u32 count
  TOC (from offset 16): entries of [u32 flag][u32 offset][u32 namelen][name][pad4]
  at data_start: 12 filler bytes (observed: b'config.lu\\0\\0\\0')
  data records at 4-aligned offsets: [u32 rec_flag][u32 comp][u32 raw][blob]
"""
import struct
import re

FILLER = b'config.lu\x00\x00\x00'


def parse(data):
    data_start = struct.unpack_from('<I', data, 8)[0]
    entries = []  # (name, flag, rec_flag, comp, raw, blob) in TOC order
    off = 16
    while off < data_start:
        flag, foff, nlen = struct.unpack_from('<III', data, off)
        off += 12
        name = data[off:off + nlen].decode('latin-1')
        off += nlen + 1  # name bytes + NUL terminator
        off = (off + 3) & ~3
        if not (data_start <= foff < len(data)):
            break
        rec_flag, comp, raw = struct.unpack_from('<III', data, foff)
        blob = data[foff + 12:foff + 12 + raw]
        if blob[:4] != b'\x1bLua':
            try:
                blob = zlib.decompress(data[foff + 12:foff + 12 + comp])
            except Exception:
                pass
        entries.append((name, flag, rec_flag, comp, raw, blob))
    return entries, data_start


def build(entries):
    """entries: list of (name, flag, blob) — flag=TOC flag (1), blob=raw bytes.
    Replicates original layout: data_start = file offset of the LAST TOC entry's
    name (the root module 'config.lu'); data records follow immediately after."""
    names = entries

    def toc_bytes(offsets):
        toc = bytearray()
        for (name, flag, blob), foff in zip(names, offsets):
            nb = name.encode('latin-1')
            toc += struct.pack('<III', flag, foff, len(nb))
            toc += nb + b'\x00'
            while len(toc) % 4:
                toc += b'\x00'
        return bytes(toc)

    # fixed point on record offsets (toc length independent of offset values)
    offsets = [0] * len(names)
    for _ in range(3):
        pos = 16 + len(toc_bytes(offsets))
        for i, (name, flag, blob) in enumerate(names):
            pos = (pos + 3) & ~3
            offsets[i] = pos
            pos += 12 + len(blob)

    toc = toc_bytes(offsets)
    # data_start = file offset of the LAST entry's name
    nb_last = names[-1][0].encode('latin-1')
    pad_after_last = (-(len(nb_last) + 1)) % 4
    last_name_off = 16 + len(toc) - pad_after_last - (len(nb_last) + 1)
    data_start = last_name_off

    out = bytearray()
    out += b'rac\x01\x01\x00\x00\x00'
    out += struct.pack('<I', data_start)
    out += struct.pack('<I', len(names))
    out += toc
    for (name, flag, blob), foff in zip(names, offsets):
        while len(out) < foff:
            out += b'\x00'
        assert len(out) == foff, (foff, len(out), name)
        out += struct.pack('<III', 2, ((len(blob) + 3) & ~3) + 4, len(blob))
        out += blob
        while len(out) % 4:  # records are padded to 4 bytes (comp = align4(raw)+4)
            out += b'\x00'
    out += b'\xff\xff\xff\xff\x00\x00\x00\x00'  # archive footer (observed in original)
    return bytes(out)
