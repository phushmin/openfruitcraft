#!/usr/bin/env python3
"""Fruitcraft private server — entry point.

Starts:
  - HTTP API (Flask) on 0.0.0.0:8080
  - NoobHub chat (TCP) on 0.0.0.0:1337

Usage: python3 run.py [http_port] [chat_port]
"""
import logging
import sys
import threading

import db
import chat
import gamedata  # loads static data early


def main():
    http_port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    chat_port = int(sys.argv[2]) if len(sys.argv) > 2 else 1337

    db.init_db()
    chat.start_server('0.0.0.0', chat_port)
    print(f'[+] chat (noobhub) listening on 0.0.0.0:{chat_port}')

    from api import app
    logging.getLogger('werkzeug').setLevel(logging.WARNING)
    print(f'[+] http api listening on 0.0.0.0:{http_port}  (http://192.168.31.218:{http_port})')
    app.run(host='0.0.0.0', port=http_port, threaded=True, debug=False, use_reloader=False)


if __name__ == '__main__':
    main()
