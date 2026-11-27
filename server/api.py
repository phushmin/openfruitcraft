#!/usr/bin/env python3
"""Fruitcraft private server — full API implementation (Flask + SQLite).

Protocol: POST <endpoint>  body: edata=<urlencoded base64(xor(json))>&version=2
Response: base64(xor(json))  where json = {"status": bool, "data": {...}}
Auth: FRUITPASSPORT cookie (session), set by player/load.
"""
import base64
import hashlib
import json
import os
import random
import re
import secrets
import time
import urllib.parse

from flask import Flask, Response, request, send_file

import db as dbm
from db import q, execute, jget
import gamedata as G
import packs
from codec import xor_encrypt, xor_decrypt
from chat import HUB
from requestlog import install_logging

app = Flask(__name__)
install_logging(app)

PNG_1PX = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGBgAAAABQAB'
    'h6FO1AAAAABJRU5ErkJggg==')

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def ok(data=None, **kw):
    body = {"status": True, "data": (data if data is not None else {})}
    if kw:
        body["data"].update(kw)
    return xor_encrypt(json.dumps(body, ensure_ascii=False, separators=(',', ':')))


def plain(data):
    """plain JSON response (no xor) — for GET module downloads (TDDataCache)."""
    return Response(json.dumps(data, ensure_ascii=False),
                    content_type='application/json; charset=utf-8')


def err(code, message=None, arguments=None):
    return xor_encrypt(json.dumps(
        {"status": False,
         "data": {"code": code, "arguments": arguments or []}},
        separators=(',', ':')))


def parse_body():
    """parse edata form body -> dict"""
    raw = request.get_data(as_text=True) or ''
    if 'edata=' in raw:
        fields = urllib.parse.parse_qs(raw)
        edata = (fields.get('edata') or [''])[0]
        version = (fields.get('version') or ['1'])[0]
        try:
            text = xor_decrypt(edata)
            body = json.loads(text)
        except Exception:
            body = {}
        return body, version
    # plain json fallback
    try:
        return json.loads(raw), '1'
    except Exception:
        return {}, '1'


def respond(payload_str, set_cookie=None):
    resp = Response(payload_str, content_type='text/plain; charset=utf-8')
    if set_cookie:
        resp.set_cookie('FRUITPASSPORT', set_cookie, path='/', httponly=False)
    return resp


def current_player():
    cookie = request.cookies.get('FRUITPASSPORT', '')
    if not cookie:
        return None
    row = q('SELECT player_id FROM sessions WHERE cookie=?', (cookie,), one=True)
    if not row:
        return None
    p = q('SELECT * FROM players WHERE id=?', (row['player_id'],), one=True)
    # admin panel block enforcement: blocked players get "access denied" (101/116)
    if p and p.get('blocked'):
        return None
    return p


def player_cards(player_id, slot=None):
    if slot:
        return q('SELECT * FROM cards WHERE player_id=? AND slot=?', (player_id, slot))
    return q('SELECT * FROM cards WHERE player_id=?', (player_id,))


def card_dict(c):
    return {"id": c['id'], "last_used_at": c['last_used_at'], "power": c['power'],
            "base_card_id": c['base_card_id'], "player_id": c['player_id']}


def update_player(player_id, **fields):
    if not fields:
        return
    sets = ', '.join(f'{k}=?' for k in fields)
    execute(f'UPDATE players SET {sets} WHERE id=?', (*fields.values(), player_id))


def save_cards_from_payload(player_id, cards):
    """replace owned card rows from a list of card dicts (client-side sync)."""
    for c in cards or []:
        execute('UPDATE cards SET power=?, last_used_at=? WHERE id=? AND player_id=?',
                (c.get('power', 0), c.get('last_used_at', 0), c.get('id'), player_id))


def new_restore_key():
    words = ['position', 'green', 'present', 'sunny', 'apple', 'storm', 'river',
             'golden', 'silver', 'quiet', 'happy', 'lucky', 'brave', 'clever']
    return f"{random.choice(words)}{random.randint(10,99)}{random.choice(words)}{random.randint(10,99)}"


def ensure_tribe_dict(tribe_id):
    if not tribe_id:
        return None
    t = q('SELECT * FROM tribes WHERE id=?', (tribe_id,), one=True)
    if not t:
        return None
    member_count = q('SELECT COUNT(*) AS n FROM players WHERE tribe_id=?', (tribe_id,), one=True)['n']
    rank = q('SELECT COUNT(*)+1 AS r FROM tribes WHERE gold > ?', (t['gold'],), one=True)['r']
    weekly_rank = q('SELECT COUNT(*)+1 AS r FROM tribes WHERE weekly_score > ?',
                    (t.get('weekly_score', 0) or 0,), one=True)['r']
    # client (Models.Tribe createTribe) REQUIRES: id, name, description,
    # gold, rank, score, donates_number, status
    return {"id": t['id'], "name": t['name'], "description": t['description'],
            "chief_id": t['chief_id'], "gold": t['gold'], "status": int(t['status'] or 1),
            "rank": rank, "score": t.get('score', 0) or 0, "member_count": member_count,
            "members": member_count, "weekly_score": t.get('weekly_score', 0) or 0,
            "weekly_rank": weekly_rank,
            "donates_number": t['gold'] // 1000,
            "defense_building_level": t['defense_level'], "offense_building_level": t['offense_level'],
            "cooldown_building_level": t['cooldown_level'], "evolution_building_level": t['evolution_level'],
            "bank_building_level": t['bank_level'],
            "mainhall_building_level": t.get('mainhall_level', 0) or 0,
            "mine_building_level": t.get('mine_level', 0) or 0,
            "total_member_gold": 0}


def progress_bundle(p):
    """Ladder campaign state — the client's ladder UI (بسته‌های ترقی) reads
    progress_bundle.{start_time,finish_time,min_level,max_level,step,data}
    with data items {purchase_type,package_type,gold_amount,nectar_amount,
    fill_potion,boost_pack_type,card_info,gold_pack_info,discount_ratio}."""
    step = int(p.get('ladder_step', 0) or 0)
    now = G.now()
    data = {}
    for i in range(1, 11):
        data[str(i)] = {
            "purchase_type": "free", "package_type": (i - 1) % 3,
            "description": f"Ladder reward step {i}",
            "gold_amount": 2000 * i,
            "nectar_amount": (10 * i) if i % 2 == 0 else 0,
            "fill_potion": False, "boost_pack_type": None,
            "card_info": [], "discount_ratio": 0,
        }
    return {"start_time": now - 86400 * 3, "finish_time": now + 86400 * 4,
            "min_level": 1, "max_level": 999, "step": step, "data": data}


def achievements_blob(player):
    """client does: json.decode(base64.decode(achievements_blob)) — so base64-encode the json."""
    try:
        data = json.loads(player.get('achievements') or '{}')
    except Exception:
        data = {}
    payload = {"version": data.get('version', 1), "updateTime": data.get('updateTime', G.now()),
               "achievements": data.get('achievements', {})}
    import base64 as _b64
    return _b64.b64encode(json.dumps(payload).encode()).decode()


def full_player_state(p, client_version='1.0'):
    """the full player/load data payload (mirrors live-server field set)."""
    pid = p['id']
    cards_rows = player_cards(pid)
    cards = [card_dict(c) for c in cards_rows]
    collection = sorted({c['base_card_id'] for c in cards_rows})
    now = G.now()
    gold_allowed = now - (p.get('gold_collection_at') or 0) >= 3 * 3600
    gold_amount = gold_building_extraction(p)
    rank = q('SELECT COUNT(*)+1 AS r FROM players WHERE xp > ?', (p['xp'],), one=True)['r']
    level = p['level']
    return {
        "id": pid, "name": p['name'], "realname": p.get('realname') or '',
        "gold": p['gold'], "nectar": p.get('nectar', 180), "vc": 0,
        "xp": p['xp'], "level": level, "more_xp": True,
        "rank": rank, "weekly_score": p.get('weekly_score', 0),
        "league_id": p.get('league_id', 0), "league_rank": p.get('league_rank', 0),
        "prev_league_id": 0, "prev_league_rank": 0,
        "league_remaining_time": 86400 * 3,
        "avatar_id": p.get('avatar_id', 1),
        "avatars": [str(a) for a in (jget(p, 'avatars', []) or ['1', '2', '3'])],
        "owned_avatars": [str(a) for a in (jget(p, 'avatars', []) or ['1', '2', '3'])],
        "avatar_slots": 0,
        "mood_id": p.get('mood_id', 0), "gender": p.get('gender', 0),
        "birth_year": p.get('birth_year', 0), "phone": p.get('phone') or '',
        "has_email": bool(p.get('email')), "address": p.get('address') or '',
        "cards": cards, "collection": collection,
        "cards_view": len(cards), "new_messages": 0,
        "hero_id": p.get('hero_id', 0), "hero_id_set": None, "base_hero_id": None,
        "heroitems": [],
        "medals": [],
        "daily_reward": {"next_reward_at": (p.get('wheel_at') or 0) + 86400},
        "gold_building_assigned_cards": jget(p, 'gold_building_cards', []) or [],
        "offense_building_assigned_cards": jget(p, 'offense_building_cards', []) or [],
        "defense_building_assigned_cards": jget(p, 'defense_building_cards', []) or [],
        "auction_building_assigned_cards": jget(p, 'auction_building_cards', []) or [],
        "gold_building_level": p.get('gold_building_level', 0),
        "bank_building_level": p.get('bank_building_level', 0),
        "bank_account_balance": p.get('bank_balance', 0),
        "gold_collection_allowed": gold_allowed,
        "gold_collection_allowed_at": (p.get('gold_collection_at') or 0) + 3 * 3600,
        "gold_collection_extraction": gold_amount,
        "rolling_gold": True,
        "last_gold_collect_at": p.get('gold_collection_at') or 0,
        "potion_number": p.get('potion_number', 3), "potion_price": 500, "nectar_price": 500,
        "cooldowns_bought_today": p.get('cooldowns_bought_today', 0),
        "total_quests": p.get('total_quests', 0), "total_battles": p.get('total_battles', 0),
        "won_battle_num": p.get('won_battle_num', 0), "lost_battle_num": p.get('lost_battle_num', 0),
        "tribe": ensure_tribe_dict(p.get('tribe_id')),
        "tribe_permission": 1 if not p.get('tribe_id') else (7 if p.get('tribe_role') == 'chief' else (5 if p.get('tribe_role') == 'coach' else 3)),
        "medals": {}, "daily_reward": jget(p, 'daily_reward', []) or [],
        "wheel_of_fortune": now >= (p.get('wheel_at') or 0),
        "wheel_of_fortune_opens_in": (p.get('wheel_at') or 0),
        "can_watch_advertisment": now >= (p.get('ad_at') or 0),
        "advertisment_provider": 1,
        "advertisment_providers_random": [1],
        "advertisment_providers_waterfall": [5, 3],
        "bundles": [], "sale_info": [], "gateway": "market",
        "achievements_blob": achievements_blob(p),
        "achievements": [],
        "available_combo_id_set": [], "ab_tests": [],
        "modules_version": {
            "Constants": "146", "TutorialData": 1, "TutorialLanguage_en": 1,
            "TutorialLanguage_fa": 1, "CardComboData": 1, "CardComboLanguage_en": 1,
            "CardComboLanguage_fa": 1, "BaseHeroItems": 2, "BaseHeroItemsLanguage_en": 2,
            "BaseHeroItemsLanguage_fa": 2, "BaseFruitLanguage_fa": 5,
            "BaseFruitLanguage_en": 5},
        "latest_constants_version": "146",
        "latest_app_version": client_version, "latest_app_version_for_notice": client_version,
        "emergency_message": "", "update_message": "",
        "needs_captcha": False,
        "now": now, "updated_at": now, "last_load_at": now,
        "q": p.get('q', 0), "restore_key": p['restore_key'], "invite_key": p.get('invite_key') or '',
        "is_existing_player": True, "is_name_temp": p['name'].startswith('NEWBIE-'),
        "tutorial_id": p.get('tutorial_id', 0), "tutorial_index": p.get('tutorial_index', 1),
        "send_all_tutorial_steps": True,
        "better_quest_map": True, "better_battle_outcome_navigation": True,
        "better_card_graphic": False, "better_choose_deck": False,
        "better_enhance_tutorial": True, "better_gold_pack_multiplier": False,
        "better_gold_pack_ratio": True, "better_gold_pack_ratio_on_price": False,
        "better_league_tutorial": True, "better_mine_building_status": False,
        "better_quest_tutorial": False, "better_restore_button_label": False,
        "better_tutorial_background": True, "better_tutorial_steps": True,
        "better_vitrin_promotion": True, "retouched_tutorial": False,
        "unified_gold_icon": True, "hero_tutorial_at_first": False,
        "hero_tutorial_at_first_and_selected": False,
        "hero_tutorial_at_first_and_selected_and_animated": False,
        "hero_tutorial_at_level_four": True, "hero_tutorial_at_second_quest": False,
        "coach_test": False, "coaching": {"trained_players": 0}, "coach_info": [],
        "can_use_vitrin": False, "fall_background": False, "is_mine_building_limited": True,
        "def_power": G.deck_power(pid, dbm.db()),
        "activity_status": 3,
        "purchase_deposits_to_bank": False,
        "firstChatId": 0, "mobile_number_verified": True,
        "trainer": None, "hero_max_rarity": 0,
        "bonus_remaining_time": 0, "progress_bundle": progress_bundle(p),
        "durable_buildings_name": True,
        "show_task_until_levelup": True,
    }


def gold_building_extraction(p):
    cards = jget(p, 'gold_building_cards', []) or []
    if not cards:
        return 0
    rate = 10 + p.get('gold_building_level', 0) * 5
    return rate * len(cards)


# ---------------------------------------------------------------------------
# player/load — auth & registration
# ---------------------------------------------------------------------------

@app.route('/player/load', methods=['POST'])
def player_load():
    body, _v = parse_body()
    udid = str(body.get('udid') or '')
    restore_key = body.get('restore_key')
    name = body.get('name')
    client_version = str(body.get('game_version') or '1.0')
    now = G.now()
    if restore_key:
        p = q('SELECT * FROM players WHERE restore_key=?', (str(restore_key),), one=True)
        if not p:
            return respond(err(106))
    elif udid:
        p = q('SELECT * FROM players WHERE udid=?', (udid,), one=True)
        if p and name and not p['name'].startswith('NEWBIE-'):
            # explicit re-register creates a fresh player bound to this device
            p = None
    else:
        return respond(err(119))
    if p is not None and p.get('blocked'):
        # blocked by the admin panel — refuse login (client shows "account blocked")
        return respond(err(101))
    new_player = p is None
    if new_player:
        rkey = new_restore_key()
        while q('SELECT id FROM players WHERE restore_key=?', (rkey,), one=True):
            rkey = new_restore_key()
        uname = str(name) if name else None
        if not uname:
            base = f"NEWBIE-{secrets.token_hex(4).upper()}"
            uname = base
            while q('SELECT id FROM players WHERE name=?', (uname,), one=True):
                uname = f"NEWBIE-{secrets.token_hex(4).upper()}"
        pid = execute(
            'INSERT INTO players (udid, name, restore_key, invite_key, created_at, last_login) '
            'VALUES (?,?,?,?,?,?)',
            (udid or f"anon-{secrets.token_hex(8)}", uname, rkey,
             secrets.token_hex(8), now, now))
        # starter cards: 2 random NON-veteran cards with flat power 40 (matches live server)
        pool = [c for c in G.cards_by_rarity(1) if not c.get('veteran_level')]
        if not pool:
            pool = G.cards_by_rarity(1)
        for cdef in random.sample(pool, 2):
            execute('INSERT INTO cards (player_id, base_card_id, power) VALUES (?,?,?)',
                    (pid, cdef['id'], 40))
        p = q('SELECT * FROM players WHERE id=?', (pid,), one=True)
    else:
        update_player(p['id'], last_login=now)
        p = q('SELECT * FROM players WHERE id=?', (p['id'],), one=True)
    cookie = secrets.token_hex(16)
    execute('INSERT INTO sessions (cookie, player_id, created_at) VALUES (?,?,?)',
            (cookie, p['id'], now))
    data = full_player_state(p, client_version)
    return respond(ok(data), set_cookie=cookie)


# ---------------------------------------------------------------------------
# battle
# ---------------------------------------------------------------------------

def opponent_view(p):
    t = ensure_tribe_dict(p.get('tribe_id'))
    return {
        "id": p['id'], "name": p['name'], "rank": 0, "xp": p['xp'], "gold": p['gold'],
        "tribe_permission": 1, "level": p['level'], "def_power": G.deck_power(p['id'], dbm.db()),
        "status": 3, "league_id": p.get('league_id', 0), "league_rank": p.get('league_rank', 0),
        "avatar_id": p.get('avatar_id', 1), "power_ratio": 1,
        "tribe_name": t['name'] if t else None,
    }


@app.route('/battle/getopponents', methods=['POST'])
def battle_getopponents():
    me = current_player()
    if not me:
        return respond(err(116))
    rows = q('SELECT * FROM players WHERE id != ? ORDER BY RANDOM() LIMIT 50', (me['id'],))
    players = [opponent_view(r) for r in rows]
    if not players:
        # self-dummy so the list is never empty
        dummy = dict(me); dummy['id'] = -1; dummy['name'] = 'Training Dummy'
        players = [opponent_view(dummy)]
    return respond(ok({"players": players}))


def finish_battle_response(me, won, gold_added, xp_added, defender_cards=None, boss_mode=False):
    p = dict(me)
    lvl_gold = G.apply_xp(p, xp_added)
    gold = p['gold'] + gold_added + lvl_gold
    update_player(p['id'], gold=gold, xp=p['xp'], level=p['level'],
                  total_battles=p.get('total_battles', 0),
                  won_battle_num=p.get('won_battle_num', 0),
                  lost_battle_num=p.get('lost_battle_num', 0))
    if won:
        update_player(p['id'], won_battle_num=p.get('won_battle_num', 0) + 1)
    else:
        update_player(p['id'], lost_battle_num=p.get('lost_battle_num', 0) + 1)
    me_cards = player_cards(p['id'])
    rank = q('SELECT COUNT(*)+1 AS r FROM players WHERE xp > ?', (p['xp'],), one=True)['r']
    data = {
        "outcome": won, "won_by_chance": False, "boss_mode": boss_mode,
        "gold": gold, "gold_added": gold_added + lvl_gold,
        "levelup_gold_added": lvl_gold, "level": p['level'],
        "xp": p['xp'], "xp_added": xp_added, "rank": rank, "tribe_rank": None,
        "attack_cards": [card_dict(c) for c in me_cards],
        "opponent_cards": defender_cards or [],
        "tribe_gold": None, "gift_card": None, "q": p['q'],
        "total_battles": p.get('total_battles', 0),
        "needs_captcha": False, "league_rank": p.get('league_rank', 0),
        "league_id": p.get('league_id', 0),
        "attacker_combo_info": [], "defender_combo_info": {},
        "potion_number": p.get('potion_number', 3), "nectar": p.get('nectar', 180),
        "available_combo_id_set": [], "purchase_deposits_to_bank": None,
        "attacker_hero_benefits_info": [], "defender_hero_benefits_info": [],
        "attack_bonus_power": 0, "def_bonus_power": 0,
        "tutorial_required_cards": None,
    }
    update_player(p['id'], q=p['q'])
    return data


@app.route('/battle/battle', methods=['POST'])
def battle_battle():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    # q check (anti-replay): accept 'check' (md5 of q) or 'q'
    check = body.get('check') or body.get('q')
    if check is not None:
        expect = hashlib.md5(str(me['q']).encode()).hexdigest()
        if str(check) != expect and str(check) != str(me['q']):
            return respond(err(124))
    try:
        opponent_id = int(body.get('opponent_id'))
    except (TypeError, ValueError):
        return respond(err(119))
    if opponent_id == me['id']:
        return respond(err(121))
    defender = q('SELECT * FROM players WHERE id=?', (opponent_id,), one=True)
    if not defender:
        return respond(err(125))
    try:
        sent = json.loads(body.get('cards') or '[]')
    except Exception:
        return respond(err(118))
    my_cards = [c for c in player_cards(me['id']) if str(c['id']) in {str(x) for x in sent}]
    if not my_cards:
        return respond(err(103))
    now = G.now()
    for c in my_cards:
        execute('UPDATE cards SET last_used_at=? WHERE id=?', (now, c['id']))
    def_power = G.deck_power(defender['id'], dbm.db())
    def_cards = q('SELECT * FROM cards WHERE player_id=? ORDER BY power DESC LIMIT 3',
                  (defender['id'],))
    won, _chance = G.run_battle(me, my_cards, defender, def_power)
    if won:
        gold_added = G.battle_gold_steal(defender['gold'], defender['level'], me['level'])
        update_player(defender['id'], gold=max(0, defender['gold'] - gold_added))
    else:
        gold_added = -G.battle_gold_loss(me['gold'])
    execute('INSERT INTO battles (attacker_id, defender_id, outcome, gold_delta, created_at) '
            'VALUES (?,?,?,?,?)', (me['id'], defender['id'], int(won), gold_added, now))
    update_player(me['id'], total_battles=me.get('total_battles', 0) + 1, q=me.get('q', 0) + 1)
    me2 = q('SELECT * FROM players WHERE id=?', (me['id'],), one=True)
    data = finish_battle_response(me2, won, gold_added, xp_added=(3 if won else 1),
                                  defender_cards=[card_dict(c) for c in def_cards])
    # push notification to defender
    HUB.publish_to_player(defender['id'], {
        "push_message_type": "chat", "text": f"{me['name']} attacked you!",
        "sender": "System", "messageType": 2, "creationDate": now, "id": now,
        "timestamp": now})
    return respond(ok(data))


@app.route('/battle/quest', methods=['POST'])
def battle_quest():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    check = body.get('check') or body.get('q')
    if check is not None:
        expect = hashlib.md5(str(me['q']).encode()).hexdigest()
        if str(check) != expect and str(check) != str(me['q']):
            return respond(err(124))
    try:
        sent = json.loads(body.get('cards') or '[]')
    except Exception:
        return respond(err(118))
    my_cards = [c for c in player_cards(me['id']) if str(c['id']) in {str(x) for x in sent}]
    if not my_cards:
        return respond(err(103))
    now = G.now()
    for c in my_cards:
        execute('UPDATE cards SET last_used_at=? WHERE id=?', (now, c['id']))
    # quest boss power — mirrors the client's getQuestPower curve so the
    # server's `outcome` agrees with the client-side battle animation:
    # realPower = max(QUEST_DEFENCE_MIN, floor(NEW_QUEST_COEF * q^NEW_QUEST_EXPONENT))
    me_q = me.get('q', 0) or 0
    real_power = max(int(G.CONSTANTS.get('QUEST_DEFENCE_MIN', 40)),
                     int((G.CONSTANTS.get('NEW_QUEST_COEF', 0.4761)
                          * (me_q ** G.CONSTANTS.get('NEW_QUEST_EXPONENT', 1.0786))) // 1))
    boss_mode = (me_q % 10 == 9)   # every 10th quest is a boss (visual only)
    if boss_mode:
        real_power *= int(G.CONSTANTS.get('QUEST_BOSS_POWER_MULTIPLIER', 2))
    attack_power = sum(c['power'] for c in my_cards)
    won = attack_power >= real_power
    # gold per live curve: INITIAL_QUEST_GOLD_REWARD at first quest, then
    # QUEST_GOLD + level * QUEST_GOLD_LEVEL_MULTIPLIER; loss = INITIAL_QUEST_GOLD_LOSS
    if won:
        gold_added = (int(G.CONSTANTS.get('INITIAL_QUEST_GOLD_REWARD', 40)) if me_q < 2
                      else int(G.CONSTANTS.get('QUEST_GOLD', 120))
                      + me['level'] * int(G.CONSTANTS.get('QUEST_GOLD_LEVEL_MULTIPLIER', 2)))
    else:
        gold_added = -int(G.CONSTANTS.get('INITIAL_QUEST_GOLD_LOSS', 20))
    update_player(me['id'], total_quests=me.get('total_quests', 0) + 1,
                  total_battles=me.get('total_battles', 0) + 1, q=me.get('q', 0) + 1)
    if won:
        update_player(me['id'], won_battle_num=me.get('won_battle_num', 0) + 1)
    else:
        update_player(me['id'], lost_battle_num=me.get('lost_battle_num', 0) + 1)
    me2 = q('SELECT * FROM players WHERE id=?', (me['id'],), one=True)
    data = finish_battle_response(me2, won, gold_added,
                                  xp_added=(int(G.CONSTANTS.get('BATTLE_QUEST_MULTIPLIER', 6) // 3) if won else 1),
                                  boss_mode=boss_mode)
    data["tribe_gold"] = me2['tribe_id'] and 100 or None
    return respond(ok(data))


@app.route('/battle/scout', methods=['POST'])
def battle_scout():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    raw = body.get('player_id') or body.get('opponent_id') or body.get('id')
    try:
        opponent_id = int(raw)
    except (TypeError, ValueError):
        return respond(err(119))
    d = q('SELECT * FROM players WHERE id=?', (opponent_id,), one=True)
    if not d:
        return respond(err(125))
    # live response: the opponent's defense deck as a plain list of cards
    cards = q('SELECT * FROM cards WHERE player_id=? AND slot="defense" ORDER BY power DESC LIMIT 5', (d['id'],))
    if not cards:
        cards = q('SELECT * FROM cards WHERE player_id=? ORDER BY power DESC LIMIT 5', (d['id'],))
    return respond(ok([card_dict(c) for c in cards]))


# ---------------------------------------------------------------------------
# cards
# ---------------------------------------------------------------------------

BUILDING_SLOT = {1001: 'gold', 1002: 'offense', 1003: 'defense', 1004: 'defense', 1007: 'defense'}
BUILDING_FIELD = {'gold': 'gold_building_cards', 'offense': 'offense_building_cards',
                  'defense': 'defense_building_cards'}


@app.route('/cards/assign', methods=['POST'])
def cards_assign():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    btype = int(body.get('type') or 0)
    try:
        card_ids = json.loads(body.get('cards') or '[]')
    except Exception:
        return respond(err(118))
    slot = BUILDING_SLOT.get(btype)
    if not slot:
        return respond(err(134))
    field = BUILDING_FIELD[slot]
    owned = {str(c['id']) for c in player_cards(me['id'])}
    card_ids = [c for c in card_ids if str(c) in owned]
    # free previously assigned
    execute('UPDATE cards SET slot="" WHERE player_id=? AND slot=?', (me['id'], slot))
    for cid in card_ids:
        execute('UPDATE cards SET slot=? WHERE id=? AND player_id=?', (slot, cid, me['id']))
    update_player(me['id'], **{field: json.dumps(card_ids)})
    return respond(ok({"assigned": card_ids, "slot": slot}))


@app.route('/cards/collectgold', methods=['POST'])
def cards_collectgold():
    me = current_player()
    if not me:
        return respond(err(116))
    now = G.now()
    amount = gold_building_extraction(me)
    gold = me['gold'] + amount
    update_player(me['id'], gold=gold, gold_collection_at=now)
    return respond(ok({"player_gold": gold, "collected_gold": amount,
                       "last_gold_collect_at": now, "gold_collection_allowed": False,
                       "gold_collection_allowed_at": now + 3 * 3600,
                       "gold_collection_extraction": 0}))


@app.route('/cards/cooloff', methods=['POST'])
def cards_cooloff():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    try:
        cid = int(body.get('card_id'))
    except (TypeError, ValueError):
        return respond(err(102))
    card = q('SELECT * FROM cards WHERE id=? AND player_id=?', (cid, me['id']), one=True)
    if not card:
        return respond(err(102))
    cdef = G.base_card(card['base_card_id'])
    # cost formula matching the client exactly:
    # ceil(cooldownRemaining * (cooldownsBoughtToday+1) * Card_CooldownIncreaseModifier(0.2))
    cd_total = cdef.get('cooldown', 60)
    remaining = max(0, card['last_used_at'] + cd_total - G.now())
    bought = me.get('cooldowns_bought_today', 0)
    import math as _m
    cost = int(_m.ceil(remaining * (bought + 1) * 0.2))
    cost = min(cost, me['gold'])
    if me['gold'] < cost:
        return respond(err(200))
    execute('UPDATE cards SET last_used_at=0 WHERE id=?', (cid,))
    bought += 1
    update_player(me['id'], gold=me['gold'] - cost, cooldowns_bought_today=bought)
    return respond(ok({"gold": me['gold'] - cost, "card_id": cid, "gold_cost": cost,
                       "cooldowns_bought_today": bought}))


@app.route('/cards/enhance', methods=['POST'])
def cards_enhance():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    try:
        cid = int(body.get('card_id'))
        sacr = json.loads(body.get('sacrifices') or '[]')
    except Exception:
        return respond(err(118))
    card = q('SELECT * FROM cards WHERE id=? AND player_id=?', (cid, me['id']), one=True)
    if not card:
        return respond(err(102))
    mats = []
    for s in sacr:
        m = q('SELECT * FROM cards WHERE id=? AND player_id=?', (s, me['id']), one=True)
        if m and m['base_card_id'] == card['base_card_id'] and m['id'] != card['id']:
            mats.append(m)
    if not mats:
        return respond(err(105))
    cdef = G.base_card(card['base_card_id'])
    gain = sum(m['power'] // 4 + 2 for m in mats)
    new_power = min(card['power'] + gain, cdef.get('powerLimit', card['power'] + 1000))
    # cost per client formula: powerRatio(230) * power^0.002 * enhancementModifier(0.1) each
    import math as _m
    per = 230 * (card['power'] ** 0.002) * 0.1
    gold_cost = int(_m.ceil(per)) * len(mats)
    if me['gold'] < gold_cost:
        return respond(err(201))
    for m in mats:
        execute('DELETE FROM cards WHERE id=?', (m['id'],))
    execute('UPDATE cards SET power=? WHERE id=?', (new_power, cid))
    update_player(me['id'], gold=me['gold'] - gold_cost)
    # client: mainPlayer.cards[id].power = data.card (number!) + data.gold
    return respond(ok({"gold": me['gold'] - gold_cost, "card": new_power}))


@app.route('/cards/nectarify', methods=['POST'])
def cards_nectarify():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    try:
        cid = int(body.get('card_id'))
    except (TypeError, ValueError):
        return respond(err(102))
    card = q('SELECT * FROM cards WHERE id=? AND player_id=?', (cid, me['id']), one=True)
    if not card:
        return respond(err(102))
    cdef = G.base_card(card['base_card_id'])
    nectar_cost = 20
    if me.get('nectar', 0) < nectar_cost:
        return respond(err(202))
    new_power = min(card['power'] + 25, cdef.get('powerLimit', 9999))
    execute('UPDATE cards SET power=? WHERE id=?', (new_power, cid))
    update_player(me['id'], nectar=me['nectar'] - nectar_cost)
    # client: data.nectar + data.card = new power (number)
    return respond(ok({"nectar": me['nectar'] - nectar_cost, "card": new_power}))


@app.route('/cards/evolve', methods=['POST'])
def cards_evolve():
    """جهش کارت: client posts {"sacrifices": "[id1,id2]"} (the card to evolve
    and its same-base partner) — no card_id field; response data.card = evolved."""
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    try:
        ids = body.get('sacrifices')
        if isinstance(ids, str):
            ids = json.loads(ids or '[]')
        ids = [int(x) for x in (ids or [])][:2]
    except Exception:
        return respond(err(118))
    if len(ids) < 2:
        return respond(err(133))
    rows = [q('SELECT * FROM cards WHERE id=? AND player_id=?', (cid, me['id']), one=True)
            for cid in ids]
    if not all(rows):
        return respond(err(102))
    card, partner = rows[0], rows[1]
    cdef = G.base_card(card['base_card_id'])
    rarity = cdef.get('rarity', 1)
    if rarity >= G.RARITY_LIMIT:
        return respond(err(131))
    if partner['base_card_id'] != card['base_card_id']:
        return respond(err(133))
    # evolved version: same fruit, next rarity
    fruit = cdef.get('fruitId')
    candidates = [c for c in G.CARDS.values()
                  if c.get('fruitId') == fruit and c.get('rarity') == rarity + 1]
    if not candidates:
        return respond(err(132))
    best_power = max(card['power'], partner['power'])
    target = min(candidates, key=lambda c: abs(c['power'] - best_power))
    gold_cost = 500 * rarity
    if me['gold'] < gold_cost:
        return respond(err(183, arguments=[gold_cost - me['gold']]))
    execute('DELETE FROM cards WHERE id IN (?,?)', (card['id'], partner['id']))
    new_id = execute('INSERT INTO cards (player_id, base_card_id, power) VALUES (?,?,?)',
                     (me['id'], target['id'], target['power']))
    update_player(me['id'], gold=me['gold'] - gold_cost)
    newc = q('SELECT * FROM cards WHERE id=?', (new_id,), one=True)
    return respond(ok({"card": card_dict(newc), "cards": [card_dict(newc)],
                       "gold": me['gold'] - gold_cost,
                       "base_card_id": target['id']}))


@app.route('/cards/potionize', methods=['POST'])
def cards_potionize():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    try:
        cid = int(body.get('card_id'))
    except (TypeError, ValueError):
        return respond(err(102))
    card = q('SELECT * FROM cards WHERE id=? AND player_id=?', (cid, me['id']), one=True)
    if not card:
        return respond(err(102))
    if me.get('potion_number', 0) < 1:
        return respond(err(203))
    execute('UPDATE cards SET power=power*2 WHERE id=?', (cid,))
    update_player(me['id'], potion_number=me['potion_number'] - 1)
    me2 = q('SELECT * FROM players WHERE id=?', (me['id'],), one=True)
    updated = q('SELECT * FROM cards WHERE id=?', (cid,), one=True)
    # client: data.nectar + data.player_potion + data.gold
    return respond(ok({"card": card_dict(updated),
                       "nectar": me2.get('nectar', 0) or 0,
                       "player_potion": me2.get('potion_number', 0) or 0,
                       "gold": me2['gold']}))


@app.route('/cards/collection', methods=['POST'])
def cards_collection():
    me = current_player()
    if not me:
        return respond(err(116))
    cards = player_cards(me['id'])
    return respond(ok({"cards": [card_dict(c) for c in cards],
                       "collection": sorted({c['base_card_id'] for c in cards})}))


@app.route('/cards/equipheroitems', methods=['POST'])
def cards_equipheroitems():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    hero_id = int(body.get('default_hero_id') or 0)
    update_player(me['id'], hero_id=hero_id)
    return respond(ok({"hero_id": hero_id}))


@app.route('/cards/cardsjsonexport', methods=['GET', 'POST'])
def cards_jsonexport():
    # GET: the client does json.decode(resp).data  → must be WRAPPED
    if request.method == 'GET':
        return plain({"status": True, "data": G.CARDS})
    return respond(ok(G.CARDS))


@app.route('/cards/fruitsjsonexport', methods=['GET', 'POST'])
def fruits_jsonexport():
    if request.method == 'GET':
        return plain(G.FRUITS)
    return respond(ok(G.FRUITS))


@app.route('/cards/heroitemsjsonexport', methods=['GET', 'POST'])
def heroitems_jsonexport():
    data = _load_raw('heroitems.json')
    if request.method == 'GET':
        return plain(data)
    return respond(ok(data))


@app.route('/metadata/TutorialData.json', methods=['GET'])
def metadata_tutorial():
    return plain(_load_raw('tutorial.json'))


@app.route('/metadata/CardComboData.json', methods=['GET'])
def metadata_combos():
    return plain(_load_raw('combos.json'))


@app.route('/i18n/<lang>/<name>.json', methods=['GET'])
def i18n_files(lang, name):
    mapping = {
        ('fa-IR', 'Tutorial'): 'lang_tut_fa.json',
        ('en-US', 'Tutorial'): 'lang_tut_en.json',
        ('fa-IR', 'CardComboLanguage'): 'lang_combo_fa.json',
        ('en-US', 'CardComboLanguage'): 'lang_combo_en.json',
        ('fa-IR', 'BaseFruitLanguage'): 'lang_fruit_fa.json',
        ('en-US', 'BaseFruitLanguage'): 'lang_fruit_en.json',
        ('fa-IR', 'BaseHeroItemsLanguage'): 'lang_hero_fa.json',
        ('en-US', 'BaseHeroItemsLanguage'): 'lang_hero_en.json',
    }
    fname = mapping.get((lang, name))
    if fname:
        return plain(_load_raw(fname))
    return plain({})


def _load_raw(fname):
    """load a data file preserving its original form (raw text ok for client)."""
    import os as _os
    path = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), 'data', fname)
    try:
        return json.load(open(path, encoding='utf-8'))
    except Exception:
        try:
            return open(path, 'rb').read().decode('utf-8')
        except Exception:
            return {}


@app.route('/error/messages', methods=['POST'])
def error_messages():
    body, _ = parse_body()
    lang = str(body.get('lang_id') or 'en')
    table = G.ERROR_MESSAGES.get(lang) or G.ERROR_MESSAGES.get('en') or {"100": "Error"}
    return respond(ok(table))


# ---------------------------------------------------------------------------
# store
# ---------------------------------------------------------------------------

@app.route('/store/getshopitems', methods=['POST'])
def store_getshopitems():
    # live response shape: {status, data:{<id>: IAP product}, metadata}
    # metadata.ask_for_phonenumber=false disables the client's phone-number
    # dialogs for web payments (private server needs none).
    body = {"status": True, "data": G.SHOP,
            "metadata": {"ask_for_phonenumber": False}}
    return respond(xor_encrypt(json.dumps(body, ensure_ascii=False,
                                         separators=(',', ':'))))


@app.route('/store/buycardpack', methods=['POST'])
def store_buycardpack():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    try:
        ptype = int(body.get('type'))
    except (TypeError, ValueError):
        return respond(err(171))
    spec = G.PACK_SPECS.get(ptype) if hasattr(G, 'PACK_SPECS') else None
    opened = packs.open_pack(ptype)
    if not opened:
        return respond(err(171))
    price, min_level, label, picks = opened
    if me['level'] < min_level:
        return respond(err(100, f'{label} requires level {min_level}'))
    if me['gold'] < price:
        missing = price - me['gold']
        return respond(err(183, arguments=[missing]))
    new_cards = []
    for cdef in picks:
        cid = execute('INSERT INTO cards (player_id, base_card_id, power) VALUES (?,?,?)',
                      (me['id'], cdef['id'], cdef['power']))
        new_cards.append({"id": cid, "last_used_at": 0, "power": cdef['power'],
                          "base_card_id": cdef['id'], "player_id": me['id']})
    update_player(me['id'], gold=me['gold'] - price)
    return respond(ok({"cards": new_cards, "gold": me['gold'] - price,
                       "nectar": me.get('nectar', 180)}))


@app.route('/store/buygoldpack', methods=['POST'])
def store_buygoldpack():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    try:
        sid = int(body.get('id') or body.get('type'))
    except (TypeError, ValueError):
        return respond(err(170))
    item = (G.SHOP if isinstance(G.SHOP, dict) else {}).get(str(sid))
    if not item or not item.get('gold_amount'):
        return respond(err(170))
    # private server: IAP bypassed — grant gold against VC balance (free)
    gold = me['gold'] + item['gold_amount']
    update_player(me['id'], gold=gold)
    return respond(ok({"gold": gold, "gold_added": item['gold_amount'], "vc": 0,
                       "status": True}))


@app.route('/store/buyboostpack', methods=['POST'])
def store_buyboostpack():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    now = G.now()
    update_player(me['id'], ad_at=now)
    return respond(ok({"pwboost_created_at": now, "xpboost_created_at": now,
                       "multiplier": 2}))


@app.route('/store/buyavatarpack', methods=['POST'])
def store_buyavatarpack():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    avatar_id = int(body.get('avatar_id') or 1)
    owned = jget(me, 'avatars', []) or [1]
    if avatar_id not in owned:
        owned.append(avatar_id)
    update_player(me['id'], avatars=json.dumps(owned), avatar_id=avatar_id)
    return respond(ok({"owned_avatars": owned, "avatar_id": avatar_id}))


@app.route('/store/buyheroitem', methods=['POST'])
def store_buyheroitem():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    try:
        hid = int(body.get('id') or body.get('item_id'))
    except (TypeError, ValueError):
        return respond(err(170))
    item = next((h for h in G.HEROITEMS if h.get('id') == hid), None)
    if not item:
        return respond(err(113))
    cost = item.get('cost', 100)
    if me['gold'] < cost:
        return respond(err(201))
    update_player(me['id'], gold=me['gold'] - cost)
    return respond(ok({"gold": me['gold'] - cost, "hero_item": item,
                       "items": {"items": [item]}, "status": True}))


@app.route('/store/checksubscription', methods=['POST'])
def store_checksubscription():
    return respond(ok({"is_subscribed": False, "remaining": 0}))


@app.route('/store/cancelsubscription', methods=['POST'])
def store_cancelsubscription():
    return respond(ok({"cancelled": True}))


@app.route('/store/buyprogressbundle', methods=['POST'])
def store_buyprogressbundle():
    """Ladder 'progress bundle' purchase / free ladder package claim.
    The client's sendReceipt handler (Utils.SKComponents) reads data.gold,
    data.nectar, data.cards, data.price, data.fill_potion, data.bank_account_balance;
    LadderDetailsView then shows data.cards in the pack-opening animation —
    a missing `cards` list crashes the client."""
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    step = int(me.get('ladder_step', 0) or 0) + 1
    # rewards scale with ladder step: 2 strong cards + gold bonus
    pool = [c for c in G.CARDS.values()
            if not c.get('veteran_level') and 3 <= packs.card_level(c) <= 5]
    picks = random.sample(pool, min(2, len(pool))) if pool else []
    new_cards = []
    for cdef in picks:
        cid = execute('INSERT INTO cards (player_id, base_card_id, power) VALUES (?,?,?)',
                      (me['id'], cdef['id'], cdef['power']))
        new_cards.append({"id": cid, "last_used_at": 0, "power": cdef['power'],
                          "base_card_id": cdef['id'], "player_id": me['id']})
    gold_bonus = 2000 * step
    new_gold = me['gold'] + gold_bonus
    update_player(me['id'], gold=new_gold, ladder_step=step)
    return respond(ok({"cards": new_cards, "gold": new_gold,
                       "nectar": me.get('nectar', 180),
                       "price": 0, "fill_potion": False,
                       "bank_account_balance": me.get('bank_balance', 0),
                       "receipt_accepted": True, "step": step}))


# ---------------------------------------------------------------------------
# player misc
# ---------------------------------------------------------------------------

@app.route('/player/setplayerinfo', methods=['POST'])
def player_setplayerinfo():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    fields = {}
    name = body.get('name')
    if name:
        if len(str(name)) > 25:
            return respond(err(180))
        exists = q('SELECT id FROM players WHERE name=? AND id != ?', (name, me['id']), one=True)
        if exists:
            return respond(err(100))
        fields['name'] = str(name)
        fields['is_name_temp'] = 0
    if 'lang' in body:
        fields['lang'] = str(body.get('lang') or 'en')
    for k in ('gender', 'birth_year', 'mood_id', 'avatar_id'):
        if k in body:
            fields[k] = int(body[k] or 0)
    if 'realname' in body:
        fields['realname'] = str(body.get('realname') or '')
    if 'address' in body:
        fields['address'] = str(body.get('address') or '')
    if fields:
        update_player(me['id'], **fields)
    return respond(ok({"name_changed": bool(fields.get('name'))}))


@app.route('/player/getplayerinfo', methods=['POST'])
def player_getplayerinfo():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    try:
        pid = int(body.get('player_id') or body.get('id') or me['id'])
    except (TypeError, ValueError):
        return respond(err(146))
    p = q('SELECT * FROM players WHERE id=?', (pid,), one=True)
    if not p:
        return respond(err(147))
    return respond(ok(opponent_view(p)))


@app.route('/player/setemail', methods=['POST'])
def player_setemail():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    email = str(body.get('new_email') or '')
    update_player(me['id'], email=email)
    return respond(ok({"email": email, "has_email": True}))


@app.route('/player/setmobilenumber', methods=['POST'])
def player_setmobilenumber():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    update_player(me['id'], phone=str(body.get('phone') or body.get('number') or ''))
    # no SMS on a private server: the client shows the code entry dialog and
    # the fixed code 1234 (see verifymobilenumber)
    return respond(ok({"mobile_number_verified": False, "sms_sent": True}))


@app.route('/player/verifymobilenumber', methods=['POST'])
def player_verifymobilenumber():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    code = str(body.get('code') or '')
    if code != '1234':
        return respond(err(100, 'Wrong verification code'))
    update_player(me['id'], mobile_verified=1)
    return respond(ok({"mobile_number_verified": True}))


@app.route('/player/deposittobank', methods=['POST'])
def player_deposittobank():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    try:
        amount = int(body.get('gold') or body.get('amount') or 0)
    except (TypeError, ValueError):
        return respond(err(106))
    if amount <= 0 or me['gold'] < amount:
        return respond(err(201))
    # fee per live behaviour (~8% observed: deposit 1000 -> 2920 left w/o bank)
    fee = int(amount * 0.08)
    added = amount - fee
    new_balance = (me.get('bank_balance') or 0) + added
    update_player(me['id'], gold=me['gold'] - amount, bank_balance=new_balance)
    return respond(ok({"added_balance": added,
                       "bank_account_balance": new_balance,
                       "player_gold": me['gold'] - amount}))


@app.route('/player/withdrawfrombank', methods=['POST'])
def player_withdrawfrombank():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    try:
        amount = int(body.get('gold') or body.get('amount') or 0)
    except (TypeError, ValueError):
        return respond(err(106))
    if amount <= 0 or (me.get('bank_balance') or 0) < amount:
        return respond(err(201))
    new_balance = me['bank_balance'] - amount
    update_player(me['id'], gold=me['gold'] + amount, bank_balance=new_balance)
    return respond(ok({"removed_balance": amount,
                       "bank_account_balance": new_balance,
                       "player_gold": me['gold'] + amount}))


@app.route('/player/comeback', methods=['POST'])
def player_comeback():
    me = current_player()
    if not me:
        return respond(err(116))
    update_player(me['id'], gold=me['gold'] + 500)
    return respond(ok({"gold": me['gold'] + 500, "gift": 500}))


@app.route('/player/redeemgift', methods=['POST'])
def player_redeemgift():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    code = str(body.get('code') or '')
    # gift codes defined in kv table (admin-settable); unknown -> 252 (live behaviour)
    kv = q('SELECT v FROM kv WHERE k=?', ('gift_' + code,), one=True)
    if not kv:
        return respond(err(252))
    try:
        reward = json.loads(kv['v'])
    except Exception:
        reward = {"gold": 1000}
    gold = me['gold'] + int(reward.get('gold', 0))
    update_player(me['id'], gold=gold)
    if reward.get('nectar'):
        update_player(me['id'], nectar=(me.get('nectar', 0) or 0) + int(reward['nectar']))
    return respond(ok({"gold": gold,
                       "nectar": (me.get('nectar', 0) or 0) + int(reward.get('nectar', 0) or 0),
                       "items": reward.get('items') or [],
                       "message": reward.get('message') or "Gift redeemed!"}))


@app.route('/player/claimfbreward', methods=['POST'])
def player_claimfbreward():
    me = current_player()
    if not me:
        return respond(err(116))
    amount = int(G.CONSTANTS.get('FACEBOOK_LIKE_REWARD_AMOUNT', 2000))
    update_player(me['id'], gold=me['gold'] + amount)
    return respond(ok({"gold": me['gold'] + amount, "reward_granted": amount}))


@app.route('/player/claiminstagramreward', methods=['POST'])
def player_claiminstagramreward():
    me = current_player()
    if not me:
        return respond(err(116))
    amount = int(G.CONSTANTS.get('INSTAGRAM_LIKE_REWARD_AMOUNT', 2000))
    update_player(me['id'], gold=me['gold'] + amount)
    return respond(ok({"gold": me['gold'] + amount, "reward_granted": amount}))


@app.route('/player/claimadvertismentreward', methods=['POST'])
def player_claimadreward():
    me = current_player()
    if not me:
        return respond(err(116))
    amount = 300 + me['level'] * 100
    update_player(me['id'], gold=me['gold'] + amount, ad_at=G.now() + 3 * 3600)
    return respond(ok({"gold": me['gold'] + amount, "reward_granted": amount}))


@app.route('/player/turnthewheel', methods=['POST'])
def player_turnthewheel():
    me = current_player()
    if not me:
        return respond(err(116))
    now = G.now()
    if now < (me.get('wheel_at') or 0):
        return respond(err(124))
    prizes = [500, 1000, 2000, 5000, 100, 250, 750, 1500]
    prize = random.choice(prizes)
    update_player(me['id'], gold=me['gold'] + prize, wheel_at=now + 24 * 3600)
    return respond(ok({"gold": me['gold'] + prize, "prize": prize,
                       "wheel_of_fortune": False,
                       "wheel_of_fortune_opens_in": now + 24 * 3600}))


@app.route('/player/fillpotion', methods=['POST'])
def player_fillpotion():
    me = current_player()
    if not me:
        return respond(err(116))
    price = 500
    if me['gold'] < price:
        return respond(err(201))
    update_player(me['id'], gold=me['gold'] - price,
                  potion_number=me.get('potion_number', 0) + 1)
    return respond(ok({"gold": me['gold'] - price,
                       "potion_number": me.get('potion_number', 0) + 1}))


@app.route('/player/registerachievement', methods=['POST'])
def player_registerachievement():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    blob_id = body.get('achievement_blob')
    stats = body.get('achievements_stats')
    try:
        data = json.loads(me.get('achievements') or '{}')
    except Exception:
        data = {}
    data['version'] = data.get('version', 1) + 1
    data['updateTime'] = G.now()
    if stats:
        try:
            data['achievements'] = json.loads(stats)
        except Exception:
            pass
    update_player(me['id'], achievements=json.dumps(data))
    return respond(ok({"achievement_blob": blob_id, "registered": True}))


@app.route('/player/tutorial', methods=['POST'])
def player_tutorial():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    update_player(me['id'], tutorial_id=int(body.get('id') or 0),
                  tutorial_index=int(body.get('index') or 1))
    return respond(ok({"tutorial_id": body.get('id'), "index": body.get('index')}))


@app.route('/player/prepare', methods=['POST'])
def player_prepare():
    me = current_player()
    if not me:
        return respond(err(116))
    # SplashABTestController reads data.better_splash_screen -> mainPlayer.newSplash
    return respond(ok({"prepared": True, "now": G.now(),
                       "better_splash_screen": True}))


@app.route('/player/languagepatch', methods=['POST'])
def player_languagepatch():
    # client merges data into its Language table and saves it as langSetting.txt;
    # an empty patch keeps the bundled strings intact (a non-table value breaks relaunch)
    return respond(ok({}))


@app.route('/player/iforgot', methods=['POST'])
def player_iforgot():
    body, _ = parse_body()
    email = str(body.get('email') or '')
    p = q('SELECT restore_key FROM players WHERE email=?', (email,), one=True)
    if not p:
        return respond(err(100))
    return respond(ok({"restore_key": p['restore_key']}))


@app.route('/player/log', methods=['POST'])
def player_log():
    return respond(ok({"logged": True}))


@app.route('/device/constants', methods=['POST'])
def device_constants():
    # client renames LATEST_CONSTANTS_VERSION -> "version" in its cache file
    data = dict(G.CONSTANTS)
    data["LATEST_CONSTANTS_VERSION"] = "146"
    data["version"] = "146"
    return respond(ok(data))


@app.route('/config.json', methods=['GET'])
def config_json():
    """Remote asset manifest: {status, data:{files: {path: md5}}} — the client
    downloads changed assets (splash bg, seasonal home bgs, shop bundles)
    from /cardpool/<path>. Manifest mirrors the live server."""
    import hashlib
    root = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                        os.pardir, 'extracted', 'assets'))
    files = {}
    manifest = _load_raw('asset_manifest.json')
    if isinstance(manifest, dict) and 'files' in manifest:
        files = manifest['files']
    else:
        for rel in ['Splash/FC-SplashBackground.png', 'Home/FC-home-bg-winter.png',
                    'Home/fc-home-bg-norouz.png', 'Home/FC-home-bg.png']:
            p = os.path.join(root, rel)
            if os.path.exists(p):
                files[rel] = hashlib.md5(open(p, 'rb').read()).hexdigest().upper()
        extra = _load_raw('asset_manifest_extra.json')
        if isinstance(extra, dict):
            files.update(extra)
    return plain({"status": True, "data": {"files": files}})


@app.route('/statistics/log', methods=['POST'])
def statistics_log():
    return respond(ok({"logged": True}))


# ---------------------------------------------------------------------------
# sibche-compatible auth (user/*)
# ---------------------------------------------------------------------------

@app.route('/user/login/client/iOS/<rest>', methods=['POST'])
@app.route('/user/login/client/iOS/', methods=['POST'])
def sibche_login(rest=''):
    body, _ = parse_body()
    token = secrets.token_hex(16)
    return respond(ok({"token": token, "resp": token, "balance": 0}))


@app.route('/user/register/client/iOS/<rest>', methods=['POST'])
@app.route('/user/register/client/iOS/', methods=['POST'])
def sibche_register(rest=''):
    token = secrets.token_hex(16)
    return respond(ok({"token": token, "resp": token}))


@app.route('/user/getvcbalance/client/iOS/<rest>', methods=['POST'])
@app.route('/user/getvcbalance/client/iOS/', methods=['POST'])
def sibche_vcbalance(rest=''):
    return respond(ok({"balance": 0, "resp": "0"}))


@app.route('/payment/purchase', methods=['POST'])
def payment_purchase():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    # private server: accept any receipt, grant by product_uid prefix
    product = str(body.get('product_id') or body.get('product_uid') or '')
    gold = 0
    m = re.search(r'gold(\d+)', product)
    if m:
        gold = {'1': 35000, '2': 134000, '3': 400000, '4': 900000}.get(m.group(1), 10000)
    if gold:
        update_player(me['id'], gold=me['gold'] + gold)
    return respond(ok({"status": True, "items_granted": product, "gold": me['gold'] + gold,
                       "receipt_accepted": True}))


# ---------------------------------------------------------------------------
# tribe
# ---------------------------------------------------------------------------

TRIBE_CREATE_COST = 15000


@app.route('/tribe/create', methods=['POST'])
def tribe_create():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    name = str(body.get('name') or body.get('tribe_name') or '').strip()
    if not name:
        return respond(err(100))
    if len(name) > 30:
        return respond(err(185))
    if q('SELECT id FROM tribes WHERE name=?', (name,), one=True):
        return respond(err(193))
    if me.get('tribe_id'):
        return respond(err(195))
    if me['gold'] < TRIBE_CREATE_COST:
        return respond(err(201))
    tid = execute('INSERT INTO tribes (name, description, chief_id, gold, created_at) '
                  'VALUES (?,?,?,?,?)',
                  (name, str(body.get('description') or ''), me['id'], 0, G.now()))
    update_player(me['id'], gold=me['gold'] - TRIBE_CREATE_COST,
                  tribe_id=tid, tribe_role='chief')
    return respond(ok({"tribe": ensure_tribe_dict(tid), "tribe_id": tid,
                       "gold": me['gold'] - TRIBE_CREATE_COST}))


@app.route('/tribe/find', methods=['POST'])
def tribe_find():
    body, _ = parse_body()
    name = str(body.get('name') or '').strip()
    if name:
        rows = q('SELECT id FROM tribes WHERE name LIKE ? AND status=1 LIMIT 30',
                 (f'%{name}%',))
    else:
        rows = q('SELECT id FROM tribes WHERE status=1 ORDER BY gold DESC LIMIT 30')
    tribes = [ensure_tribe_dict(r['id']) for r in rows]
    return respond(ok({"tribes": [t for t in tribes if t]}))


@app.route('/tribe/recommended', methods=['POST'])
def tribe_recommended():
    rows = q('SELECT id FROM tribes WHERE status=1 ORDER BY gold DESC LIMIT 20')
    return respond(ok({"tribes": [t for t in (ensure_tribe_dict(r['id']) for r in rows) if t]}))


@app.route('/tribe/members', methods=['POST'])
def tribe_members():
    body, _ = parse_body()
    try:
        tid = int(body.get('tribe_id') or body.get('id') or 0)
    except (TypeError, ValueError):
        return respond(err(148))
    rows = q('SELECT * FROM players WHERE tribe_id=?', (tid,))
    members = []
    for r in rows:
        members.append({
            "id": r['id'], "name": r['name'], "member_id": r['id'],
            "role": 'chief' if r['id'] == (q('SELECT chief_id FROM tribes WHERE id=?', (tid,), one=True) or {}).get('chief_id') else r.get('tribe_role') or 'member',
            "xp": r['xp'], "level": r['level'], "rank": 0,
            "gold": r['gold'], "avatar_id": r.get('avatar_id', 1),
            "donates_number": 0, "status": 3,
            "positionInTribe": r.get('tribe_role') or 'member',
        })
    return respond(ok({"members": members}))


def _tribe_role(me):
    if me.get('tribe_role') == 'chief':
        return 'chief'
    if me.get('tribe_role') == 'coach':
        return 'coach'
    return 'member'


@app.route('/tribe/joinrequest', methods=['POST'])
def tribe_joinrequest():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    try:
        tid = int(body.get('tribe_id') or body.get('id'))
    except (TypeError, ValueError):
        return respond(err(148))
    tribe = q('SELECT * FROM tribes WHERE id=?', (tid,), one=True)
    if not tribe:
        return respond(err(148))
    min_level = int(G.CONSTANTS.get('TRIBE_JOIN_LEVEL_LIMIT', 6))
    if me['level'] < min_level:
        return respond(err(100))
    execute('INSERT INTO tribe_requests (tribe_id, player_id, type, status) VALUES (?,?,?,?)',
            (tid, me['id'], 'join', 'pending'))
    chief = tribe['chief_id']
    HUB.publish_to_player(chief, {"push_message_type": "chat",
                                  "text": f"{me['name']} requested to join {tribe['name']}",
                                  "sender": "System", "messageType": 2,
                                  "creationDate": G.now(), "id": G.now(), "timestamp": G.now()})
    return respond(ok({"request_id": 0, "status": "pending"}))


@app.route('/tribe/decidejoin', methods=['POST'])
def tribe_decidejoin():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    try:
        pid = int(body.get('member_id') or body.get('player_id'))
        accept = bool(int(body.get('status') or body.get('accept') or 0))
    except (TypeError, ValueError):
        return respond(err(106))
    if _tribe_role(me) not in ('chief', 'coach') or not me.get('tribe_id'):
        return respond(err(116))
    req = q('SELECT * FROM tribe_requests WHERE player_id=? AND tribe_id=? AND type="join" '
            'AND status="pending"', (pid, me['tribe_id']), one=True)
    if not req:
        return respond(err(106))
    target = q('SELECT * FROM players WHERE id=?', (pid,), one=True)
    if accept and target:
        max_members = int(G.CONSTANTS.get('TRIBE_MAX_MEMBERS_INITIAL', 15))
        n = q('SELECT COUNT(*) AS n FROM players WHERE tribe_id=?', (me['tribe_id'],), one=True)['n']
        if n >= max_members:
            return respond(err(100))
        update_player(pid, tribe_id=me['tribe_id'], tribe_role='member')
        HUB.publish_to_player(pid, {"push_message_type": "tribe_join",
                                    "tribe": ensure_tribe_dict(me['tribe_id']),
                                    "sender": "System", "timestamp": G.now()})
        HUB.publish_to_tribe(me['tribe_id'],
                             {"push_message_type": "chat",
                              "text": f"{target['name']} joined the tribe!",
                              "sender": "System", "messageType": 2,
                              "creationDate": G.now(), "id": G.now(), "timestamp": G.now()})
    execute('UPDATE tribe_requests SET status=? WHERE id=?',
            ('accepted' if accept else 'rejected', req['id']))
    return respond(ok({"status": "accepted" if accept else "rejected"}))


@app.route('/tribe/decideinvite', methods=['POST'])
def tribe_decideinvite():
    return tribe_decidejoin()


@app.route('/tribe/invite', methods=['POST'])
def tribe_invite():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    try:
        pid = int(body.get('member_id') or body.get('player_id'))
    except (TypeError, ValueError):
        return respond(err(146))
    if not me.get('tribe_id'):
        return respond(err(148))
    execute('INSERT INTO tribe_requests (tribe_id, player_id, type, status) VALUES (?,?,?,?)',
            (me['tribe_id'], pid, 'invite', 'pending'))
    HUB.publish_to_player(pid, {"push_message_type": "chat",
                                "text": f"{me['name']} invited you to their tribe!",
                                "sender": "System", "messageType": 2,
                                "creationDate": G.now(), "id": G.now(), "timestamp": G.now()})
    return respond(ok({"invited": pid}))


@app.route('/tribe/kick', methods=['POST'])
def tribe_kick():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    try:
        pid = int(body.get('member_id') or body.get('player_id'))
    except (TypeError, ValueError):
        return respond(err(146))
    if _tribe_role(me) not in ('chief', 'coach') or not me.get('tribe_id'):
        return respond(err(116))
    if pid == me['id']:
        return respond(err(106))
    update_player(pid, tribe_id=0, tribe_role='')
    HUB.publish_to_player(pid, {"push_message_type": "tribe_kick", "sender": "System",
                                "timestamp": G.now()})
    return respond(ok({"kicked": pid}))


@app.route('/tribe/promote', methods=['POST'])
def tribe_promote():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    try:
        pid = int(body.get('member_id') or body.get('player_id'))
    except (TypeError, ValueError):
        return respond(err(146))
    if _tribe_role(me) != 'chief' or not me.get('tribe_id'):
        return respond(err(116))
    update_player(pid, tribe_role='coach')
    return respond(ok({"member_user_id": pid, "new_role": 'coach'}))


@app.route('/tribe/demote', methods=['POST'])
def tribe_demote():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    try:
        pid = int(body.get('member_id') or body.get('player_id'))
    except (TypeError, ValueError):
        return respond(err(146))
    if _tribe_role(me) != 'chief' or not me.get('tribe_id'):
        return respond(err(116))
    update_player(pid, tribe_role='member')
    return respond(ok({"member_user_id": pid, "new_role": 'member'}))


@app.route('/tribe/leave', methods=['POST'])
def tribe_leave():
    me = current_player()
    if not me:
        return respond(err(116))
    if not me.get('tribe_id'):
        return respond(err(148))
    tid = me['tribe_id']
    was_chief = me.get('tribe_role') == 'chief'
    update_player(me['id'], tribe_id=0, tribe_role='')
    if was_chief:
        nxt = q('SELECT id FROM players WHERE tribe_id=? AND id != ? ORDER BY xp DESC LIMIT 1',
                (tid, me['id']), one=True)
        if nxt:
            update_player(nxt['id'], tribe_role='chief')
            execute('UPDATE tribes SET chief_id=? WHERE id=?', (nxt['id'], tid))
        else:
            execute('UPDATE tribes SET status=0 WHERE id=?', (tid,))
    return respond(ok({"left": tid}))


@app.route('/tribe/donate', methods=['POST'])
def tribe_donate():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    try:
        amount = int(body.get('amount') or body.get('gold') or 0)
    except (TypeError, ValueError):
        return respond(err(106))
    if not me.get('tribe_id') or amount <= 0 or me['gold'] < amount:
        return respond(err(106))
    execute('UPDATE tribes SET gold=gold+? WHERE id=?', (amount, me['tribe_id']))
    update_player(me['id'], gold=me['gold'] - amount)
    HUB.publish_to_tribe(me['tribe_id'],
                         {"push_message_type": "chat",
                          "text": f"{me['name']} donated {amount} gold!",
                          "sender": "System", "messageType": 2,
                          "creationDate": G.now(), "id": G.now(), "timestamp": G.now()})
    return respond(ok({"gold": me['gold'] - amount, "donated": amount}))


@app.route('/tribe/broadcast', methods=['POST'])
def tribe_broadcast():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    text = str(body.get('message') or body.get('text') or '')
    if not me.get('tribe_id'):
        return respond(err(148))
    msg = {"push_message_type": "chat", "text": text, "sender": me['name'],
           "messageType": 1, "creationDate": G.now(), "id": G.now(), "timestamp": G.now()}
    HUB.publish_to_tribe(me['tribe_id'], msg)
    execute('INSERT INTO chat_messages (room, player_id, sender, text, created_at) '
            'VALUES (?,?,?,?,?)', (f'tribe{me["tribe_id"]}', me['id'], me['name'], text, G.now()))
    return respond(ok({"message_sent": True}))


@app.route('/tribe/poke', methods=['POST'])
def tribe_poke():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    try:
        pid = int(body.get('member_id') or body.get('player_id'))
    except (TypeError, ValueError):
        return respond(err(146))
    cost = int(G.CONSTANTS.get('POKE_GOLD_COST', 100))
    if me['gold'] < cost:
        return respond(err(201))
    update_player(me['id'], gold=me['gold'] - cost)
    HUB.publish_to_player(pid, {"push_message_type": "chat",
                                "text": f"{me['name']} poked you!", "sender": me['name'],
                                "messageType": 2, "creationDate": G.now(), "id": G.now(),
                                "timestamp": G.now()})
    return respond(ok({"poked": pid, "gold": me['gold'] - cost}))


@app.route('/tribe/coach', methods=['POST'])
def tribe_coach():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    try:
        tid = int(body.get('tribe_id') or 0)
    except (TypeError, ValueError):
        return respond(err(148))
    update_player(me['id'], tribe_id=tid, tribe_role='coach')
    return respond(ok({"coaching": tid}))


@app.route('/tribe/edit', methods=['POST'])
def tribe_edit():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    if _tribe_role(me) != 'chief' or not me.get('tribe_id'):
        return respond(err(116))
    desc = body.get('description')
    if desc is not None:
        execute('UPDATE tribes SET description=? WHERE id=?', (str(desc), me['tribe_id']))
    return respond(ok({"edited": True}))


@app.route('/tribe/invisible', methods=['POST'])
def tribe_invisible():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    val = int(body.get('status') or 0)
    if _tribe_role(me) == 'chief' and me.get('tribe_id'):
        execute('UPDATE tribes SET status=? WHERE id=?', (1 if val else 0, me['tribe_id']))
    return respond(ok({"invisible": val}))


@app.route('/tribe/upgrade', methods=['POST'])
def tribe_upgrade():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    btype = int(body.get('building_type') or body.get('type') or 0)
    if _tribe_role(me) not in ('chief', 'coach') or not me.get('tribe_id'):
        return respond(err(116))
    tribe = q('SELECT * FROM tribes WHERE id=?', (me['tribe_id'],), one=True)
    col = {1001: 'mine_level', 1002: 'offense_level', 1003: 'defense_level',
           1004: 'cooldown_level', 1005: 'mainhall_level',
           1006: 'evolution_level', 1007: 'bank_level'}.get(btype)
    if not col:
        return respond(err(134))
    # cost from the live Building_UpgradeCosts tables (per building, per level)
    cost_table = {1001: 'gold_building_upgrade_cost', 1002: 'offense_building_upgrade_cost',
                  1003: 'defense_building_upgrade_cost', 1004: 'cooldown_building_upgrade_cost',
                  1005: 'mainhall_building_upgrade_cost', 1007: 'bank_building_upgrade_cost'}
    costs = G.CONSTANTS.get(cost_table.get(btype, ''), {}) or {}
    level = tribe.get(col, 0) or 0
    cost = int(costs.get(str(level + 1), costs.get(str(level), 5000 * (level + 1))))
    if (tribe.get('gold') or 0) < cost:
        return respond(err(183, arguments=[max(0, cost - (tribe.get('gold') or 0))]))
    execute(f'UPDATE tribes SET {col}={col}+1, gold=gold-? WHERE id=?',
            (cost, me['tribe_id']))
    return respond(ok({"level": level + 1, "tribe_gold": (tribe.get('gold') or 0) - cost,
                       "tribe": ensure_tribe_dict(me['tribe_id']),
                       "building_type": btype, "cost": cost}))


@app.route('/tribe/reportchat', methods=['POST'])
def tribe_reportchat():
    return respond(ok({"reported": True}))


# ---------------------------------------------------------------------------
# ranking — response shapes mirror the live server exactly
# (global: top_players/near_players/rank; league: max_round + player_ranking map)
# ---------------------------------------------------------------------------

def _player_row(r, rank):
    t = ensure_tribe_dict(r.get('tribe_id'))
    return {"player_id": r['id'], "id": r['id'], "name": r['name'], "rank": rank,
            "xp": r['xp'], "level": r['level'], "gold": r['gold'],
            "league_id": r.get('league_id', 0) or 0, "league_rank": r.get('league_rank', 0) or 0,
            "avatar_id": r.get('avatar_id', 0) or 0,
            "weekly_score": r.get('weekly_score', 0) or 0,
            "final_score": r.get('weekly_score', 0) or 0,
            "drank": r['xp'],
            "def_power": G.deck_power(r['id'], dbm.db()),
            "tribe_name": t['name'] if t else None,
            "tribe_id": r.get('tribe_id') or 0}


def _tribe_row(t, rank):
    n = q('SELECT COUNT(*) AS n FROM players WHERE tribe_id=?', (t['id'],), one=True)['n']
    return {"id": t['id'], "name": t['name'], "description": t['description'],
            "score": t.get('score', 0) or t['gold'], "rank": rank,
            "gold": t['gold'], "member_count": n, "members": n,
            "defense_building_level": t['defense_level'],
            "offense_building_level": t['offense_level'],
            "cooldown_building_level": t['cooldown_level'],
            "mainhall_building_level": 1,
            "donates_number": t['gold'] // 1000, "status": int(t['status'] or 1),
            "weekly_score": t.get('weekly_score', 0) or 0,
            "weekly_rank": t.get('weekly_rank', 0) or 0}


def _ranking_rows(order_col='xp', limit=100, extra_where=''):
    rows = q(f'SELECT * FROM players {extra_where} ORDER BY {order_col} DESC LIMIT ?',
             (limit,))
    return [_player_row(r, i) for i, r in enumerate(rows, 1)]


@app.route('/ranking/global', methods=['POST'])
def ranking_global():
    me = current_player()
    top = _ranking_rows('xp')
    my_rank = 0
    near = []
    if me:
        my_rank = q('SELECT COUNT(*)+1 AS r FROM players WHERE xp > ?', (me['xp'],), one=True)['r']
        rows = q('SELECT * FROM players WHERE id != ? AND xp <= ? ORDER BY xp DESC LIMIT 20',
                 (me['id'], me['xp']))
        near = [_player_row(r, i) for i, r in enumerate(rows, my_rank + 1)]
    return respond(ok({"top_players": top, "near_players": near, "rank": my_rank}))


@app.route('/ranking/local', methods=['POST'])
def ranking_local():
    return ranking_global()


@app.route('/ranking/rising', methods=['POST'])
def ranking_rising():
    me = current_player()
    top = _ranking_rows('weekly_score')
    my_rank = q('SELECT COUNT(*)+1 AS r FROM players WHERE weekly_score > ?',
                (me.get('weekly_score', 0) if me else 0,), one=True)['r']
    return respond(ok({"top_players": top, "near_players": [], "rank": my_rank}))


@app.route('/ranking/league', methods=['POST'])
def ranking_league():
    # client: data.max_round + data.player_ranking[leagueId] = [rows]
    me = current_player()
    lid = (me.get('league_id', 0) if me else 0) or 1
    rows = q('SELECT * FROM players WHERE league_id=? OR id=? ORDER BY weekly_score DESC LIMIT 50',
             (lid, me['id'] if me else 0))
    ranking = [_player_row(r, i) for i, r in enumerate(rows, 1)]
    return respond(ok({"max_round": 7,
                       "player_ranking": {str(lid): ranking}}))


@app.route('/ranking/leaguehistory', methods=['POST'])
def ranking_leaguehistory():
    return respond(ok({"history": []}))


@app.route('/ranking/tribe', methods=['POST'])
def ranking_tribe():
    rows = q('SELECT * FROM tribes WHERE status=1 ORDER BY gold DESC LIMIT 100')
    out = [_tribe_row(t, i) for i, t in enumerate(rows, 1)]
    me = current_player()
    my = None
    if me and me.get('tribe_id'):
        t = q('SELECT * FROM tribes WHERE id=?', (me['tribe_id'],), one=True)
        if t:
            my = _tribe_row(t, q('SELECT COUNT(*)+1 AS r FROM tribes WHERE gold > ?',
                                 (t['gold'],), one=True)['r'])
    return respond(ok({"top_tribes": out, "near_tribes": [], "tribe_rank": my or {}}))


@app.route('/ranking/tribebasedonseed', methods=['POST'])
def ranking_tribeseed():
    return ranking_tribe()


# ---------------------------------------------------------------------------
# auction
# ---------------------------------------------------------------------------

@app.route('/auction/setcardforauction', methods=['POST'])
def auction_create():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    try:
        cid = int(body.get('card_id'))
        min_price = int(body.get('min_price') or body.get('price') or 100)
        buy_now = int(body.get('buy_now_price') or body.get('buy_now') or 0)
    except (TypeError, ValueError):
        return respond(err(106))
    card = q('SELECT * FROM cards WHERE id=? AND player_id=?', (cid, me['id']), one=True)
    if not card:
        return respond(err(102))
    if card.get('slot'):
        return respond(err(129))
    aid = execute('INSERT INTO auction (card_id, seller_id, base_card_id, min_price, '
                  'buy_now_price, created_at, ends_at) VALUES (?,?,?,?,?,?,?)',
                  (cid, me['id'], card['base_card_id'], min_price, buy_now, G.now(),
                   G.now() + 86400))
    execute('UPDATE cards SET slot="auction" WHERE id=?', (cid,))
    return respond(ok({"auction_id": aid, "card_id": cid}))


@app.route('/auction/search', methods=['POST'])
def auction_search():
    body, _ = parse_body()
    where, params = ['status="open"'], []
    base = body.get('base_card_id') or body.get('card_type')
    if base:
        where.append('base_card_id=?'); params.append(int(base))
    maxp = body.get('max_price')
    if maxp:
        where.append('min_price<=?'); params.append(int(maxp))
    rows = q(f'SELECT * FROM auction WHERE {" AND ".join(where)} LIMIT 50', params)
    items = []
    for r in rows:
        seller = q('SELECT name FROM players WHERE id=?', (r['seller_id'],), one=True)
        items.append({
            "id": r['id'], "auction_id": r['id'], "card_id": r['card_id'],
            "base_card_id": r['base_card_id'], "min_price": r['min_price'],
            "buy_now_price": r['buy_now_price'], "current_bid": r['current_bid'],
            "bidder_id": r['bidder_id'], "seller": seller['name'] if seller else '?',
            "seller_id": r['seller_id'], "ends_at": r['ends_at'], "status": r['status'],
            "power": (q('SELECT power FROM cards WHERE id=?', (r['card_id'],), one=True) or {}).get('power', 0),
        })
    return respond(ok({"auctions": items}))


@app.route('/auction/bid', methods=['POST'])
def auction_bid():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    try:
        aid = int(body.get('auction_id') or body.get('id'))
        amount = int(body.get('bid') or body.get('amount'))
    except (TypeError, ValueError):
        return respond(err(106))
    a = q('SELECT * FROM auction WHERE id=? AND status="open"', (aid,), one=True)
    if not a:
        return respond(err(107))
    if a['seller_id'] == me['id']:
        return respond(err(109))
    min_bid = max(a['min_price'], a['current_bid'] + 100)
    if amount < min_bid:
        return respond(err(106))
    if a['buy_now_price'] and amount >= a['buy_now_price']:
        return _auction_buy_now(me, a, amount)
    if me['gold'] < amount:
        return respond(err(201))
    # refund previous bidder
    if a['bidder_id']:
        execute('UPDATE players SET gold=gold+? WHERE id=?', (a['current_bid'], a['bidder_id']))
    update_player(me['id'], gold=me['gold'] - amount)
    execute('UPDATE auction SET current_bid=?, bidder_id=? WHERE id=?', (amount, me['id'], aid))
    HUB.publish_to_player(a['seller_id'],
                          {"push_message_type": "auction_bid", "auction_id": aid,
                           "bid": amount, "sender": "System", "timestamp": G.now()})
    HUB.publish_to_player(a['bidder_id'] if a['bidder_id'] else 0,
                          {"push_message_type": "chat", "text": f"You were outbid!",
                           "sender": "System", "messageType": 2, "creationDate": G.now(),
                           "id": G.now(), "timestamp": G.now()})
    return respond(ok({"bid": amount, "gold": me['gold'] - amount}))


def _auction_buy_now(me, a, amount):
    if me['gold'] < amount:
        return respond(err(201))
    execute('UPDATE players SET gold=gold+? WHERE id=?', (amount, a['seller_id']))
    update_player(me['id'], gold=me['gold'] - amount)
    execute('UPDATE cards SET player_id=?, slot="" WHERE id=?', (me['id'], a['card_id']))
    execute('UPDATE auction SET status="sold", current_bid=?, bidder_id=? WHERE id=?',
            (amount, me['id'], a['id']))
    return respond(ok({"bought": True, "card_id": a['card_id'], "gold": me['gold'] - amount}))


@app.route('/auction/sellnow', methods=['POST'])
def auction_sellnow():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    try:
        aid = int(body.get('auction_id') or body.get('id'))
    except (TypeError, ValueError):
        return respond(err(107))
    a = q('SELECT * FROM auction WHERE id=? AND seller_id=? AND status="open"',
          (aid, me['id']), one=True)
    if not a:
        return respond(err(107))
    if a['bidder_id']:
        execute('UPDATE cards SET player_id=?, slot="" WHERE id=?', (a['bidder_id'], a['card_id']))
        execute('UPDATE players SET gold=gold-? WHERE id=?', (a['current_bid'], a['bidder_id']))
        execute('UPDATE players SET gold=gold+? WHERE id=?', (a['current_bid'], me['id']))
        execute('UPDATE auction SET status="sold" WHERE id=?', (aid,))
        return respond(ok({"sold": True, "gold": me['gold'] + a['current_bid']}))
    execute('UPDATE cards SET slot="" WHERE id=?', (a['card_id'],))
    execute('UPDATE auction SET status="closed" WHERE id=?', (aid,))
    return respond(ok({"closed": True}))


@app.route('/auction/follow', methods=['POST'])
def auction_follow():
    return respond(ok({"following": True}))


@app.route('/auction/loadmyauctions', methods=['POST'])
def auction_mine():
    me = current_player()
    if not me:
        return respond(err(116))
    rows = q('SELECT * FROM auction WHERE seller_id=?', (me['id'],))
    return respond(ok({"auctions": [dict(r) for r in rows]}))


@app.route('/auction/loadmyparticipatedauctions', methods=['POST'])
def auction_involved():
    me = current_player()
    if not me:
        return respond(err(116))
    rows = q('SELECT * FROM auction WHERE bidder_id=?', (me['id'],))
    return respond(ok({"auctions": [dict(r) for r in rows]}))


# ---------------------------------------------------------------------------
# messages / chat http
# ---------------------------------------------------------------------------

@app.route('/message/systemmessages', methods=['POST'])
def message_system():
    me = current_player()
    rows = q('SELECT * FROM system_messages WHERE player_id=0 OR player_id=? ORDER BY id DESC '
             'LIMIT 50', ((me or {}).get('id', 0),))
    # client message schema (Models.Message / TestServer.lua)
    msgs = [{"message_sender": "Fruitcraft", "message_date": r['created_at'],
             "message_text": r['text'], "message_type": 3} for r in rows]
    return respond(ok({"messages": msgs}))


@app.route('/message/tribebroadcast', methods=['POST'])
def message_tribebroadcast():
    me = current_player()
    if not me or not me.get('tribe_id'):
        return respond(ok({"messages": []}))
    rows = q('SELECT * FROM chat_messages WHERE room=? ORDER BY id DESC LIMIT 50',
             (f'tribe{me["tribe_id"]}',))
    msgs = [{"message_sender": r['sender'], "message_date": r['created_at'],
             "message_text": r['text'], "message_type": 2} for r in rows]
    return respond(ok({"messages": msgs}))


@app.route('/sendmessage.php', methods=['POST'])
def sendmessage_php():
    me = current_player()
    body, _ = parse_body()
    channel = str(body.get('channel') or '')
    text = str(body.get('message') or body.get('text') or '')
    msg = {"push_message_type": "chat", "text": text,
           "sender": me['name'] if me else 'Guest', "messageType": 1,
           "creationDate": G.now(), "id": G.now(), "timestamp": G.now()}
    if channel:
        HUB.publish(channel, msg)
        execute('INSERT INTO chat_messages (room, player_id, sender, text, created_at) '
                'VALUES (?,?,?,?,?)', (channel, (me or {}).get('id', 0), msg['sender'],
                                       text, G.now()))
    return respond(ok({"sent": True}))


# ---------------------------------------------------------------------------
# captcha (always-off, but endpoints exist)
# ---------------------------------------------------------------------------

@app.route('/bot/getcaptcha', methods=['GET', 'POST'])
def bot_getcaptcha():
    return Response(PNG_1PX, content_type='image/png')


@app.route('/bot/challengeresponse', methods=['POST'])
def bot_challengeresponse():
    return respond(ok({"resp": "ok", "verified": True}))


# ---------------------------------------------------------------------------
# live battle (functional prototype: matchmaking + hub relay)
# ---------------------------------------------------------------------------

LIVE_BATTLES = {}   # battle_id -> state dict
_LIVE_LOCK = __import__('threading').Lock()


@app.route('/live-battle/livebattle', methods=['POST'])
def livebattle():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    opponent_id = int(body.get('opponent_id') or 0)
    with _LIVE_LOCK:
        # find open battle waiting for me
        for bid, st in LIVE_BATTLES.items():
            if st['opponent_id'] == me['id'] and st['status'] == 'waiting':
                st['status'] = 'ready'
                return respond(ok({"battle_id": bid, "battleId": bid,
                                   "opponent": {"id": st['attacker_id'],
                                                "name": st['attacker_name']},
                                   "turn": 0, "status": "ready"}))
        bid = int(time.time() * 1000) % 10**9
        opp = q('SELECT * FROM players WHERE id=?', (opponent_id,), one=True)
        LIVE_BATTLES[bid] = {
            'battle_id': bid, 'attacker_id': me['id'], 'attacker_name': me['name'],
            'opponent_id': opponent_id, 'opponent_name': opp['name'] if opp else '?',
            'status': 'waiting', 'created_at': G.now()}
    # notify opponent via hub
    HUB.publish_to_player(opponent_id, {
        "push_message_type": "battle_request", "battle_id": bid,
        "battleId": bid, "playerId": me['id'], "playerName": me['name'],
        "sender": me['name'], "timestamp": G.now()})
    return respond(ok({"battle_id": bid, "battleId": bid, "status": "waiting",
                       "opponent": {"id": opponent_id,
                                    "name": (opp['name'] if opp else '?')}}))


@app.route('/live-battle/livebattleack', methods=['POST'])
def livebattleack():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    bid = int(body.get('battle_id') or body.get('battleId') or 0)
    HUB.publish(f'livebattle{bid}', {
        "push_message_type": "battle_join", "battleId": bid, "playerId": me['id'],
        "playerName": me['name'], "playerOwnerTeamID": me['id'] % 2,
        "sender": me['name'], "timestamp": G.now()})
    return respond(ok({"acked": True}))


@app.route('/live-battle/livebattlejoin', methods=['POST'])
def livebattlejoin():
    return livebattleack()


@app.route('/live-battle/livebattlechoose', methods=['POST'])
def livebattlechoose():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    bid = int(body.get('battle_id') or body.get('battleId') or 0)
    card_id = body.get('card_id') or body.get('cardId')
    msg = {"push_message_type": "battle_update", "battleId": bid, "playerId": me['id'],
           "playerName": me['name'], "card_id": card_id, "cardId": card_id,
           "sender": me['name'], "timestamp": G.now()}
    HUB.publish(f'livebattle{bid}', msg)
    return respond(ok({"chosen": card_id}))


@app.route('/live-battle/setcardforlivebattle', methods=['POST'])
def livebattle_setcard():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    try:
        deck = json.loads(body.get('cards') or '[]')
    except Exception:
        deck = []
    execute('DELETE FROM cards WHERE player_id=? AND slot="livebattle"', (me['id'],))
    for cid in deck:
        execute('UPDATE cards SET slot="livebattle" WHERE id=? AND player_id=?',
                (cid, me['id']))
    return respond(ok({"deck": deck}))


@app.route('/live-battle/help', methods=['POST'])
def livebattle_help():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    bid = int(body.get('battle_id') or body.get('battleId') or 0)
    HUB.publish(f'livebattle{bid}', {
        "push_message_type": "battle_help", "battleId": bid, "playerId": me['id'],
        "playerName": me['name'], "sender": me['name'], "timestamp": G.now()})
    return respond(ok({"help_sent": True}))


@app.route('/live-battle/triggerability', methods=['POST'])
def livebattle_triggerability():
    me = current_player()
    if not me:
        return respond(err(116))
    body, _ = parse_body()
    bid = int(body.get('battle_id') or body.get('battleId') or 0)
    ability = body.get('ability_id') or body.get('abilityId')
    HUB.publish(f'livebattle{bid}', {
        "push_message_type": "battle_hero_ability", "battleId": bid,
        "playerId": me['id'], "ability_id": ability, "sender": me['name'],
        "timestamp": G.now()})
    return respond(ok({"triggered": ability}))


# ---------------------------------------------------------------------------
# static files
# ---------------------------------------------------------------------------

@app.route('/cardpool/<path:fname>', methods=['GET'])
def cardpool(fname):
    """Image storage for assets not bundled in the APK (480 of 770 card images).
    Falls back: exact file -> strip ' lvlN' suffix -> nearest lower level."""
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir,
                        'extracted', 'assets')
    root = os.path.abspath(root)
    path = os.path.abspath(os.path.join(root, fname))
    if not path.startswith(root):
        return Response('forbidden', status=403)
    ct = 'image/png' if path.endswith('.png') else 'image/jpeg'
    if os.path.exists(path):
        return send_file(path, mimetype=ct)
    # fallback chain for card images: "Xakhmi lvl12.jpg" -> "Xakhmi lvl11.jpg" ... -> "Xakhmi.jpg"
    d, base = os.path.split(path)
    stem, ext = os.path.splitext(base)
    m = re.match(r'^(.*) lvl(\d+)$', stem)
    if m:
        name, lvl = m.group(1), int(m.group(2))
        if os.path.exists(os.path.join(d, name + ext)):
            return send_file(os.path.join(d, name + ext), mimetype=ct)
        for lv in range(lvl - 1, 0, -1):
            cand = os.path.join(d, f'{name} lvl{lv}{ext}')
            if os.path.exists(cand):
                return send_file(cand, mimetype=ct)
    return Response(PNG_1PX, content_type='image/png', status=200)


@app.route('/health', methods=['GET'])
def health():
    return {"status": "ok", "time": G.now()}


@app.route('/gateway', methods=['GET'])
def gateway():
    return "<html><body><h1>Fruitcraft Private Server — Payment Gateway (test mode)</h1></body></html>"


@app.route('/', methods=['GET', 'POST'])
def index():
    return health()


# generic fallback: any unknown API path returns ok (keeps client alive)
@app.route('/<path:rest>', methods=['POST', 'GET'])
def fallback(rest):
    return respond(ok({}))
