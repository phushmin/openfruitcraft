"""Card pack logic — mirrors the rules shown in the game's Shop UI
(Data.BaseShopItems + Data.Language_en descriptions) and observed live-server
behaviour.

Card taxonomy (from server/data/cards.json + fruits.json):
  fruit category 0 = regular fruits        -> standard packs
  fruit category 1 = "C" combo fruits      -> NOT in standard packs
  fruit category 2 = "E" limited/event     -> NOT in standard packs
  fruit category 3 = special/angel fruits  -> Angels Pack
  fruit category 4 = monsters (Xakhmi, Xebelus, Hushidar, Sibilu) -> Monsters Pack
  fruit category 5 = "F" limited (LemonF = "Lionel Messi" lemon, ...) -> NOT in packs

Card level = numeric suffix of the card name ("Almond 1" -> level 1).
Veteran cards (veteran_level > 0) never drop from packs.
"""
import json
import os
import random
import re

_DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')


def _load(fname):
    p = os.path.join(_DATA, fname)
    if os.path.exists(p):
        return json.load(open(p, encoding='utf-8'))
    return {}

CARDS = _load('cards.json')
FRUITS = _load('fruits.json')

# shop item id -> (price gold, min player level, label, composition, kind)
# composition: list of (count, (min_level, max_level)) — levels are CARD levels
# fruit taxonomy (verified against Persian names in the game):
#   cat 0 = regular fruits            cat 2 = MONSTERS ("میوه هیولا": شیطان، زامبی، …)
#   cat 1 = Norooz event (*C)         cat 3 = CRYSTAL (کدو، ستاره، اژدها، … veteran bases)
#   cat 4 = veteran warriors (زخمی، زبلوس، …)   cat 5 = limited (*F)
PACK_SPECS = {
    1:  (600,      1,  'Brown Pack',    [(2, (1, 1))],        'normal'),
    2:  (2000,     1,  'Green Pack',    [(2, (2, 2))],        'normal'),
    3:  (6500,     1,  'Yellow Pack',   [(2, (3, 3))],        'normal'),
    4:  (10000,    1,  'Red Pack',      [(2, (3, 4))],        'normal'),
    5:  (15000,    4,  'Silver Pack',   [(20, (1, 1)), (10, (2, 2))], 'normal'),
    6:  (35000,    4,  'Gold Pack',     [(2, (4, 5))],        'normal'),
    7:  (110000,   10, 'Platinum Pack', [(2, (5, 6))],        'normal'),
    8:  (350000,   20, 'Black Pack',    [(2, (6, 7))],        'normal'),
    16: (2500000,  50, 'Monsters Pack', [(1, None)],          'monster'),
    25: (3000000,  50, 'Angels Pack',   [(1, None)],          'crystal'),
}

CATEGORY_NAMES = {0: 'normal', 1: 'norooz-event', 2: 'monster',
                  3: 'crystal', 4: 'veteran-warrior', 5: 'limited'}

# legacy alias used by older code paths: id -> (price, min_level)
GOLD_PACKS = {pid: (spec[0], spec[1]) for pid, spec in PACK_SPECS.items()}

_LEVEL_RE = re.compile(r'^(.*) (\d+)$')


def card_level(cdef):
    m = _LEVEL_RE.match(cdef.get('name', ''))
    return int(m.group(2)) if m else 1


def fruit_category(cdef):
    f = FRUITS.get(str(cdef.get('fruitId'))) or {}
    return f.get('category', 0)


def _pool(kind, lvl_range=None, include_veteran=False):
    """candidate base cards for a pack.
    Monsters Pack -> category 2 (میوه هیولا); Angels/Crystal Pack -> category 3
    (کریستال veteran bases: کدو، ستاره، اژدها، …)."""
    want_cat = {'normal': (0,), 'monster': (2,), 'crystal': (3,)}[kind]
    out = []
    for c in CARDS.values():
        if c.get('veteran_level') and not (include_veteran or kind == 'crystal'):
            continue
        if fruit_category(c) not in want_cat:
            continue
        if lvl_range is not None:
            lvl = card_level(c)
            if not (lvl_range[0] <= lvl <= lvl_range[1]):
                continue
        out.append(c)
    return out


def open_pack(pack_type: int):
    """returns (price, min_level, label, picks) — picks is a list of card defs."""
    spec = PACK_SPECS.get(pack_type)
    if not spec:
        return None
    price, min_level, label, composition, kind = spec
    picks = []
    for count, lvl_range in composition:
        pool = _pool(kind, lvl_range)
        if not pool:
            pool = _pool(kind)
        if not pool:
            continue
        # sample without replacement when possible so a pack feels varied
        if count <= len(pool):
            picks.extend(random.sample(pool, count))
        else:
            picks.extend(random.choices(pool, k=count))
    return price, min_level, label, picks


def pack_description(pack_type: int):
    spec = PACK_SPECS.get(pack_type)
    return spec[2] if spec else ''


def base_card(cid):
    return CARDS.get(str(cid)) or {}
