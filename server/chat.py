#!/usr/bin/env python3
"""NoobHub-compatible TCP pub/sub server (port 1337).

Wire protocol (reverse engineered from Utils.noobhub.lu):
  subscribe:    __SUBSCRIBE__<b64(xor(json(channel)))>__ENDSUBSCRIBE__
  unsubscribe:  __UNSUBSCRIBE__<b64(xor(json(channel)))>__ENDUNSUBSCRIBE__
  publish:      __JSON__START__<b64(xor(json(message)))>__JSON__END__

Server relays published messages to every other client subscribed to the same
channel, and persists chat messages.
"""
import base64
import json
import socket
import sqlite3
import threading
import time

from codec import CHAT_XOR_KEY, xor_encrypt, xor_decrypt

SUB = b'__SUBSCRIBE__'
SUB_END = b'__ENDSUBSCRIBE__'
UNSUB = b'__UNSUBSCRIBE__'
UNSUB_END = b'__ENDUNSUBSCRIBE__'
JSON_START = b'__JSON__START__'
JSON_END = b'__JSON__END__'


class Hub:
    def __init__(self):
        self.clients = {}   # conn -> {'channels': set(), 'buffer': b'', 'player': None}
        self.lock = threading.Lock()

    # ---- registry ----
    def register(self, conn):
        with self.lock:
            self.clients[conn] = {'channels': set(), 'buffer': b''}

    def unregister(self, conn):
        with self.lock:
            self.clients.pop(conn, None)

    def subscribe(self, conn, channel: str):
        with self.lock:
            c = self.clients.get(conn)
            if c is not None:
                c['channels'].add(channel)

    def unsubscribe(self, conn, channel: str):
        with self.lock:
            c = self.clients.get(conn)
            if c is not None:
                c['channels'].discard(channel)

    def subscribers(self, channel: str):
        with self.lock:
            return [conn for conn, c in self.clients.items() if channel in c['channels']]

    # ---- send ----
    def send(self, conn, message: dict):
        try:
            frame = JSON_START + xor_encrypt(json.dumps(message), CHAT_XOR_KEY).encode() + JSON_END
            conn.sendall(frame)
        except Exception:
            pass

    def publish(self, channel: str, message: dict, sender=None, echo=True):
        """relay message to subscribers of channel. Echo to sender too (the
        client's chat view appends received messages; without echo a solo
        player never sees their own message arrive)."""
        for conn in self.subscribers(channel):
            if conn is not sender or echo:
                self.send(conn, message)

    def publish_to_player(self, player_id, message: dict):
        self.publish(f'user{player_id}', message)

    def publish_to_tribe(self, tribe_id, message: dict, exclude=None):
        for conn in self.subscribers(f'tribe{tribe_id}'):
            if conn is not exclude:
                self.send(conn, message)


HUB = Hub()


def _persist_chat(channel, message):
    try:
        if (message.get('push_message_type') or 'chat') != 'chat':
            return
        db = sqlite3.connect('fruitcraft.db', check_same_thread=False)
        db.execute('INSERT INTO chat_messages (room, player_id, sender, text, created_at) '
                   'VALUES (?,?,?,?,?)',
                   (channel, 0, str(message.get('sender', '')), str(message.get('text', '')),
                    int(time.time())))
        db.commit()
        db.close()
    except Exception:
        pass


def handle_conn(conn, addr):
    HUB.register(conn)
    try:
        while True:
            try:
                chunk = conn.recv(65536)
            except Exception:
                break
            if not chunk:
                break
            with HUB.lock:
                c = HUB.clients.get(conn)
                if c is None:
                    break
                c['buffer'] += chunk
                buf = c['buffer']
            # process complete frames
            while True:
                progressed = False
                for (start_tag, end_tag, action) in (
                        (SUB, SUB_END, 'sub'),
                        (UNSUB, UNSUB_END, 'unsub'),
                        (JSON_START, JSON_END, 'json')):
                    s = buf.find(start_tag)
                    if s == -1:
                        continue
                    e = buf.find(end_tag, s + len(start_tag))
                    if e == -1:
                        break
                    payload = buf[s + len(start_tag):e]
                    buf = buf[:s] + buf[e + len(end_tag):]
                    progressed = True
                    try:
                        text = xor_decrypt(payload.decode('ascii', 'ignore'), CHAT_XOR_KEY)
                        obj = json.loads(text)
                    except Exception:
                        continue
                    if action == 'sub':
                        ch = obj if isinstance(obj, str) else obj.get('channel', '')
                        HUB.subscribe(conn, str(ch))
                    elif action == 'unsub':
                        ch = obj if isinstance(obj, str) else obj.get('channel', '')
                        HUB.unsubscribe(conn, str(ch))
                    else:
                        ch = None
                        with HUB.lock:
                            cc = HUB.clients.get(conn)
                            ch = next(iter(cc['channels']), None) if cc and cc['channels'] else None
                        if ch:
                            _persist_chat(str(ch), obj)
                            HUB.publish(str(ch), obj, sender=conn)
                    break
                if not progressed:
                    break
            with HUB.lock:
                c = HUB.clients.get(conn)
                if c is not None:
                    c['buffer'] = buf
    except Exception:
        pass
    finally:
        HUB.unregister(conn)
        try:
            conn.close()
        except Exception:
            pass


def start_server(host='0.0.0.0', port=1337):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, port))
    srv.listen(64)
    t = threading.Thread(target=_accept_loop, args=(srv,), daemon=True)
    t.start()
    return srv


def _accept_loop(srv):
    while True:
        conn, addr = srv.accept()
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        threading.Thread(target=handle_conn, args=(conn, addr), daemon=True).start()
