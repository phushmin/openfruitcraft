#!/usr/bin/env python3
"""Session 2 live sequence: load -> 3 quests -> 1 pack buy -> ranking/tribe -> final load.
Self-throttled (>=6s between requests), 403 -> 120s wait -> 1 retry.
"""
import json, sys, time, os
sys.path.insert(0, '/home/fazel/Documents/fruitcraft_hack')
import fruitcraft_api
from fruitcraft_api import load_base_defs

BASE = '/home/fazel/Documents/fruitcraft_hack'
LOG = os.path.join(BASE, 'live_requests.jsonl')
dev = json.load(open(os.path.join(BASE, 'research_device.json')))
c = fruitcraft_api.FruitcraftClient(udid=dev['udid'], save_path=os.path.join(BASE, 'live_session.json'))
base_cards = load_base_defs(os.path.join(BASE, 'server', 'data', 'cards.json'))

def log(entry):
    with open(LOG, 'a') as f:
        f.write(json.dumps(entry, ensure_ascii=False) + '\n')

_last = [0]
def call(ep, body=None, save=None):
    wait = _last[0] + 6 - time.time()
    if wait > 0:
        time.sleep(wait)
    resp = None
    for attempt in range(2):
        try:
            resp = c.request(ep, body or {})
            break
        except Exception as e:
            log({'ts': time.time(), 'endpoint': ep, 'error': str(e)[:120], 'attempt': attempt})
            if attempt == 0:
                time.sleep(120)
    _last[0] = time.time()
    if resp is None:
        print(ep, '-> FAILED (network/403)')
        return None
    log({'ts': time.time(), 'endpoint': ep, 'body': body, 'status': resp.get('status'),
         'resp_head': json.dumps(resp, ensure_ascii=False)[:500]})
    if save:
        with open(os.path.join(BASE, 'live', save), 'w') as f:
            json.dump(resp, f, ensure_ascii=False, indent=1)
    return resp

def summary(d):
    return {'id': d.get('id'), 'name': d.get('name'), 'level': d.get('level'), 'gold': d.get('gold'),
            'xp': d.get('xp'), 'cards': len(d.get('cards', [])), 'tribe_id': (d.get('tribe') or {}).get('id'),
            'total_quests': d.get('total_quests'), 'total_battles': d.get('total_battles'), 'q': d.get('q')}

# 1. load
r = c.load_player(restore_key=dev['restore_key'])
log({'ts': time.time(), 'endpoint': 'player/load(restore)', 'status': r.get('status')})
if not r.get('status'):
    print('LOAD FAILED:', json.dumps(r)[:200]); sys.exit(1)
d = r['data']; c.session_q = d.get('q')
print('STATE:', json.dumps(summary(d)))
with open(os.path.join(BASE, 'live', 'load_s2.json'), 'w') as f:
    json.dump(r, f, ensure_ascii=False, indent=1)

now = time.time()
ready = [x for x in d['cards'] if x['last_used_at'] + base_cards[str(x['base_card_id'])]['cooldown'] + 2 <= now]
ready.sort(key=lambda x: -x['power'])
print('ready cards:', len(ready))

# 2. up to 3 quest battles
full_quest_resp = None
for i in range(3):
    if not ready:
        break
    five = [x['id'] for x in ready[:5]]
    r = call('battle/quest', {'cards': json.dumps(five), 'q': c.q_check()}, save=f'quest_s2_{i}.json')
    if r is None:
        break
    if not r.get('status'):
        print(f'quest{i} error:', json.dumps(r.get('data'))[:150])
        break
    qd = r['data']
    c.session_q = qd.get('q', c.session_q)
    if full_quest_resp is None:
        full_quest_resp = r
    print(f'quest{i}:', json.dumps({k: qd.get(k) for k in
        ('outcome', 'gold_added', 'levelup_gold_added', 'xp_added', 'level', 'boss_mode', 'gift_card', 'total_quests', 'tribe_gold')}))
    used = set(five)
    for x in d['cards']:
        if x['id'] in used:
            x['last_used_at'] = int(time.time())
    ready = [x for x in ready if x['id'] not in used]
    d['gold'] = qd.get('gold', d.get('gold'))
    d['level'] = qd.get('level', d.get('level'))
    if i < 2:
        time.sleep(50)  # wait out the 45s cooldown of the strong cards

# 3. buy ONE pack if affordable (Brown pack type=1, 600G — always gives 2 lvl-1 cards)
gold = c.data['gold'] if c.data else d['gold']
print('gold before pack:', gold)
if gold >= 600:
    r = call('store/buycardpack', {'type': 1}, save='buypack_s2.json')
    if r and r.get('status'):
        got = r['data'].get('cards', [])
        print('PACK RESULT:', json.dumps([{**x, 'name': base_cards[str(x['base_card_id'])]['name'],
              'rarity': base_cards[str(x['base_card_id'])]['rarity'],
              'lvl': base_cards[str(x['base_card_id'])]['name'].split()[-1]} for x in got], ensure_ascii=False))
        print('gold after:', r['data'].get('gold'))
        c.data and c.data.__setitem__('gold', r['data'].get('gold'))
else:
    print('gold < 600, skip pack')

# 4. ranking/tribe (global + recommended already captured in session 1)
r = call('ranking/tribe', {}, save='ranking_tribe.json')
if r is not None:
    tribes = (r.get('data') or {}).get('top_tribes') or (r.get('data') or {}).get('tribes') or []
    print('ranking/tribe:', r.get('status'), 'entries:', len(tribes) if isinstance(tribes, list) else tribes)

# 5. final load for end state
r = call('player/load', {'restore_key': dev['restore_key']}, save='load_s2_final.json')
if r and r.get('status'):
    d = r['data']; c.session_q = d.get('q')
    print('FINAL:', json.dumps(summary(d)))
    json.dump({'udid': dev['udid'], 'player_id': d['id'], 'restore_key': d.get('restore_key'),
               'q': d.get('q')}, open(os.path.join(BASE, 'research_device.json'), 'w'), indent=1)
