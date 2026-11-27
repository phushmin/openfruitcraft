#!/usr/bin/env python3
"""
Fruitcraft farm bot v2 — cooldown-aware, polite pacing, backoff on temp-block (code 101).

Usage: python3 farm.py [cycles] [battles_per_cycle]
"""
import json
import os
import random
import sys
import time

from fruitcraft_api import FruitcraftClient, load_base_defs

HERE = os.path.dirname(os.path.abspath(__file__))
ACCOUNT = os.path.join(HERE, "account.json")
STATE = os.path.join(HERE, "player_state.json")
CARDS_DEF = os.path.join(HERE, "server_cards.json")

PACKS = {1: (600, 1), 2: (2000, 2), 3: (6500, 3), 4: (10000, 4)}  # id: (price, rarity)

DELAY = 4.0          # base delay between API calls
BLOCK_BACKOFF = 75   # seconds to wait on code 101 (temp block)
GOLD_RESERVE = 600   # keep at least one brown pack worth of gold


def log(*a):
    print(f"[{time.strftime('%H:%M:%S')}]", *a, flush=True)


def power_of(cards):
    return sum(c["power"] for c in cards)


def pick_target(opponents, my_pw, exclude):
    cand = [o for o in opponents if o["id"] not in exclude
            and o.get("def_power", 10**9) <= my_pw]
    if not cand:
        cand = [o for o in opponents if o["id"] not in exclude]
    if not cand:
        return None
    cand.sort(key=lambda o: (o.get("def_power", 0), -o.get("gold", 0)))
    return cand[0]


def battle(c, kind, target=None):
    cards = c.my_cards()
    ready, cooling = c.cooloff_all_ready(cards)
    use = ready[:4] if ready else cards[:2]  # prefer fresh cards
    ids = [x["id"] for x in use]
    try:
        r = c.battle(target["id"], 0, ids) if kind == "attack" else c.quest_battle(ids)
    except Exception as e:
        log("  net error:", e)
        return None
    if not r.get("status"):
        code = (r.get("data") or {}).get("code")
        log(f"  {kind} failed code={code}")
        return code
    d = r["data"]
    if d.get("q") is not None:
        c.session_q = d["q"]
    log(f"  {kind} {'WON' if d.get('outcome') else 'LOST'}: {d.get('gold_added', 0):+d}G "
        f"(total {d.get('gold')}) xp+{d.get('xp_added', 0)} lvl={d.get('level')}")
    # update local card cooldowns from response
    if d.get("attack_cards"):
        c.data["cards"] = {str(x["id"]): x for x in d["attack_cards"]}
    return d


def enhance_duplicates(c, cards):
    """sacrifice duplicate base-cards into the strongest copy."""
    by_base = {}
    for x in cards:
        by_base.setdefault(x["base_card_id"], []).append(x)
    did = 0
    for base, group in by_base.items():
        if len(group) < 2:
            continue
        group.sort(key=lambda x: -x["power"])
        main, sacr = group[0], group[1:]
        ids = [x["id"] for x in sacr]
        try:
            r = c.enhance_card(main["id"], ids)
        except Exception as e:
            log("  enhance net error:", e)
            continue
        if r.get("status"):
            did += 1
            log(f"  enhanced card {main['id']} (base {base}) with {len(ids)} dupes")
        else:
            code = (r.get("data") or {}).get("code")
            log(f"  enhance failed code={code}")
        time.sleep(DELAY)
        if did >= 3:
            break
    return did


def buy_packs(c, gold, level):
    bought = 0
    for pack_id, (price, rarity) in sorted(PACKS.items(), reverse=True):
        if level < 1 or pack_id > 2:  # stay conservative: brown/green only at low level
            continue
        while gold - GOLD_RESERVE >= price and bought < 10:
            r = c.buy_card_pack(pack_id)
            if not r.get("status"):
                break
            d = r["data"]
            gold = d.get("gold", gold - price)
            log(f"  pack #{pack_id}: got {[(x['base_card_id'], x['power']) for x in (d.get('cards') or [])]}")
            bought += 1
            time.sleep(DELAY)
    return gold, bought


def main(cycles=10, battles_per_cycle=4):
    load_base_defs(CARDS_DEF)
    acct = json.load(open(ACCOUNT))
    udid, restore_key = acct["udid"], acct.get("restore_key")
    c = FruitcraftClient(udid=udid, save_path=ACCOUNT)
    attacked = set()

    for cyc in range(1, cycles + 1):
        log(f"===== cycle {cyc}/{cycles} =====")
        d = c.load_player(restore_key=restore_key)["data"]
        restore_key = d.get("restore_key", restore_key)
        c.session_q = d.get("q", 0)
        gold, level = d.get("gold", 0), d.get("level", 1)
        cards = c.my_cards()
        log(f"#{d['id']} '{d.get('name')}' gold={gold} lvl={level} xp={d.get('xp')} "
            f"cards={len(cards)} power={power_of(cards)}")

        battles = 0
        for i in range(battles_per_cycle):
            time.sleep(DELAY)
            kind = "quest" if i % 2 == 0 else "attack"
            target = None
            if kind == "attack":
                try:
                    opps = c.get_opponents()["data"]["players"]
                except Exception:
                    opps = []
                target = pick_target(opps, power_of(cards), attacked)
                if not target:
                    kind = "quest"
            res = battle(c, kind, target)
            if res is None:
                continue
            if res == 101:  # temp-blocked: back off
                log(f"  temp block -> sleeping {BLOCK_BACKOFF}s")
                time.sleep(BLOCK_BACKOFF)
                continue
            if res == 177:  # all cards cooling -> wait a bit
                time.sleep(20)
                continue
            if isinstance(res, dict):
                battles += 1
                gold = res.get("gold", gold)
                level = res.get("level", level)
                if kind == "attack" and target:
                    attacked.add(target["id"])

        # economy
        if cyc % 2 == 0:
            time.sleep(DELAY)
            try:
                r = c.collect_gold()
                if r.get("status") and (r["data"] or {}).get("collected_gold"):
                    log("  collected:", r["data"].get("collected_gold"))
            except Exception as e:
                log("  collect error:", e)
        time.sleep(DELAY)
        gold, bought = buy_packs(c, gold, level)
        time.sleep(DELAY)
        d = c.load_player(restore_key=restore_key)["data"]
        restore_key = d.get("restore_key", restore_key)
        c.session_q = d.get("q", 0)
        enhance_duplicates(c, c.my_cards())

    # final
    d = c.load_player(restore_key=restore_key)["data"]
    json.dump(d, open(STATE, "w"), ensure_ascii=False, indent=1)
    cards = c.my_cards()
    log(f"FINAL: #{d['id']} '{d.get('name')}' gold={d.get('gold')} lvl={d.get('level')} "
        f"xp={d.get('xp')} cards={len(cards)} power={power_of(cards)}")
    log(f"RESTORE KEY: {d.get('restore_key')}")
    log(f"distinct cards: {len(set(x['base_card_id'] for x in cards))}")


if __name__ == "__main__":
    cycles = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    battles = int(sys.argv[2]) if len(sys.argv) > 2 else 4
    main(cycles, battles)
