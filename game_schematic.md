# Fruitcraft — live server schematic (observed behaviour)

Ground truth captured from the live servers (global.fruitcraft.co) with the
Python client in this repo. These observations drove the private-server
implementation. Account-specific identifiers are omitted.

## Fresh player (device-ID registration via `player/load`)

| Field | Value |
|---|---|
| gold | **3000** |
| nectar | **180** |
| potion_number | **3** |
| level / xp | 1 / 0 |
| cards | **exactly 2**, both `power = 40` (any rarity, `last_used_at = 0`) |
| q (anti-replay counter) | 0 |
| restore_key | `<word><n><word><n>` — the account recovery credential |

## Quest battle (`battle/quest`, body `{"cards": "[id,…]", "q": "<md5 of counter>"}`)

Response (tutorial quest #1, two power-40 cards):

```json
{"outcome": true, "gold": 3040, "gold_added": 40, "xp": 1, "xp_added": 1,
 "level": 1, "levelup_gold_added": 0, "total_quests": 2, "q": 1,
 "boss_mode": false, "nectar": 180, "potion_number": 3, "needs_captcha": false,
 "attack_cards": [{"id": …, "power": 40, "last_used_at": <now>, …}]}
```

- All attacked cards get `last_used_at = now` (cooldown starts).
- `gift_card` appears on milestone quests.
- XP per won quest ≈ 1–2 at low level; gold ≈ 40.

## Card taxonomy (from `cards.json` × `fruits.json`, 770 cards / 61 fruits)

| fruit category | meaning | in standard packs? |
|---|---|---|
| 0 | regular fruits (Almond, Apple, …), card levels 1–9 | ✅ yes |
| 1 | `*C` combo fruits (CucumberC, PearC, …), levels 4–7 | ❌ |
| 2 | `*E` limited/event, levels 1–9 | ❌ |
| 3 | special (Dragon, Star, Caqui, SugarApple, Pumpkin) — all `veteran_level=1` | Angels Pack only |
| 4 | monsters (Xakhmi, Xebelus, Hushidar, Sibilu), levels 1–100 | Monsters Pack only |
| 5 | `*F` limited (LemonF etc.), levels 5–7 | ❌ |

Card **level** = numeric suffix of the card name ("Almond 1" → level 1).
Veteran cards never drop from normal packs.

## Card packs (Shop UI descriptions, `Data.BaseShopItems`)

| id | name | price | minLevel | composition |
|----|------|-------|----------|-------------|
| 1 | Brown | 600 | 1 | 2 × level 1 |
| 2 | Green | 2 000 | 1 | 2 × level 2 |
| 3 | Yellow | 6 500 | 1 | 2 × level 3 |
| 4 | Red | 10 000 | 1 | 2 × level 3–4 |
| 5 | Silver | 15 000 | 4 | **20 × level 1 + 10 × level 2** |
| 6 | Gold | 35 000 | 4 | 2 × level 4–5 |
| 7 | Platinum | 110 000 | 10 | 2 × level 5–6 |
| 8 | Black | 350 000 | 20 | 2 × level 6–7 |
| 16 | Monsters | 2.5 M | 50 | 1 monster (category 4) |
| 25 | Angels | 3 M | 50 | 1 angel/veteran (category 3) |

## Rankings (live shapes)

- `ranking/global` → `{top_players, near_players, rank}` — player rows:
  `{id, name, rank, xp, level, tribe_id, tribe_name, avatar_id}`
- `ranking/tribe` → `{top_tribes, near_tribes, tribe_rank}` — rows:
  `{id, name, description, score, rank, gold, member_count, weekly_score, weekly_rank}`
- `tribe/recommended` → `{tribes: [...]}` — rows add building levels +
  `donates_number` + `status`
- `ranking/league` → `{max_round, player_ranking: {"<leagueId>": [rows]}}`

## Store / IAP (`store/getshopitems`)

Response: `{status, data: {"<id>": product, …}, metadata}`. Products carry
`product_uid`, per-store `price` map (keyed by `StoreID`), `gold_amount`,
`onsale` windows. `metadata.ask_for_phonenumber` toggles the client's
phone-number dialog for web payments. The gold-pack *cards* (Brown…Black)
are **bundled in the client** (`Data.BaseShopItems`), not served.

## Client cache files (app_data/)

`constants.txt` (client-renamed server constants + `version`),
`fruits.txt`, `settings.txt`, `cookies.txt`, `langSetting.txt`,
`achevements.txt`, `Errors_fa_IR.txt`, `imageCache/`. See
docs/TROUBLESHOOTING.md for the failure modes.

## Open questions

- Exact live behaviour of live-battle matchmaking (needs two devices).
- Payment flows (myket/bazaar receipts) — stubbed as always-accepted.
- League season rotation timing.
