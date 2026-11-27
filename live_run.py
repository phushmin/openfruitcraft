#!/usr/bin/env python3
"""Live-server research runner for Fruitcraft (account 33877).
Usage: python3 live_run.py <stage>
Logs every request/response to live_requests.jsonl and saves named dumps in live/.
"""
import json, sys, time, os
sys.path.insert(0, '/home/fazel/Documents/fruitcraft_hack')
import fruitcraft_api

BASE = '/home/fazel/Documents/fruitcraft_hack'
LIVE = os.path.join(BASE, 'live')
LOG = os.path.join(BASE, 'live_requests.jsonl')
os.makedirs(LIVE, exist_ok=True)

def log(entry):
    with open(LOG, 'a') as f:
        f.write(json.dumps(entry, ensure_ascii=False) + '\n')

def dump(name, obj):
    p = os.path.join(LIVE, name + '.json')
    with open(p, 'w') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    return p

def get_client():
    dev_p = os.path.join(BASE, 'research_device.json')
    if os.path.exists(dev_p):
        dev = json.load(open(dev_p))
        udid, rkey = dev['udid'], dev.get('restore_key')
    else:
        acc = json.load(open(os.path.join(BASE, 'account.json')))
        udid, rkey = acc['udid'], acc.get('restore_key')
    c = fruitcraft_api.FruitcraftClient(udid=udid,
        save_path=os.path.join(BASE, 'live_session.json'))
    c._restore_key = rkey
    return c, {'udid': udid, 'restore_key': rkey}

def call(c, endpoint, body=None, tag=None, save=None, min_gap=6.0):
    """One throttled request with 403 retry. Returns response dict."""
    state = {'last': getattr(call, '_last_ts', 0)}
    wait = state['last'] + min_gap - time.time()
    if wait > 0:
        time.sleep(wait)
    resp = None
    for attempt in range(3):
        try:
            t0 = time.time()
            resp = c.request(endpoint, body or {})
            break
        except Exception as e:
            msg = str(e)
            log({'ts': time.time(), 'endpoint': endpoint, 'error': msg, 'attempt': attempt})
            if '403' in msg or 'HTTP' in msg:
                time.sleep(120)
            else:
                time.sleep(5)
    call._last_ts = time.time()
    if resp is None:
        return None
    log({'ts': time.time(), 'endpoint': endpoint, 'body': body,
         'status': resp.get('status'), 'error_code': (resp.get('data') or {}).get('error') if isinstance(resp.get('data'), dict) else None,
         'resp_head': json.dumps(resp, ensure_ascii=False)[:600]})
    if save:
        dump(save, resp)
    if tag:
        print(tag, '->', resp.get('status'))
    time.sleep(0.2)
    return resp

if __name__ == '__main__':
    cmd = sys.argv[1]
    c, acc = get_client()
    if cmd not in ('load',):
        # every process must prime the session cookie with player/load or live server 403s
        c.load_player(restore_key=c._restore_key)
        time.sleep(6)

    if cmd == 'load':
        r = c.load_player(restore_key=c._restore_key)
        dump('load_1', r)
        d = r.get('data', {})
        print(json.dumps({k: d.get(k) for k in ('id','name','gold','level','xp','total_quests','total_battles','tribe_permission','potion_number','nectar','q')}, ensure_ascii=False))
        print('cards:', json.dumps(d.get('cards')))

    elif cmd == 'quest':
        # use every card whose cooldown has passed
        if not c.data:
            c.load_player(restore_key=c._restore_key)
        cards = c.data['cards']
        now = time.time()
        from fruitcraft_api import load_base_defs
        base = load_base_defs(os.path.join(BASE, 'server', 'data', 'cards.json'))
        ready = [x['id'] for x in cards if x.get('last_used_at',0) + base[str(x['base_card_id'])]['cooldown'] + 2 <= now]
        if not ready:
            cooling = [(x['id'], base[str(x['base_card_id'])]['cooldown'] + x['last_used_at'] - now) for x in cards]
            print('NO_READY', json.dumps(cooling))
        else:
            r = call(c, 'battle/quest', {'cards': json.dumps(ready)}, tag='quest', save='quest_' + str(int(now)))
            if r and r.get('status'):
                c.session_q = r['data'].get('q', c.session_q)
                # refresh card last_used_at locally
                used = set(ready)
                for x in c.data['cards']:
                    if x['id'] in used:
                        x['last_used_at'] = int(now)
                print(json.dumps({k: r['data'].get(k) for k in ('outcome','gold_added','xp_added','level','gift_card','boss_mode','q','total_quests','tribe_gold')}))

    elif cmd == 'shop':
        r = call(c, 'store/getshopitems', {}, tag='shop', save=None)
        if r and r.get('status'):
            dump('shopitems_live_full', r)
            with open(os.path.join(BASE,'server','data','shopitems_live.json'),'w') as f:
                json.dump(r, f, ensure_ascii=False, indent=1)
            data = r['data']
            print('item count:', len(data))
            for k, v in sorted(data.items(), key=lambda kv: int(kv[0])):
                desc = v.get('description','')
                print(k, '|', v.get('name'), '| price:', v.get('price',{}).get('13'), '| keys:', [kk for kk in v.keys() if kk not in ('onsale','price')])

    elif cmd == 'buypack':
        itype = int(sys.argv[2])
        r = call(c, 'store/buycardpack', {'type': itype}, tag=f'buypack{itype}', save=f'buypack_{itype}_{int(time.time())}')
        print(json.dumps(r, ensure_ascii=False)[:2000])

    elif cmd == 'grind':
        # repeated quests while waiting for cooldowns; buy Brown pack when affordable
        if not c.data:
            c.load_player(restore_key=c._restore_key)
        from fruitcraft_api import load_base_defs
        base = load_base_defs(os.path.join(BASE, 'server', 'data', 'cards.json'))
        n = int(sys.argv[2]) if len(sys.argv) > 2 else 4
        for i in range(n):
            now = time.time()
            ready = [x['id'] for x in c.data['cards']
                     if x.get('last_used_at', 0) + base[str(x['base_card_id'])]['cooldown'] + 2 <= now]
            if len(ready) > 5:  # server rejects >5 cards with error 101
                pw = {x['id']: x['power'] for x in c.data['cards']}
                ready = sorted(ready, key=lambda i: -pw[i])[:5]
            if not ready:
                waits = [x.get('last_used_at',0) + base[str(x['base_card_id'])]['cooldown'] + 2 - now
                         for x in c.data['cards']]
                w = min(waits)
                print(f'waiting {w:.0f}s for cooldown...')
                time.sleep(max(w, 0) + 1)
                continue
            r = call(c, 'battle/quest', {'cards': json.dumps(ready)}, tag=f'quest{i}', save=f'quest_{i}_{int(now)}')
            if r and r.get('status'):
                c.session_q = r['data'].get('q', c.session_q)
                print(json.dumps({k: r['data'].get(k) for k in ('outcome','gold','gold_added','xp','xp_added','level','gift_card','boss_mode','q','total_quests')}, ensure_ascii=False))
                for x in c.data['cards']:
                    if x['id'] in set(ready):
                        x['last_used_at'] = int(now)
                # sync gold/level from response
                c.data['gold'] = r['data'].get('gold', c.data.get('gold'))
                c.data['level'] = r['data'].get('level', c.data.get('level'))
            elif r:
                print('quest failed:', json.dumps(r, ensure_ascii=False)[:300])
                break
            gold = c.data.get('gold', 0)
            if gold >= 600:
                r = call(c, 'store/buycardpack', {'type': 1}, tag='buypack1', save=f'buypack_1_{int(time.time())}')
                if r and r.get('status'):
                    c.data['gold'] = r['data'].get('gold', gold)
                    newc = r['data'].get('cards', [])
                    print('NEW CARDS:', json.dumps(newc))
                    c.data['cards'].extend(newc)
        print('final gold:', c.data.get('gold'), 'level:', c.data.get('level'))

    elif cmd == 'raw':
        # generic: live_run.py raw <endpoint> <json_body> <savename>
        ep = sys.argv[2]; body = json.loads(sys.argv[3]) if len(sys.argv) > 4 and sys.argv[3] else {}
        save = sys.argv[4] if len(sys.argv) > 4 else None
        r = call(c, ep, body, tag=ep, save=save)
        print(json.dumps(r, ensure_ascii=False)[:3000])
