#!/usr/bin/env python3
"""
Fruitcraft API client — reverse engineered from Fruitcraft_base.apk (Corona/Solar2D Lua).

Protocol:
  POST https://global.fruitcraft.co/<endpoint>
  Body: edata=<urlencoded base64(xor(json_body, KEY))>&version=2
  Response: base64(xor(...)) -> JSON {"status": bool, "data": {...}}

XOR key (from Utils.Toolbox.lu):
  parts = ["IJghf65l","ScCk","0XMgyDez","ltVGADXT","MhcdCrav","Fx7bN9mr","vXhRdLWr","mwBSDp1n"]
  key   = parts[8]+parts[5]+parts[4]+parts[6]+parts[3]+parts[1]+parts[7]+parts[2]
"""
import base64
import hashlib
import http.cookiejar
import json
import random
import string
import time
import urllib.parse
import urllib.request

API_HOST = "https://global.fruitcraft.co"

_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

_xor_parts = ["IJghf65l", "ScCk", "0XMgyDez", "ltVGADXT",
              "MhcdCrav", "Fx7bN9mr", "vXhRdLWr", "mwBSDp1n"]
XOR_KEY = (_xor_parts[7] + _xor_parts[4] + _xor_parts[3] + _xor_parts[5] +
           _xor_parts[2] + _xor_parts[0] + _xor_parts[6] + _xor_parts[1]).encode()


def xor_bytes(data: bytes, key: bytes) -> bytes:
    return bytes(b ^ key[i % len(key)] for i, b in enumerate(data))


def xor_encrypt(plaintext: str) -> str:
    return base64.b64encode(xor_bytes(plaintext.encode(), XOR_KEY)).decode()


def xor_decrypt(b64: str) -> str:
    return xor_bytes(base64.b64decode(b64), XOR_KEY).decode('utf-8', 'replace')


class FruitcraftClient:
    def __init__(self, udid: str = None, name: str = None, save_path: str = "account.json"):
        self.udid = udid or ''.join(random.choices('0123456789abcdef', k=16))
        self.name = name
        self.save_path = save_path
        self.session_q = None
        self.data = None  # last player/load data

    # ---- low level ----
    def request(self, endpoint: str, body: dict = None, retries: int = 3):
        body = dict(body) if body else {}
        body.setdefault("client", "iOS")
        payload = json.dumps(body, separators=(',', ':'))
        edata = urllib.parse.quote_plus(xor_encrypt(payload))
        form = f"edata={edata}&version=2".encode()
        req = urllib.request.Request(
            API_HOST + "/" + endpoint,
            data=form,
            headers={"Content-Type": "application/x-www-form-urlencoded",
                     "User-Agent": "Dalvik/2.1.0 (Linux; U; Android 11)"},
            method="POST")
        last_err = None
        for attempt in range(retries):
            try:
                with _opener.open(req, timeout=25) as resp:
                    raw = resp.read().decode('utf-8', 'replace')
                break
            except Exception as e:
                last_err = e
                time.sleep(2 * (attempt + 1))
        else:
            raise RuntimeError(f"network error on {endpoint}: {last_err}")
        # some endpoints may return plain JSON (sometimes with a UTF-8 BOM)
        try:
            parsed = json.loads(raw.encode().decode('utf-8-sig'))
        except Exception:
            parsed = json.loads(xor_decrypt(raw.encode().decode('utf-8-sig').strip()))
        return parsed

    # ---- account ----
    def load_player(self, name: str = None, restore_key: str = None, first_time: bool = None,
                    register: bool = False):
        """register=True (or name given explicitly) creates a NEW player for this udid."""
        body = {
            "udid": self.udid,
            "device_name": "SM-G975F",
            "game_version": "8.0.0",
            "os_type": 2,
            "os_version": "11",
            "model": "SM-G975F",
            "store_type": "tod",
        }
        if register and name:
            body["name"] = name
        if restore_key:
            body["restore_key"] = restore_key
        if first_time is not None:
            body["first_time_load"] = first_time
        resp = self.request("player/load", body)
        if resp.get("status"):
            self.data = resp["data"]
            self.session_q = self.data.get("q")
            self._save()
        return resp

    def _save(self):
        with open(self.save_path, "w") as f:
            json.dump({"udid": self.udid, "name": self.name, "q": self.session_q,
                       "restore_key": (self.data or {}).get("restore_key"),
                       "load_data": self.data}, f, ensure_ascii=False, indent=1)

    def q_check(self) -> str:
        """md5 hex of session q (Player_QKey 'check')"""
        return hashlib.md5(str(self.session_q).encode()).hexdigest()

    # ---- actions ----
    def get_opponents(self):
        return self.request("battle/getopponents")

    def battle(self, opponent_id: int, attacks_in_today, card_ids, hero_id=None):
        body = {
            "opponent_id": opponent_id,
            "attacks_in_today": attacks_in_today,
            "cards": json.dumps(card_ids),
            "q": self.q_check(),
        }
        if hero_id:
            body["hero_id"] = hero_id
        return self.request("battle/battle", body)

    def quest_battle(self, card_ids, hero_id=None):
        body = {"cards": json.dumps(card_ids), "q": self.q_check()}
        if hero_id:
            body["hero_id"] = hero_id
        return self.request("battle/quest", body)

    def collect_gold(self):
        return self.request("cards/collectgold")

    def claim_ad_reward(self):
        return self.request("player/claimadvertismentreward")

    def turn_the_wheel(self):
        return self.request("player/turnthewheel")

    def get_shop_items(self):
        return self.request("store/getshopitems")

    def buy_card_pack(self, pack_type, base_card_id=None):
        body = {"type": pack_type}
        if base_card_id:
            body["base_card_id"] = base_card_id
        return self.request("store/buycardpack", body)

    def set_player_info(self, name=None, **extra):
        body = {}
        if name:
            body["name"] = name
        body.update(extra)
        return self.request("player/setplayerinfo", body)

    def assign_cards(self, slot, card_ids):
        """slot: e.g. 'gold_building_assigned_cards', 'offense_building_assigned_cards',
        'defense_building_assigned_cards'"""
        return self.request("cards/assign", {slot: card_ids})

    def cooloff_card(self, card_id):
        return self.request("cards/cooloff", {"card_id": card_id})

    def enhance_card(self, card_id, sacrifice_ids):
        return self.request("cards/enhance", {"card_id": card_id,
                                              "sacrifices": json.dumps(sacrifice_ids)})

    def redeem_gift(self, code):
        return self.request("player/redeemgift", {"code": code})

    def my_cards(self):
        """return list of owned card dicts from last load"""
        cards = (self.data or {}).get("cards") or {}
        return list(cards.values()) if isinstance(cards, dict) else list(cards)

    def cooloff_all_ready(self, cards, now=None):
        """split cards into ready (cooldown passed) vs cooling; uses last_used_at +
        base cooldown from server_cards.json"""
        import time as _t
        now = now or _t.time()
        base = _BASE_DEFS
        ready, cooling = [], []
        for x in cards:
            cd = base.get(str(x["base_card_id"]), {}).get("cooldown", 60)
            if x.get("last_used_at", 0) + cd <= now:
                ready.append(x)
            else:
                cooling.append(x)
        return ready, cooling


_BASE_DEFS = {}


def load_base_defs(path):
    global _BASE_DEFS
    _BASE_DEFS = json.load(open(path))
    return _BASE_DEFS


if __name__ == "__main__":
    # quick protocol sanity test against the live server
    c = FruitcraftClient()
    print("udid:", c.udid)
    resp = c.request("device/constants", {})
    s = json.dumps(resp)[:300]
    print("device/constants =>", s)
