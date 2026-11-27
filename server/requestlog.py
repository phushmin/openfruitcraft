#!/usr/bin/env python3
"""Detailed request/response/error logging middleware for the Fruitcraft server."""
import json
import os
import time
import traceback

from flask import request

import db as dbm
from codec import xor_decrypt

LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'access.log')


def _log(line):
    try:
        with open(LOG_PATH, 'a') as f:
            f.write(line + '\n')
    except Exception:
        pass


def _decode_body():
    """decode the edata form body -> dict (or raw)."""
    try:
        raw = request.get_data(as_text=True) or ''
        if 'edata=' in raw:
            import urllib.parse
            fields = urllib.parse.parse_qs(raw)
            edata = (fields.get('edata') or [''])[0]
            version = (fields.get('version') or ['?'])[0]
            try:
                body = json.loads(xor_decrypt(edata))
                return body, version
            except Exception as e:
                return {'<decode_error>': str(e)}, version
        try:
            return json.loads(raw), '-'
        except Exception:
            return {}, '-'
    except Exception:
        return {}, '?'


def install_logging(app):
    @app.before_request
    def _before():
        request._t0 = time.time()
        if request.path.startswith('/static'):
            return
        body, version = _decode_body()
        cookie = request.cookies.get('FRUITPASSPORT', '-')
        _log(f"{'='*70}")
        _log(f">>> {time.strftime('%H:%M:%S')} {request.method} {request.path} "
             f"v={version} cookie={cookie[:12]}..")
        if body:
            b = json.dumps(body, ensure_ascii=False)
            _log(f"    body: {b[:500]}")

    @app.after_request
    def _after(resp):
        if request.path.startswith('/static'):
            return resp
        dt = (time.time() - getattr(request, '_t0', time.time())) * 1000
        try:
            size = len(resp.get_data())
        except Exception:
            try:
                resp.make_sequence()
                size = len(resp.get_data())
            except Exception:
                size = -1
        _log(f"<<< {request.method} {request.path} -> {resp.status_code} "
             f"({size}B, {dt:.0f}ms)")
        return resp

    @app.errorhandler(Exception)
    def _on_error(e):
        tb = traceback.format_exc()
        _log(f"!!! EXCEPTION on {request.method} {request.path}: {e}")
        _log(tb)
        try:
            from api import respond, err
            return respond(err(100))
        except Exception:
            return '{"status":false}', 500
