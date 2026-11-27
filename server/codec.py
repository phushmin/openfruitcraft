#!/usr/bin/env python3
"""Fruitcraft protocol codec — XOR + base64 (reverse engineered from Utils.Toolbox.lu)."""
import base64

API_XOR_KEY = (b"mwBSDp1n"   # parts[8]
               b"MhcdCrav"   # parts[5]
               b"ltVGADXT"   # parts[4]
               b"Fx7bN9mr"   # parts[6]
               b"0XMgyDez"   # parts[3]
               b"IJghf65l"   # parts[1]
               b"vXhRdLWr"   # parts[7]
               b"ScCk")      # parts[2]

CHAT_XOR_KEY = b"floatint201412bool23string"  # noobhub key: float+int+2014+12+bool+23+string


def xor_bytes(data: bytes, key: bytes) -> bytes:
    return bytes(b ^ key[i % len(key)] for i, b in enumerate(data))


def xor_encrypt(plaintext: str, key: bytes = API_XOR_KEY) -> str:
    """string -> base64(xor(string))"""
    return base64.b64encode(xor_bytes(plaintext.encode(), key)).decode()


def xor_decrypt(b64: str, key: bytes = API_XOR_KEY) -> str:
    """base64(xor(string)) -> string"""
    return xor_bytes(base64.b64decode(b64), key).decode('utf-8', 'replace')
