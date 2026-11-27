#!/usr/bin/env python3
"""Game data + core logic (levels, battles, packs, combos) for the private server."""
import json
import os
import random
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, 'data')

# ---------- static data ----------
def _load(fname, default=None):
    p = os.path.join(DATA, fname)
    if os.path.exists(p):
        return json.load(open(p, encoding='utf-8'))
    return default if default is not None else {}

CARDS = _load('cards.json')            # {id: {id, fruitId, power, cooldown, rarity, powerLimit, name...}}
FRUITS = _load('fruits.json')          # fruit defs
CONSTANTS = _load('constants.json')    # device/constants blob from live server
COMBOS = _load('combos.json')          # combo recipes
HEROITEMS = _load('heroitems.json')
SHOP = _load('shopitems.json')         # store/getshopitems blob (saved earlier)
if isinstance(SHOP, dict) and 'data' in SHOP and 'status' in SHOP:
    SHOP = SHOP['data']                # unwrap the live-server response envelope
ERROR_MESSAGES = {
    'en': {"100": "An unexpected error occurred, please try again.",
           "101": "Your account is blocked.", "102": "Card not found.",
           "103": "You should choose at least one card!", "105": "Not enough cards.",
           "116": "Access denied.", "122": "Player is protected by shield.",
           "124": "You are currently playing on another device.",
           "126": "Opponent not in your range.", "177": "Card is cooling down."},
    'fa': {"100": "خطای غیرمنتظره‌ای رخ داد، دوباره تلاش کنید.",
           "101": "اکانت شما بلاک شده است.", "102": "کارت پیدا نشد.",
           "103": "باید حداقل یک کارت انتخاب کنید!", "105": "کارت کافی ندارید.",
           "116": "دسترسی داده نشد.", "122": "بازیکن توسط سپر محافظت می‌شود.",
           "124": "شما در حال حاضر روی دستگاه دیگری بازی می‌کنید.",
           "126": "حریف در محدوده شما نیست.", "177": "کارت در حال استراحت است."},
}
LANG_FRUIT_FA = _load('lang_fruit_fa.json')
LANG_FRUIT_EN = _load('lang_fruit_en.json')
LANG_COMBO_FA = _load('lang_combo_fa.json')
LANG_COMBO_EN = _load('lang_combo_en.json')
TUTORIAL = _load('tutorial.json')

# pack id -> (price, rarity, minLevel)  (from Data.BaseShopItems.lu)
GOLD_PACKS = {
    1: (600, 1, 1), 2: (2000, 2, 1), 3: (6500, 3, 1), 4: (10000, 4, 1),
    5: (15000, 5, 4), 6: (35000, 6, 4), 7: (110000, 7, 10), 8: (350000, 7, 20),
    16: (2500000, 7, 50), 25: (3000000, 7, 50),
}

RARITY_LIMIT = 7


def cards_by_rarity(rarity):
    return [c for c in CARDS.values() if c.get('rarity') == rarity]


def base_card(cid):
    return CARDS.get(str(cid)) or {}


# ---------- progression ----------
def xp_for_level(level):
    """total xp needed to REACH `level`."""
    return level * (level + 4) // 2 + 1


def level_from_xp(xp):
    lvl = 1
    while lvl < 100 and xp >= xp_for_level(lvl + 1):
        lvl += 1
    return lvl


def levelup_gold(level):
    return 80 * level


def apply_xp(player: dict, xp_added: int):
    """mutate player dict: xp, level; returns levelup_gold (0 if no levelup)."""
    old = player['level']
    player['xp'] = player.get('xp', 0) + xp_added
    player['level'] = level_from_xp(player['xp'])
    if player['level'] > old:
        return levelup_gold(player['level'])
    return 0


# ---------- battle ----------
def deck_power(player_id, db):
    """defense power = sum of defense-assigned cards, else strongest cards."""
    rows = db.execute('SELECT power FROM cards WHERE player_id=? AND slot="defense"',
                      (player_id,)).fetchall()
    if rows:
        return sum(r['power'] for r in rows)
    rows = db.execute('SELECT power FROM cards WHERE player_id=? ORDER BY power DESC LIMIT 3',
                      (player_id,)).fetchall()
    return sum(r['power'] for r in rows)


def run_battle(attacker: dict, attacker_cards: list, defender: dict, def_power: int):
    """deterministic-ish battle with chance. Returns (won, by_chance)."""
    atk = sum(c['power'] for c in attacker_cards)
    if atk <= 0:
        return False, False
    if atk >= def_power * 2:
        return True, False
    if atk * 2 <= def_power:
        return False, False
    ratio = atk / max(1, def_power)
    chance = min(0.95, max(0.05, (ratio - 0.5) / 1.5))
    return random.random() < chance, True


def battle_gold_steal(defender_gold, defender_level, attacker_level):
    cap = 2000 + attacker_level * 500
    g = int(defender_gold * 0.5)
    return max(20, min(g, cap))


def battle_gold_loss(attacker_gold):
    return min(int(attacker_gold * 0.2), 700)


# ---------- packs ----------
# authoritative pack rules live in packs.py (mirrors the Shop UI descriptions);
# keep thin aliases here for older call sites.
import packs as _packs_mod
PACK_SPECS = _packs_mod.PACK_SPECS
GOLD_PACKS = _packs_mod.GOLD_PACKS
open_pack = _packs_mod.open_pack


def cards_by_rarity(rarity):
    return [c for c in _packs_mod.CARDS.values() if c.get('rarity') == rarity]


def base_card(cid):
    return CARDS.get(str(cid)) or {}


# ---------- combos ----------
def combo_discover(played_base_ids: list, known: set):
    """find new combos among played cards; returns list of combo ids."""
    found = []
    combos = COMBOS if isinstance(COMBOS, list) else COMBOS.get('combos', [])
    for combo in combos:
        need = set(combo.get('cards') or combo.get('base_cards') or [])
        cid = combo.get('id')
        if need and need.issubset(set(played_base_ids)) and cid not in known:
            found.append(cid)
    return found


def now():
    return int(time.time())
