# Wire protocol & API reference

## Transport

- **API**: `POST http://<host>:8080/<endpoint>` (the original client used HTTPS;
  the patched client uses plain HTTP).
- **Chat**: raw TCP `<host>:1337` — NoobHub protocol (below).
- Authentication: `FRUITPASSPORT` cookie (set by `player/load`, 32-hex token
  mapped to a player row in the `sessions` table).

## Body encoding (requests)

```
Content-Type: application/x-www-form-urlencoded

edata=<urlencode(base64(xor(json_body)))>&version=2
```

## XOR key

From `Utils.Toolbox` in the client. The game builds it from 8 shuffled parts:

```python
parts = ["IJghf65l", "ScCk", "0XMgyDez", "ltVGADXT",
         "MhcdCrav", "Fx7bN9mr", "vXhRdLWr", "mwBSDp1n"]
KEY = (parts[7] + parts[4] + parts[3] + parts[5] +
       parts[2] + parts[0] + parts[6] + parts[1]).encode()
# -> mwBSDp1nMhcdCravltVGADXTFx7bN9mr0XMgyDezIJghf65lvXhRdLWrScCk

def xor_bytes(data: bytes, key: bytes) -> bytes:
    return bytes(b ^ key[i % len(key)] for i, b in enumerate(data))
```

Responses use the same scheme: `base64(xor(json))` as the raw HTTP body
(`text/plain`), decoding to `{"status": bool, "data": {...}}` (some endpoints
add `"metadata"`).

## Anti-replay (battles)

The server keeps a per-player counter `q`. Battle requests must carry
`"q": md5(str(player.q))` (the raw counter value is also accepted). Every
battle response returns the new `q`.

## Chat (NoobHub)

TCP frames, key = `floatint201412bool23string`:

```
__SUBSCRIBE__<key>__ENDSUBSCRIBE__<channel>
__UNSUBSCRIBE__<key>__ENDUNSUBSCRIBE__
__JSON__START__<json payload>__JSON__END__
```

Channels: `user<player_id>`, `tribe<tribe_id>`, `livebattle<battle_id>`.

## Endpoint map (client constant → path)

See `endpoints_map.txt` (114 entries) generated from the decompiled
`Constants`. Notable groups:

| Group | Endpoints |
|---|---|
| player | load, setplayerinfo, prepare, comeback, tutorial, languagepatch, iforgot, setmobilenumber, verifymobilenumber, deposittobank, withdrawfrombank, fillpotion, turnthewheel, claimadvertismentreward, registerachievement, getplayerinfo |
| cards | cardsjsonexport (GET plain `{"status":true,"data":{…}}`), fruitsjsonexport, heroitemsjsonexport, cooloff, enhance, evolve, nectarify, potionize, assign, collection, collectgold, equipheroitems |
| battle | quest, battle, getopponents, scout |
| store | getshopitems, buycardpack, buygoldpack, buyheroitem, buyboostpack, buyavatarpack, buyprogressbundle, checksubscription, cancelsubscription |
| tribe | create, find, recommended, members, joinrequest, decidejoin, decideinvite, invite, kick, promote, demote, poke, donate, upgrade, edit, invisible, reportchat |
| ranking | global, local, rising, league, leaguehistory, tribe, tribebasedonseed |
| auction | setcardforauction, bid, sellnow, loadmyauctions, loadmyparticipatedauctions, search, follow |
| live-battle | livebattle, livebattlejoin, livebattleack, livebattlechoose, triggerability, setcardforlivebattle, help |
| misc | error/messages, message/systemmessages, message/tribebroadcast, device/constants, statistics/log, bot/getcaptcha, bot/challengeresponse, gateway |
| static GET | `cardpool/<path>` (images), `metadata/*.json`, `i18n/<lang>/*.json`, `config.json` |

## Response shapes the client *requires*

These cause the client error *"Response did not contain required fields"*
when missing:

- `tribe/create` → `data.tribe` with **id, name, description, gold, rank,
  score, donates_number, status**
- `ranking/global` → `{top_players: [...], near_players: [...], rank}` where
  rows have `player_id, name, level, xp, rank, tribe_name, avatar_id`
- `ranking/tribe` → `{top_tribes: [...], near_tribes: [...], tribe_rank}`
  with rows `id, name, description, score, rank, member_count, weekly_score,
  weekly_rank`
- `ranking/league` → `{max_round, player_ranking: {"<leagueId>": [rows]}}`
  rows: `player_id, name, level, xp, rank, final_score, weekly_score, drank,
  tribe_name, avatar_id`
- `store/buycardpack` → `data.cards` (list of new card dicts) + `gold` +
  `nectar`
- `store/buyprogressbundle` → `data.cards` + `gold` + `nectar` + `price` +
  `fill_potion` + `bank_account_balance`
- `cards/cooloff` → `data.gold` + `data.cooldowns_bought_today`
- `player/load` → the full player state (~120 fields); `achievements_blob`
  must be **base64(json)** (the client decodes it twice)

## Error codes (subset)

`101` account blocked · `102` card not found · `103` no cards selected ·
`105` not enough cards · `116` access denied · `124` playing on another
device / stale `q` · `148/189` tribe not found · `149/209` not in a tribe ·
`170` store not supported · `171` pack inconsistency · `177` card cooling
down · `183` need more gold (`arguments: [missing]`) · `185` tribe name too
long · `193` duplicate tribe name · `195/206` already a member · `204` tribe
full · `200` not enough gold (cool-off) · `201` insufficient funds

## Phone verification (private server)

`player/setmobilenumber` accepts and pretends to send an SMS;
`player/verifymobilenumber` accepts the fixed code **1234** and returns
`mobile_number_verified: true`. The player state always contains
`mobile_number_verified: true`, which disables the client's phone-number
dialogs in chat. The shop response carries
`metadata.ask_for_phonenumber = false` for the same reason (web payments).
