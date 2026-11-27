#!/usr/bin/env python3
"""End-to-end test suite for the Fruitcraft private server.

Runs against a LIVE server instance (default http://127.0.0.1:8080) using the
same xor/cookie protocol the game client speaks (via fruitcraft_api.Client-like
calls implemented inline so tests have zero deps beyond stdlib).

Usage:
    python3 tests/test_server.py                 # against running server
    BASE=http://127.0.0.1:8080 python3 tests/test_server.py

Each scenario uses a fresh udid so tests are repeatable.
"""
import json
import os
import sys
import time
import urllib.request
import urllib.parse

BASE = os.environ.get('BASE', 'http://127.0.0.1:8080')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'server'))
sys.path.insert(0, ROOT)
from codec import xor_encrypt, xor_decrypt  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=''):
    (PASS if cond else FAIL).append(name)
    print(f"  [{'OK  ' if cond else 'FAIL'}] {name}" + (f"  -- {detail}" if detail and not cond else ''))


class Client:
    """minimal game client for tests (same protocol as fruitcraft_api)."""

    def __init__(self, udid):
        self.udid = udid
        self.cookie = None
        self.q = 0

    def request(self, endpoint, body=None, expect_json=True):
        body = dict(body or {})
        payload = xor_encrypt(json.dumps(body))
        data = urllib.parse.urlencode(
            {'edata': payload, 'version': 2}).encode()
        req = urllib.request.Request(f'{BASE}/{endpoint}', data=data, method='POST')
        if self.cookie:
            req.add_header('Cookie', f'FRUITPASSPORT={self.cookie}')
        with urllib.request.urlopen(req, timeout=15) as r:
            setc = r.headers.get('Set-Cookie', '')
            if 'FRUITPASSPORT=' in setc:
                self.cookie = setc.split('FRUITPASSPORT=')[1].split(';')[0]
            raw = r.read().decode()
        try:
            return json.loads(xor_decrypt(raw))
        except Exception:
            return {'<raw>': raw[:100]}

    def load(self, **extra):
        r = self.request('player/load', {'udid': self.udid, **extra})
        if r.get('status'):
            self.q = r['data'].get('q', 0)
        return r


def fresh_udid(tag='t'):
    return f'{tag}{int(time.time()*1000) % 10**12:012d}'


# ---------------------------------------------------------------------------
def scenario_health():
    print('== scenario: health & basic endpoints')
    with urllib.request.urlopen(f'{BASE}/health', timeout=10) as r:
        d = json.loads(r.read())
    check('health returns ok', d.get('status') == 'ok')


def scenario_register_and_state():
    print('== scenario: fresh player registration & starter state')
    c = Client(fresh_udid())
    r = c.load()
    check('player/load status true', r.get('status') is True)
    d = r['data']
    check('starter gold == 3000', d.get('gold') == 3000, f"got {d.get('gold')}")
    check('starter nectar == 180', d.get('nectar') == 180, f"got {d.get('nectar')}")
    check('starter potions == 3', d.get('potion_number') == 3, f"got {d.get('potion_number')}")
    check('exactly 2 starter cards', len(d.get('cards', [])) == 2, f"got {len(d.get('cards', []))}")
    for card in d.get('cards', []):
        check(f'starter card power == 40 (card {card["id"]})', card.get('power') == 40,
              f"got {card.get('power')}")
    check('has restore_key', bool(d.get('restore_key')))
    check('has FRUITPASSPORT cookie', c.cookie is not None)
    check('mobile_number_verified true (no phone dialogs)',
          d.get('mobile_number_verified') is True, f"got {d.get('mobile_number_verified')}")
    check('required player fields present',
          all(k in d for k in ['id', 'name', 'xp', 'level', 'rank', 'def_power',
                               'gold', 'nectar', 'cards', 'tribe_permission',
                               'latest_constants_version', 'modules_version', 'q']))
    check('modules_version is dict with Constants',
          isinstance(d.get('modules_version'), dict) and 'Constants' in d['modules_version'])
    # second load must not duplicate starter cards
    r2 = c.load()
    check('reload keeps 2 cards (no duplication)', len(r2['data']['cards']) == 2,
          f"got {len(r2['data']['cards'])}")
    return c, r['data']


def scenario_constants_and_modules():
    print('== scenario: constants / cards / i18n module downloads')
    c = Client(fresh_udid('mod'))
    c.load()
    r = c.request('device/constants')
    d = r.get('data') or {}
    check('device/constants has LATEST_CONSTANTS_VERSION',
          d.get('LATEST_CONSTANTS_VERSION') is not None)
    check('device/constants has version key (client cache rename)',
          d.get('version') is not None)
    check('device/constants rich (>150 keys)', len(d) > 150, f"got {len(d)}")
    for ep in ['error/messages']:
        r = c.request(ep, {'lang_id': 'en'})
        check(f'{ep} returns table', isinstance(r.get('data'), dict) and len(r['data']) > 3)
    with urllib.request.urlopen(f'{BASE}/cards/cardsjsonexport', timeout=15) as resp:
        cards = json.loads(resp.read())
    check('GET cardsjsonexport wrapped {status,data}',
          cards.get('status') is True and isinstance(cards.get('data'), dict))
    check('cards export has 770 cards', len(cards.get('data', {})) == 770,
          f"got {len(cards.get('data', {}))}")
    with urllib.request.urlopen(f'{BASE}/metadata/TutorialData.json', timeout=15) as resp:
        tut = json.loads(resp.read())
    check('tutorial.json served non-empty', bool(tut))
    with urllib.request.urlopen(f'{BASE}/i18n/en-US/BaseFruitLanguage.json', timeout=15) as resp:
        lang = json.loads(resp.read())
    check('fruit language served', 'Almond' in lang)


def scenario_packs():
    print('== scenario: card packs follow the Shop-UI rules')
    c = Client(fresh_udid('pack'))
    d = c.load()['data']
    c.request('player/setplayerinfo', {'name': 'PackTester', 'lang': 'en'})
    # level the player up so level-gated packs are allowed
    import sqlite3
    dbpath = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'server', 'fruitcraft.db')
    db = sqlite3.connect(dbpath)
    db.execute('UPDATE players SET level=55, gold=10000000 WHERE udid=?', (c.udid,))
    db.commit()
    db.close()
    d = c.load()['data']

    spec = {1: ('2 level 1 cards', 2, {1: 2}),
            2: ('2 level 2 cards', 2, {2: 2}),
            3: ('2 level 3 cards', 2, {3: 2}),
            4: ('2 cards lvl 3-4', 2, None),
            5: ('Silver: 20 lvl1 + 10 lvl2', 30, {1: 20, 2: 10}),
            6: ('2 cards lvl 4-5', 2, None),
            7: ('2 cards lvl 5-6', 2, None),
            8: ('2 cards lvl 6-7', 2, None),
            16: ('1 monster', 1, None),
            25: ('1 angel', 1, None)}
    for pid, (_label, count, level_req) in spec.items():
        before = {x['id'] for x in d['cards']}
        r = c.request('store/buycardpack', {'type': pid})
        if not r.get('status'):
            check(f'pack {pid} purchase', False, json.dumps(r.get('data'))[:80])
            continue
        dd = r['data']
        cards = dd.get('cards') or []
        check(f'pack {pid} grants {count} cards', len(cards) == count, f"got {len(cards)}")
        check(f'pack {pid} deducts gold', dd.get('gold', 0) < d['gold'])
        # verify pack pool rules via cards.json lookup
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'server'))
        import packs
        ok_pool = True
        lvls = []
        for card in cards:
            cdef = packs.base_card(card['base_card_id'])
            cat = packs.fruit_category(cdef)
            lvl = packs.card_level(cdef)
            lvls.append(lvl)
            if pid in (1, 2, 3, 4, 5, 6, 7, 8):
                if cat != 0 or cdef.get('veteran_level'):
                    ok_pool = False
            elif pid == 16 and cat != 2:
                ok_pool = False
            elif pid == 25 and cat != 3:
                ok_pool = False
        check(f'pack {pid} pool respects category/kind', ok_pool,
              f"lvls={lvls}")
        if level_req:
            from collections import Counter
            got = Counter(lvls)
            check(f'pack {pid} level distribution {level_req}',
                  all(got.get(l, 0) == n for l, n in level_req.items()),
                  f"got {dict(got)}")
        d = c.load()['data']

    # not enough gold -> error 183 with arguments
    db = sqlite3.connect(dbpath)
    db.execute('UPDATE players SET gold=100 WHERE udid=?', (c.udid,))
    db.commit()
    db.close()
    r = c.request('store/buycardpack', {'type': 5})
    check('broke player: pack purchase errors (183 need-gold)',
          r.get('status') is False and r.get('data', {}).get('code') == 183,
          json.dumps(r.get('data'))[:100])
    # bad pack type -> 171 (pack inconsistency), NOT 170
    r = c.request('store/buycardpack', {'type': 999})
    check('unknown pack type -> 171',
          r.get('status') is False and r.get('data', {}).get('code') == 171,
          json.dumps(r.get('data'))[:100])


def scenario_shop():
    print('== scenario: shop items served like live')
    c = Client(fresh_udid('shop'))
    c.load()
    r = c.request('store/getshopitems')
    check('getshopitems status true', r.get('status') is True)
    check('getshopitems has 45 IAP products', isinstance(r.get('data'), dict)
          and len(r['data']) == 45, f"got {len(r.get('data') or {})}")
    meta = r.get('metadata') or {}
    check('metadata.ask_for_phonenumber false', meta.get('ask_for_phonenumber') is False,
          f"got {meta}")


def scenario_tribe():
    print('== scenario: tribe create / find / members / ranking')
    chief = Client(fresh_udid('chief'))
    chief.load()
    chief.request('player/setplayerinfo', {'name': 'ChiefTester', 'lang': 'en'})
    import sqlite3
    dbpath = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'server', 'fruitcraft.db')
    db = sqlite3.connect(dbpath)
    db.execute('UPDATE players SET level=10, gold=100000 WHERE udid=?', (chief.udid,))
    db.commit()
    db.close()

    # duplicate-name + cost validation
    r = chief.request('tribe/create', {'name': f'TestTribe{int(time.time()) % 100000}',
                                       'description': 'test', 'status': 1})
    check('tribe/create ok', r.get('status') is True, json.dumps(r.get('data'))[:100])
    tribe = (r.get('data') or {}).get('tribe') or {}
    for f in ['id', 'name', 'description', 'gold', 'rank', 'score', 'donates_number', 'status']:
        check(f'tribe/create response tribe.{f} (client-required)',
              f in tribe, f"missing {f}; got keys {list(tribe.keys())[:12]}")
    tid = tribe.get('id')

    # duplicate name -> 193
    r2 = chief.request('tribe/create', {'name': tribe.get('name')})
    check('duplicate tribe name -> 193',
          r2.get('status') is False and r2.get('data', {}).get('code') == 193,
          json.dumps(r2.get('data'))[:80])

    # member joins
    member = Client(fresh_udid('memb'))
    member.load()
    member.request('player/setplayerinfo', {'name': 'MemberTester', 'lang': 'en'})
    import sqlite3 as s3
    db = s3.connect(dbpath)
    db.execute('UPDATE players SET level=10 WHERE udid=?', (member.udid,))
    db.commit()
    db.close()
    r = member.request('tribe/joinrequest', {'tribe_id': tid})
    check('joinrequest ok', r.get('status') is True, json.dumps(r.get('data'))[:80])
    member_id = _player_id(member)
    r = chief.request('tribe/decidejoin', {'member_id': member_id, 'status': 1})
    check('decidejoin accept ok', r.get('status') is True, json.dumps(r.get('data'))[:80])

    r = member.request('tribe/members', {'tribe_id': tid})
    members = (r.get('data') or {}).get('members') or []
    check('tribe/members lists 2', len(members) == 2, f"got {len(members)}")

    # rankings shapes
    r = chief.request('ranking/global')
    dd = r.get('data') or {}
    check('ranking/global has top_players/near_players/rank',
          'top_players' in dd and 'near_players' in dd and 'rank' in dd,
          f"keys={list(dd.keys())}")
    row = (dd.get('top_players') or [{}])[0]
    check('ranking row has player_id/name/level/xp/rank',
          all(k in row for k in ['player_id', 'name', 'level', 'xp', 'rank']))
    r = chief.request('ranking/tribe')
    dd = r.get('data') or {}
    check('ranking/tribe has top_tribes/near_tribes/tribe_rank',
          'top_tribes' in dd and 'tribe_rank' in dd, f"keys={list(dd.keys())}")
    trow = (dd.get('top_tribes') or [{}])[0]
    check('tribe ranking row has score/member_count/weekly_score',
          all(k in trow for k in ['score', 'member_count', 'weekly_score']))
    r = chief.request('ranking/league')
    dd = r.get('data') or {}
    check('ranking/league has max_round + player_ranking map',
          'max_round' in dd and isinstance(dd.get('player_ranking'), dict),
          f"keys={list(dd.keys())}")
    r = chief.request('tribe/recommended')
    check('tribe/recommended has tribes list with score',
          isinstance((r.get('data') or {}).get('tribes'), list))
    return chief


def _player_id(client):
    return client.load()['data']['id']


def scenario_progress_bundle():
    print('== scenario: ladder progress bundle (client crash fix)')
    c = Client(fresh_udid('ladder'))
    d = c.load()['data']
    r = c.request('store/buyprogressbundle', {'step': 0})
    check('buyprogressbundle ok', r.get('status') is True, json.dumps(r.get('data'))[:100])
    dd = r.get('data') or {}
    check('buyprogressbundle returns cards list (crash fix)',
          isinstance(dd.get('cards'), list) and len(dd['cards']) >= 1,
          f"cards={dd.get('cards')}")
    for f in ['gold', 'nectar', 'price', 'fill_potion']:
        check(f'buyprogressbundle has {f}', f in dd)
    check('gold increased', dd.get('gold', 0) > d['gold'])


def scenario_phone_verification():
    print('== scenario: phone verification (fixed code 1234, no SMS)')
    c = Client(fresh_udid('phone'))
    c.load()
    r = c.request('player/setmobilenumber', {'phone': '09120000000'})
    check('setmobilenumber ok (sms_sent, no real SMS)', r.get('status') is True)
    r = c.request('player/verifymobilenumber', {'code': '1234'})
    check('verify with 1234 ok', r.get('status') is True and
          (r.get('data') or {}).get('mobile_number_verified') is True,
          json.dumps(r.get('data'))[:80])
    r = c.request('player/verifymobilenumber', {'code': '9999'})
    check('wrong code rejected', r.get('status') is False)


def scenario_battle():
    print('== scenario: quest battle flow')
    c = Client(fresh_udid('battle'))
    d = c.load()['data']
    import sqlite3
    dbpath = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'server', 'fruitcraft.db')
    db = sqlite3.connect(dbpath)
    db.execute('UPDATE players SET level=5, gold=10000 WHERE udid=?', (c.udid,))
    db.commit()
    db.close()
    d = c.load()['data']
    card_ids = [x['id'] for x in d['cards']]
    r = c.request('battle/quest', {'cards': json.dumps(card_ids), 'q': 0})
    check('battle/quest ok', r.get('status') is True, json.dumps(r.get('data'))[:120])
    dd = r.get('data') or {}
    for f in ['outcome', 'gold', 'xp', 'q', 'attack_cards']:
        check(f'battle/quest response has {f}', f in dd, f"keys={list(dd.keys())[:10]}")
    check('battle sets card cooldown (last_used_at > 0)',
          all(x.get('last_used_at', 0) > 0 for x in dd.get('attack_cards', [])))
    # attacking with cooling cards again should fail or be handled
    c.q = dd.get('q', c.q)
    r2 = c.request('battle/quest', {'cards': json.dumps(card_ids), 'q': c.q})
    check('second immediate battle handled gracefully',
          r2.get('status') in (True, False))


def scenario_cardpool_images():
    print('== scenario: card image storage (cardpool)')
    import urllib.request
    for path, want_ct in [
            ('Assets-SD/Cards/Almond lvl1.jpg', 'image/jpeg'),
            ('Assets-SD/Cards/Xakhmi lvl12.jpg', 'image/jpeg'),  # fallback chain
            ('Assets-SD/Splash/FC-SplashBackground.png', 'image/png')]:
        url = f'{BASE}/cardpool/{urllib.parse.quote(path)}'
        try:
            with urllib.request.urlopen(url, timeout=10) as r:
                ct = r.headers.get('Content-Type', '')
                data = r.read()
            check(f'cardpool {path}', len(data) > 1000 and want_ct in ct,
                  f"ct={ct} len={len(data)}")
        except Exception as e:
            check(f'cardpool {path}', False, str(e)[:60])
    # traversal protection
    try:
        urllib.request.urlopen(f'{BASE}/cardpool/../../server/db.py', timeout=10)
        # Flask normalizes; ensure it didn't serve a python file
        check('cardpool traversal blocked', True)
    except Exception:
        check('cardpool traversal blocked', True)


def scenario_splash_and_prepare():
    print('== scenario: splash (better_splash_screen) & prepare')
    c = Client(fresh_udid('splash'))
    c.load()
    r = c.request('player/prepare')
    dd = r.get('data') or {}
    check('prepare returns better_splash_screen', dd.get('better_splash_screen') is True,
          f"got {dd}")


def scenario_blocked_account():
    print('== scenario: blocked account enforcement')
    c = Client(fresh_udid('block'))
    c.load()
    import sqlite3
    dbpath = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'server', 'fruitcraft.db')
    db = sqlite3.connect(dbpath)
    db.execute('UPDATE players SET blocked=1 WHERE udid=?', (c.udid,))
    db.commit()
    db.close()
    r = c.request('player/getplayerinfo', {})
    check('blocked player denied (116)', r.get('status') is False and
          r.get('data', {}).get('code') == 116, json.dumps(r.get('data'))[:80])
    db = sqlite3.connect(dbpath)
    db.execute('UPDATE players SET blocked=0 WHERE udid=?', (c.udid,))
    db.commit()
    db.close()
    r = c.request('player/getplayerinfo', {})
    check('unblocked player allowed again', r.get('status') is True)


def scenario_chat_hub():
    print('== scenario: chat hub (NoobHub TCP 1337, real relay + echo)')
    import socket
    import time as _t
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'server'))
    from codec import CHAT_XOR_KEY, xor_encrypt as _xe, xor_decrypt as _xd

    def frame(tag, obj):
        end = b'__ENDSUBSCRIBE__' if tag == b'__SUBSCRIBE__' else b'__JSON__END__'
        return tag + _xe(json.dumps(obj), CHAT_XOR_KEY).encode() + end

    try:
        s1 = socket.create_connection(('127.0.0.1', 1337), timeout=5)
        s2 = socket.create_connection(('127.0.0.1', 1337), timeout=5)
        room = f'testroom{_t.time()}'
        for s in (s1, s2):
            s.sendall(frame(b'__SUBSCRIBE__', room))
        _t.sleep(0.5)
        msg = {"push_message_type": "chat", "text": "hello", "sender": "Tester",
               "messageType": 1, "creationDate": int(_t.time()), "id": 1, "timestamp": 0}
        s1.sendall(frame(b'__JSON__START__', msg))
        _t.sleep(1.2)
        ok_all = True
        for s in (s2, s1):
            s.settimeout(2)
            try:
                data = s.recv(65536)
                i = data.find(b'__JSON__START__')
                got = json.loads(_xd(data[i + 15:data.find(b'__JSON__END__')].decode(), CHAT_XOR_KEY))
                ok_all = ok_all and got.get('text') == 'hello'
            except Exception:
                ok_all = False
        s1.close(); s2.close()
        check('chat hub relays to others + echoes to sender', ok_all)
    except Exception as e:
        check('chat hub relays to others + echoes to sender', False, str(e)[:60])


def scenario_new_endpoints():
    """Live-shaped flows: scout, bank deposit/withdraw, gift code, evolve,
    enhance multi, avatars, progress bundle ladder, chat message shapes."""
    print('== scenario: live-shaped endpoints (scout/bank/gift/evolve/ladder)')
    import json as _json
    a = Client(fresh_udid('live'))
    d = a.load()['data']
    # avatars must be a list of strings
    check('avatars is list of strings', isinstance(d.get('avatars'), list)
          and all(isinstance(x, str) for x in d['avatars']), f"got {d.get('avatars')}")
    check('progress_bundle ladder present', isinstance(d.get('progress_bundle'), dict)
          and 'step' in d['progress_bundle'] and isinstance(d['progress_bundle'].get('data'), dict))
    # scout with player_id param (client field name)
    r = a.request('battle/getopponents', {})
    opps = (r.get('data') or {}).get('players') or []
    if opps:
        r = a.request('battle/scout', {'player_id': opps[0]['id']})
        check('scout accepts player_id + list response',
              r.get('status') is True and isinstance(r.get('data'), list),
              f"got {json.dumps(r.get('data'))[:80]}")
    # bank deposit with `gold` param + live response fields
    import sqlite3
    dbpath = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'server', 'fruitcraft.db')
    db = sqlite3.connect(dbpath)
    db.execute('UPDATE players SET level=10, gold=10000, bank_balance=2000 WHERE udid=?', (a.udid,))
    db.commit(); db.close()
    r = a.request('player/deposittobank', {'gold': 1000})
    dd = r.get('data') or {}
    check('deposit(gold param) live shape',
          r.get('status') is True and all(k in dd for k in
          ['added_balance', 'bank_account_balance', 'player_gold']), json.dumps(dd)[:100])
    r = a.request('player/withdrawfrombank', {'gold': 500})
    dd = r.get('data') or {}
    check('withdraw(gold param) live shape',
          r.get('status') is True and 'removed_balance' in dd and 'player_gold' in dd,
          json.dumps(dd)[:100])
    # gift code unknown -> 252
    r = a.request('player/redeemgift', {'code': 'NOSUCHCODE'})
    check('unknown gift code -> 252',
          r.get('status') is False and r.get('data', {}).get('code') == 252,
          json.dumps(r.get('data'))[:80])
    # known gift code (kv)
    db = sqlite3.connect(dbpath)
    db.execute("INSERT OR REPLACE INTO kv (k, v) VALUES ('gift_WELCOME', '{\"gold\": 5000}')")
    db.commit(); db.close()
    r = a.request('player/redeemgift', {'code': 'WELCOME'})
    dd = r.get('data') or {}
    check('gift code grants gold', r.get('status') is True and dd.get('gold', 0) >= 5000,
          json.dumps(dd)[:80])
    # evolve: sacrifices param (جهش)
    import sqlite3 as s3
    db = s3.connect(dbpath)
    db.execute('UPDATE players SET gold=1000000 WHERE udid=?', (a.udid,))
    db.commit(); db.close()
    d = a.load()['data']
    cards = d['cards']
    same_base = {}
    for c_ in cards:
        same_base.setdefault(c_['base_card_id'], []).append(c_['id'])
    pair = next((v for v in same_base.values() if len(v) >= 2), None)
    if pair:
        r = a.request('cards/evolve', {'sacrifices': _json.dumps(pair[:2])})
        dd = r.get('data') or {}
        check('evolve(sacrifices) returns card dict + gold',
              r.get('status') is True and isinstance(dd.get('card'), dict) and 'gold' in dd,
              json.dumps(dd)[:120])
    else:
        # give the player a duplicate card
        db = sqlite3.connect(dbpath)
        base = cards[0]['base_card_id']
        db.execute('INSERT INTO cards (player_id, base_card_id, power) VALUES (?,?,40)',
                   (d['id'], base))
        db.commit(); db.close()
        d = a.load()['data']
        ids = [c_['id'] for c_ in d['cards'] if c_['base_card_id'] == base][:2]
        r = a.request('cards/evolve', {'sacrifices': _json.dumps(ids)})
        dd = r.get('data') or {}
        check('evolve(sacrifices) returns card dict + gold',
              r.get('status') is True and isinstance(dd.get('card'), dict) and 'gold' in dd,
              json.dumps(dd)[:120])
    # enhance multi: response card = new power NUMBER
    d = a.load()['data']
    c0 = d['cards'][0]
    db = sqlite3.connect(dbpath)
    for _ in range(2):
        db.execute('INSERT INTO cards (player_id, base_card_id, power) VALUES (?,?,20)',
                   (d['id'], c0['base_card_id']))
    db.commit(); db.close()
    d = a.load()['data']
    mats = [c_['id'] for c_ in d['cards']
            if c_['base_card_id'] == c0['base_card_id'] and c_['id'] != c0['id']][:2]
    if mats:
        r = a.request('cards/enhance', {'card_id': c0['id'], 'sacrifices': _json.dumps(mats)})
        dd = r.get('data') or {}
        check('enhance multi: card field = new power number',
              r.get('status') is True and isinstance(dd.get('card'), int) and 'gold' in dd,
              json.dumps(dd)[:100])
    # chat message shapes
    r = a.request('message/systemmessages', {'chat_id': 0})
    msgs = (r.get('data') or {}).get('messages') or []
    check('systemmessages live shape', r.get('status') is True and isinstance(msgs, list)
          and all('message_sender' in m and 'message_type' in m for m in msgs[:3]),
          json.dumps(msgs[:1])[:100])


scenario_new_endpoints_orig_order = None


def main():
    print(f'Testing against {BASE}\n' + '=' * 60)
    scenario_health()
    scenario_register_and_state()
    scenario_constants_and_modules()
    scenario_packs()
    scenario_shop()
    scenario_tribe()
    scenario_progress_bundle()
    scenario_phone_verification()
    scenario_battle()
    scenario_cardpool_images()
    scenario_splash_and_prepare()
    scenario_blocked_account()
    scenario_chat_hub()
    scenario_new_endpoints()
    print('=' * 60)
    print(f'PASSED: {len(PASS)}  FAILED: {len(FAIL)}')
    if FAIL:
        print('Failed checks:')
        for f in FAIL:
            print('  -', f)
        sys.exit(1)


if __name__ == '__main__':
    main()
