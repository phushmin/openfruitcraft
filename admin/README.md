# Fruitcraft Admin Panel

A standalone Flask web app for administering the Fruitcraft private game server.
It reads/writes the same SQLite database as the game server (`server/fruitcraft.db`)
via **short-lived connections** and uses the extracted game assets for a
game-themed UI. It does not import or modify `server/db.py` / `server/api.py`.

## Running

```bash
bash admin/run.sh          # -> http://0.0.0.0:8081
```

On the **first run** a random admin password is generated and:

- printed to the console (once),
- stored in `admin/admin_config.json` with `chmod 600` (also contains the
  Flask session secret key).

`admin/.gitignore` lists `admin_config.json` so the password never gets
committed. Login is a single password form; auth state is kept in a signed
session cookie (`SameSite=Lax`, HttpOnly).

Requires: `flask` (`pip install flask`). Everything else is stdlib.

## Pages

| Page | Path | Features |
|---|---|---|
| **Dashboard** | `/` | Player/session/battle/tribe/card counts, gold & nectar totals, blocked count, live tail of `server/access.log`, recent battles & newest players |
| **Players** | `/players` | Search (name / udid / restore_key / id), pagination, create & delete player (starter cards granted like the game), quick block/unblock |
| **Player detail** | `/players/<id>` | Full **inline editing** (autosave via fetch): name, gold, nectar, potion_number, xp, level, weekly_score, tutorial_id/index, restore_key, lang, avatar, league, bank, tribe + role, blocked flag. Card grid with **real game images**, power/rarity/cooldown-remaining display, add card (grouped dropdown), delete card, edit power, reset cooldown. Session list with revoke |
| **Tribes** | `/tribes` | List with members/chief/gold, inline edit of name/description/gold/levels, kick member, delete tribe (releases members) |
| **Sessions** | `/sessions` | Latest 200 sessions with player + validity, revoke single or all sessions of a player |
| **Gift codes** | `/gifts` | Manage `kv` rows `gift_<code>` → JSON reward; JSON validated before save; create/update/delete |
| **Battles** | `/battles` | Read-only history with attacker/defender/outcome/gold |
| **Auction** | `/auction` | Read-only listings with card image, seller, prices, status |
| **Card DB** | `/cards` | All 770 cards from `cards.json` with real images, search + rarity/fruit filters, pagination |
| **Constants** | `/constants` | `constants.json` viewer/editor with JSON validation; backup written to `constants.json.bak` |

## Game images

`/game_assets/<path>` serves any file under `extracted/assets/` after
normalizing and prefix-checking the path (no path traversal possible).
`/card_image/<id>` picks the best image for a card with a fallback chain
(card image → fruit image → fruit icon → placeholder), because ~480 of the
770 card-level images are not present in the extracted assets.

## Blocking integration

The game server (`server/api.py`) already enforces a `blocked` flag:

- `current_player()` returns `None` for blocked players (API error 116),
- `/player/load` refuses login for blocked accounts (API error 101).

However the `players` table **did not have the column**, so this panel adds a
minimal migration on startup (`ensure_schema()` in `admin/admin.py`):

```sql
ALTER TABLE players ADD COLUMN blocked INTEGER DEFAULT 0   -- only if missing
```

Blocking a player from the panel also revokes their live sessions
(`DELETE FROM sessions WHERE player_id=?`), kicking them immediately.

## Security notes

- Single-password auth; the password is random per install, stored only in
  `admin_config.json` (chmod 600, git-ignored) and printed once on first run.
- Comparison uses `secrets.compare_digest` (timing-safe).
- All admin routes require the session cookie (see `login_required`);
  game-asset routes are also behind the login.
- All player/tribe/gift writes go through whitelists (field names are never
  taken raw from user input into SQL beyond a fixed whitelist).
- DB access uses parameterized SQL everywhere; writes are wrapped in
  try/except with user-visible flash messages.
- Static assets are restricted to `extracted/assets/` with an absolute-path
  prefix check to block `../` traversal.
- `constants.json` editing validates JSON and keeps a `.bak` backup.

## File layout

```
admin/
├── admin.py            # Flask app (routes, DB helpers, auth, migrations)
├── run.sh              # start script (0.0.0.0:8081)
├── admin_config.json   # auto-generated secrets (git-ignored, chmod 600)
├── .gitignore
├── README.md
├── templates/          # Jinja2 templates (one page each + base.html)
└── static/
    ├── style.css       # game-themed styles
    └── admin.js        # inline-edit autosave + flash auto-hide
```
