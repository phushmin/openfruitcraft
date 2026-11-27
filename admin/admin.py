#!/usr/bin/env python3
"""
Fruitcraft Private Server — Admin Panel.

A standalone Flask app that manages the game database (server/fruitcraft.db)
directly through short-lived SQLite connections. It does NOT import or modify
server/db.py or server/api.py; it only reads the same SQLite file and the
static game data (server/data/*.json) plus extracted image assets.

Run with:  bash admin/run.sh   (listens on 0.0.0.0:8081)
"""
import json
import math
import os
import secrets
import sqlite3
import stat
import sys
import time
from contextlib import closing
from functools import wraps

from flask import (Flask, abort, flash, redirect, render_template, request,
                   send_file, session, url_for)

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
ADMIN_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(ADMIN_DIR)              # fruitcraft_hack/
SERVER_DIR = os.path.join(ROOT_DIR, 'server')
DB_PATH = os.path.join(SERVER_DIR, 'fruitcraft.db')
DATA_DIR = os.path.join(SERVER_DIR, 'data')
ASSETS_DIR = os.path.join(ROOT_DIR, 'extracted', 'assets')
ACCESS_LOG = os.path.join(SERVER_DIR, 'access.log')
CONFIG_PATH = os.path.join(ADMIN_DIR, 'admin_config.json')

app = Flask(__name__)
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.secret_key = 'not-used-before-config-load'      # replaced by _load_config()

# ---------------------------------------------------------------------------
# Static game data (cards / fruits / constants)
# ---------------------------------------------------------------------------
CARDS = {}      # id -> card definition dict
FRUITS = {}     # id -> fruit definition dict
CONSTANTS = {}  # parsed constants.json


def load_game_data():
    global CARDS, FRUITS, CONSTANTS
    with open(os.path.join(DATA_DIR, 'cards.json'), encoding='utf-8') as f:
        CARDS = json.load(f)
    with open(os.path.join(DATA_DIR, 'fruits.json'), encoding='utf-8') as f:
        FRUITS = json.load(f)
    try:
        with open(os.path.join(DATA_DIR, 'constants.json'), encoding='utf-8') as f:
            CONSTANTS = json.load(f)
    except Exception:
        CONSTANTS = {}


def card_def(base_card_id):
    return CARDS.get(str(base_card_id)) or {}


def fruit_name(fruit_id):
    f = FRUITS.get(str(fruit_id)) or {}
    return f.get('name', 'Unknown')


def fruit_list():
    """Fruit definitions sorted by name (for dropdowns)."""
    return sorted(FRUITS.values(), key=lambda f: f.get('name', ''))


def cards_by_fruit():
    """All card definitions grouped by fruitId (for the add-card dropdown)."""
    grouped = {}
    for c in CARDS.values():
        grouped.setdefault(str(c.get('fruitId')), []).append(c)
    for group in grouped.values():
        group.sort(key=lambda c: c.get('id', 0))
    return grouped


RARITY_COLORS = {
    1: '#9e9e9e', 2: '#8bc34a', 3: '#4fc3f7', 4: '#ba68c8', 5: '#ffb74d',
}


def rarity_color(r):
    return RARITY_COLORS.get(r, '#e57373')


# ---------------------------------------------------------------------------
# Config / first-run password generation
# ---------------------------------------------------------------------------
def _load_config():
    """Load admin_config.json; create it with a random password on first run.

    The generated password is printed to the console exactly once.
    """
    global app
    first_run = not os.path.exists(CONFIG_PATH)
    if first_run:
        cfg = {
            'password': secrets.token_hex(8),
            'secret_key': secrets.token_hex(32),
            'created_at': int(time.time()),
        }
        with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
            json.dump(cfg, f, indent=2)
        os.chmod(CONFIG_PATH, stat.S_IRUSR | stat.S_IWUSR)   # chmod 600
        print('=' * 60)
        print('  Admin panel first run: generated admin_config.json')
        print('  ADMIN PASSWORD: %s' % cfg['password'])
        print('  (stored in admin/admin_config.json, chmod 600)')
        print('=' * 60)
    else:
        with open(CONFIG_PATH, encoding='utf-8') as f:
            cfg = json.load(f)
        if 'secret_key' not in cfg:
            cfg['secret_key'] = secrets.token_hex(32)
            _save_config(cfg)
    app.secret_key = cfg['secret_key']
    return cfg


def _save_config(cfg):
    with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, indent=2)
    os.chmod(CONFIG_PATH, stat.S_IRUSR | stat.S_IWUSR)


CONFIG = _load_config()
load_game_data()


# ---------------------------------------------------------------------------
# Database helpers — short-lived connections, never shared with the game
# ---------------------------------------------------------------------------
def dbr(sql, params=(), one=False):
    """Read query. Returns a list of dicts (or a single dict if one=True)."""
    with closing(sqlite3.connect(DB_PATH, timeout=10)) as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.execute(sql, params)
        rows = [dict(r) for r in cur.fetchall()]
    if one:
        return rows[0] if rows else None
    return rows


def dbw(sql, params=()):
    """Write query. Commits immediately; returns lastrowid."""
    with closing(sqlite3.connect(DB_PATH, timeout=10)) as conn:
        cur = conn.execute(sql, params)
        conn.commit()
        return cur.lastrowid


def try_write(fn, ok_msg, err_prefix='Operation failed'):
    """Run a write helper with try/except and flash the result."""
    try:
        fn()
        flash(ok_msg, 'ok')
        return True
    except Exception as e:   # noqa: BLE001 — surface any DB error to the admin
        flash('%s: %s' % (err_prefix, e), 'err')
        return False


def ensure_schema():
    """Lightweight migrations the admin panel needs.

    NOTE: the `blocked` column is the integration point with server/api.py —
    api.py's current_player() and /player/load already refuse service to
    players with blocked=1 (error 101/116). We only add the column here.
    """
    with closing(sqlite3.connect(DB_PATH, timeout=10)) as conn:
        cols = {r[1] for r in conn.execute('PRAGMA table_info(players)')}
        if 'blocked' not in cols:
            conn.execute('ALTER TABLE players ADD COLUMN blocked INTEGER DEFAULT 0')
        conn.commit()


ensure_schema()

# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------
def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get('admin'):
            return redirect(url_for('login', next=request.path))
        return f(*args, **kwargs)
    return wrapper


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        pw = request.form.get('password', '')
        if secrets.compare_digest(pw, CONFIG.get('password', '')):
            session['admin'] = True
            return redirect(request.args.get('next') or url_for('dashboard'))
        flash('Wrong password', 'err')
    return render_template('login.html')


@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))


# ---------------------------------------------------------------------------
# Game asset routes (restricted to extracted/assets/, path-traversal safe)
# ---------------------------------------------------------------------------
@app.route('/game_assets/<path:relpath>')
def game_assets(relpath):
    # public: game images only (needed by the login page logo); path-safe
    """Serve any file under extracted/assets/ after normalizing the path."""
    base = os.path.abspath(ASSETS_DIR)
    full = os.path.abspath(os.path.join(base, relpath))
    if not full.startswith(base + os.sep):
        abort(403)
    if not os.path.isfile(full):
        abort(404)
    return send_file(full)


def _first_existing(candidates):
    for rel in candidates:
        full = os.path.join(ASSETS_DIR, rel)
        if os.path.isfile(full):
            return full
    return None


@app.route('/card_image/<int:base_card_id>')
@login_required
def card_image(base_card_id):
    """Best-available image for a card id.

    Fallback chain: exact card image -> base fruit image (Cards/<Fruit>.jpg)
    -> fruit icon (Cards/fruits/<Fruit>.png, incl. evolved 'E' variants)
    -> generic placeholder fruit icon.
    """
    cdef = card_def(base_card_id)
    img = cdef.get('image', '')
    fname = fruit_name(cdef.get('fruitId'))
    stem = img.rsplit(' lvl', 1)[0] if ' lvl' in img else img
    cands = [
        'Assets-SD/Cards/%s@2x.jpg' % img,
        'Assets-SD/Cards/%s.jpg' % img,
        'Assets-SD/Cards/%s@2x.jpg' % fname,
        'Assets-SD/Cards/%s.jpg' % fname,
        'Assets-SD/Cards/fruits/%s@2x.png' % fname,
        'Assets-SD/Cards/fruits/%s.png' % fname,
        'Assets-SD/Cards/fruits/%s@2x.png' % stem,
        'Assets-SD/Cards/fruits/%s.png' % stem,
        'Assets-SD/Cards/fruits/Apple.png',
    ]
    full = _first_existing(cands)
    if not full:
        abort(404)
    return send_file(full)


@app.route('/avatar_image/<int:avatar_id>')
@login_required
def avatar_image(avatar_id):
    full = _first_existing([
        'Assets-SD/Avatars/Avatar%d@2x.png' % avatar_id,
        'Assets-SD/Avatars/Avatar%d.png' % avatar_id,
        'Assets-SD/Avatars/Avatar1.png',
    ])
    if not full:
        abort(404)
    return send_file(full)


# ---------------------------------------------------------------------------
# Template helpers
# ---------------------------------------------------------------------------
@app.template_filter('ts')
def ts(value):
    try:
        return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(int(value)))
    except (TypeError, ValueError):
        return '—'


@app.template_filter('ago')
def ago(value):
    try:
        d = int(time.time()) - int(value)
    except (TypeError, ValueError):
        return '—'
    if d < 0:
        d = 0
    if d < 60:
        return '%ds ago' % d
    if d < 3600:
        return '%dm ago' % (d // 60)
    if d < 86400:
        return '%dh ago' % (d // 3600)
    return '%dd ago' % (d // 86400)


app.jinja_env.globals.update(
    card_def=card_def,
    fruit_name=fruit_name,
    rarity_color=rarity_color,
    page_url=lambda pg: url_for(request.endpoint, **{**request.args.to_dict(), 'page': pg}),
)


def cooldown_remaining(card_row):
    cdef = card_def(card_row.get('base_card_id'))
    total = cdef.get('cooldown', 60)
    rem = int(card_row.get('last_used_at') or 0) + total - int(time.time())
    return max(0, rem)


app.jinja_env.globals.update(cooldown_remaining=cooldown_remaining)

# Whitelisted player columns editable from the UI.
PLAYER_FIELDS_INT = [
    'gold', 'nectar', 'xp', 'level', 'weekly_score', 'potion_number',
    'tutorial_id', 'tutorial_index', 'avatar_id', 'league_id', 'league_rank',
    'tribe_id', 'hero_id', 'mood_id', 'bank_balance', 'total_battles',
    'won_battle_num', 'lost_battle_num', 'total_quests', 'blocked',
    'cooldowns_bought_today', 'gender',
]
PLAYER_FIELDS_TEXT = ['name', 'realname', 'restore_key', 'lang', 'tribe_role', 'udid']


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------
def tail(path, n=60):
    try:
        with open(path, 'rb') as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 20000))
            lines = f.read().decode('utf-8', 'replace').splitlines()
        return lines[-n:]
    except OSError:
        return ['(access.log not found)']


@app.route('/')
@login_required
def dashboard():
    stats = {}
    stats['players'] = dbr('SELECT COUNT(*) c FROM players', one=True)['c']
    stats['sessions'] = dbr('SELECT COUNT(*) c FROM sessions', one=True)['c']
    stats['battles'] = dbr('SELECT COUNT(*) c FROM battles', one=True)['c']
    stats['tribes'] = dbr('SELECT COUNT(*) c FROM tribes', one=True)['c']
    stats['cards'] = dbr('SELECT COUNT(*) c FROM cards', one=True)['c']
    stats['auction_open'] = dbr(
        "SELECT COUNT(*) c FROM auction WHERE status='open'", one=True)['c']
    gold = dbr('SELECT COALESCE(SUM(gold),0) g, COALESCE(AVG(gold),0) a, '
               'COALESCE(SUM(nectar),0) n FROM players', one=True)
    stats['gold_total'] = gold['g']
    stats['gold_avg'] = int(gold['a'])
    stats['nectar_total'] = gold['n']
    stats['blocked'] = dbr('SELECT COUNT(*) c FROM players WHERE blocked=1', one=True)['c']

    recent_players = dbr('SELECT * FROM players ORDER BY id DESC LIMIT 6')
    recent_battles = dbr(
        'SELECT b.*, a.name aname, d.name dname FROM battles b '
        'LEFT JOIN players a ON a.id=b.attacker_id '
        'LEFT JOIN players d ON d.id=b.defender_id ORDER BY b.id DESC LIMIT 8')
    return render_template('dashboard.html', stats=stats, log_lines=tail(ACCESS_LOG),
                           recent_players=recent_players, recent_battles=recent_battles)


# ---------------------------------------------------------------------------
# Players: list / create / delete
# ---------------------------------------------------------------------------
@app.route('/players')
@login_required
def players():
    q = request.args.get('q', '').strip()
    page = max(1, int(request.args.get('page', 1) or 1))
    per = 25
    where, params = '', []
    if q:
        where = ('WHERE name LIKE ? OR udid LIKE ? OR restore_key LIKE ? '
                 "OR CAST(id AS TEXT)=?")
        params = ['%%%s%%' % q] * 3 + [q]
    total = dbr('SELECT COUNT(*) c FROM players %s' % where, params, one=True)['c']
    rows = dbr(
        'SELECT p.*, '
        '(SELECT COUNT(*) FROM cards c WHERE c.player_id=p.id) card_count, '
        '(SELECT gold FROM tribes t WHERE t.id=p.tribe_id) tribe_gold, '
        '(SELECT name FROM tribes t WHERE t.id=p.tribe_id) tribe_name '
        'FROM players p %s ORDER BY p.id LIMIT ? OFFSET ?' % where,
        params + [per, (page - 1) * per])
    pages = max(1, math.ceil(total / per))
    return render_template('players.html', rows=rows, q=q, page=page, pages=pages,
                           total=total)


@app.route('/players/create', methods=['POST'])
@login_required
def players_create():
    name = request.form.get('name', '').strip()
    if not name:
        flash('Name is required', 'err')
        return redirect(url_for('players'))
    if dbr('SELECT id FROM players WHERE name=?', (name,), one=True):
        flash('Player name already exists', 'err')
        return redirect(url_for('players'))

    def _do():
        now = int(time.time())
        rkey = 'RST-' + secrets.token_hex(6).upper()
        while dbr('SELECT id FROM players WHERE restore_key=?', (rkey,), one=True):
            rkey = 'RST-' + secrets.token_hex(6).upper()
        pid = dbw(
            'INSERT INTO players (udid, name, restore_key, invite_key, created_at, '
            'last_login) VALUES (?,?,?,?,?,?)',
            (request.form.get('udid', '').strip() or 'admin-%s' % secrets.token_hex(6),
             name, rkey, secrets.token_hex(8), now, now))
        # starter cards, same rule as the game server: 2 random rarity-1 cards
        pool = [c for c in CARDS.values() if c.get('rarity') == 1]
        for cdef in secrets.SystemRandom().sample(pool, min(2, len(pool))):
            dbw('INSERT INTO cards (player_id, base_card_id, power) VALUES (?,?,?)',
                (pid, cdef['id'], 40))
    try_write(_do, 'Player "%s" created' % name, 'Create failed')
    return redirect(url_for('players'))


@app.route('/players/<int:pid>/delete', methods=['POST'])
@login_required
def players_delete(pid):
    p = dbr('SELECT * FROM players WHERE id=?', (pid,), one=True)
    if not p:
        abort(404)

    def _do():
        dbw('DELETE FROM cards WHERE player_id=?', (pid,))
        dbw('DELETE FROM sessions WHERE player_id=?', (pid,))
        dbw('DELETE FROM tribe_requests WHERE player_id=?', (pid,))
        dbw('UPDATE auction SET status="closed" WHERE seller_id=? AND status="open"', (pid,))
        dbw('DELETE FROM players WHERE id=?', (pid,))
    try_write(_do, 'Player "%s" deleted' % p['name'], 'Delete failed')
    return redirect(url_for('players'))


# ---------------------------------------------------------------------------
# Player detail: inline editing + cards management
# ---------------------------------------------------------------------------
@app.route('/players/<int:pid>')
@login_required
def player_detail(pid):
    p = dbr('SELECT * FROM players WHERE id=?', (pid,), one=True)
    if not p:
        abort(404)
    cards = dbr('SELECT * FROM cards WHERE player_id=? ORDER BY power DESC', (pid,))
    tribes = dbr('SELECT id, name FROM tribes ORDER BY name')
    sessions = dbr('SELECT * FROM sessions WHERE player_id=? ORDER BY created_at DESC', (pid,))
    return render_template('player_detail.html', p=p, cards=cards, tribes=tribes,
                           sessions=sessions, fruit_list=fruit_list(),
                           cards_by_fruit=cards_by_fruit())


@app.route('/admin_api/player/<int:pid>/set', methods=['POST'])
@login_required
def player_set(pid):
    """Inline field update used by the JS editor. Whitelist enforced."""
    data = request.get_json(silent=True) or {}
    field = data.get('field')
    value = data.get('value')
    if field not in PLAYER_FIELDS_INT and field not in PLAYER_FIELDS_TEXT:
        return {'ok': False, 'error': 'field not allowed'}, 400
    try:
        if field in PLAYER_FIELDS_INT:
            value = int(value or 0)
            if field == 'blocked':
                value = 1 if value else 0
        else:
            value = str(value or '')
        # uniqueness guards
        if field in ('name', 'restore_key') and value:
            other = dbr('SELECT id FROM players WHERE %s=? AND id<>?' % field,
                        (value, pid), one=True)
            if other:
                return {'ok': False, 'error': 'already in use by player #%d' % other['id']}, 400
        dbw('UPDATE players SET %s=? WHERE id=?' % field, (value, pid))
    except Exception as e:   # noqa: BLE001
        return {'ok': False, 'error': str(e)}, 400
    return {'ok': True}


@app.route('/players/<int:pid>/toggle_block', methods=['POST'])
@login_required
def player_toggle_block(pid):
    p = dbr('SELECT * FROM players WHERE id=?', (pid,), one=True)
    if not p:
        abort(404)
    newval = 0 if p.get('blocked') else 1

    def _do():
        dbw('UPDATE players SET blocked=? WHERE id=?', (newval, pid))
        if newval:
            dbw('DELETE FROM sessions WHERE player_id=?', (pid,))  # kick live sessions
    try_write(_do, 'Player %s %s' % (p['name'], 'blocked (sessions revoked)' if newval
                                     else 'unblocked'), 'Block toggle failed')
    return redirect(request.referrer or url_for('player_detail', pid=pid))


@app.route('/players/<int:pid>/cards/add', methods=['POST'])
@login_required
def player_card_add(pid):
    if not dbr('SELECT id FROM players WHERE id=?', (pid,), one=True):
        abort(404)
    try:
        base_id = int(request.form.get('base_card_id'))
    except (TypeError, ValueError):
        flash('Invalid card', 'err')
        return redirect(url_for('player_detail', pid=pid))
    cdef = card_def(base_id)
    if not cdef:
        flash('Unknown card id %s' % base_id, 'err')
        return redirect(url_for('player_detail', pid=pid))
    try:
        power = int(request.form.get('power') or cdef.get('power', 0))
    except (TypeError, ValueError):
        power = cdef.get('power', 0)

    def _do():
        dbw('INSERT INTO cards (player_id, base_card_id, power, last_used_at) '
            'VALUES (?,?,?,0)', (pid, base_id, power))
    try_write(_do, 'Card "%s" added' % cdef.get('name', base_id), 'Add card failed')
    return redirect(url_for('player_detail', pid=pid))


@app.route('/cards/<int:card_id>/delete', methods=['POST'])
@login_required
def card_delete(card_id):
    c = dbr('SELECT * FROM cards WHERE id=?', (card_id,), one=True)
    if not c:
        abort(404)

    def _do():
        dbw('DELETE FROM cards WHERE id=?', (card_id,))
        dbw('DELETE FROM auction WHERE card_id=?', (card_id,))
    try_write(_do, 'Card #%d deleted' % card_id, 'Delete card failed')
    return redirect(url_for('player_detail', pid=c['player_id']))


@app.route('/cards/<int:card_id>/set', methods=['POST'])
@login_required
def card_set(card_id):
    c = dbr('SELECT * FROM cards WHERE id=?', (card_id,), one=True)
    if not c:
        abort(404)
    action = request.form.get('action')
    try:
        if action == 'power':
            power = int(request.form.get('power'))
            dbw('UPDATE cards SET power=? WHERE id=?', (power, card_id))
            flash('Card #%d power set to %d' % (card_id, power), 'ok')
        elif action == 'reset_cooldown':
            dbw('UPDATE cards SET last_used_at=0 WHERE id=?', (card_id,))
            flash('Card #%d cooldown reset' % card_id, 'ok')
        else:
            flash('Unknown action', 'err')
    except Exception as e:   # noqa: BLE001
        flash('Card update failed: %s' % e, 'err')
    return redirect(url_for('player_detail', pid=c['player_id']))


# ---------------------------------------------------------------------------
# Tribes
# ---------------------------------------------------------------------------
@app.route('/tribes')
@login_required
def tribes():
    rows = dbr(
        'SELECT t.*, '
        '(SELECT COUNT(*) FROM players p WHERE p.tribe_id=t.id) member_count, '
        '(SELECT name FROM players p WHERE p.id=t.chief_id) chief_name '
        'FROM tribes t ORDER BY t.gold DESC')
    members = {t['id']: dbr(
        'SELECT id, name, level, tribe_role FROM players WHERE tribe_id=? ORDER BY id',
        (t['id'],)) for t in rows}
    return render_template('tribes.html', rows=rows, members=members)


@app.route('/tribes/<int:tid>/set', methods=['POST'])
@login_required
def tribe_set(tid):
    if not dbr('SELECT id FROM tribes WHERE id=?', (tid,), one=True):
        abort(404)
    field = request.form.get('field')
    allowed = {'name', 'description', 'gold', 'status', 'defense_level',
               'offense_level', 'cooldown_level', 'evolution_level', 'bank_level'}
    if field not in allowed:
        flash('Field not allowed', 'err')
        return redirect(url_for('tribes'))
    value = request.form.get('value', '')
    try:
        if field == 'name':
            value = str(value).strip()
            if not value:
                raise ValueError('name cannot be empty')
        else:
            value = int(value or 0)
        dbw('UPDATE tribes SET %s=? WHERE id=?' % field, (value, tid))
        flash('Tribe updated (%s)' % field, 'ok')
    except Exception as e:   # noqa: BLE001
        flash('Tribe update failed: %s' % e, 'err')
    return redirect(url_for('tribes'))


@app.route('/tribes/<int:tid>/kick', methods=['POST'])
@login_required
def tribe_kick(tid):
    try:
        pid = int(request.form.get('player_id'))
    except (TypeError, ValueError):
        flash('Invalid player', 'err')
        return redirect(url_for('tribes'))
    p = dbr('SELECT * FROM players WHERE id=? AND tribe_id=?', (pid, tid), one=True)
    if not p:
        flash('Player is not in this tribe', 'err')
        return redirect(url_for('tribes'))

    def _do():
        dbw('UPDATE players SET tribe_id=0, tribe_role="" WHERE id=?', (pid,))
        dbw('UPDATE tribes SET chief_id=0 WHERE id=? AND chief_id=?', (tid, pid))
    try_write(_do, '%s kicked from tribe' % p['name'], 'Kick failed')
    return redirect(url_for('tribes'))


@app.route('/tribes/<int:tid>/delete', methods=['POST'])
@login_required
def tribe_delete(tid):
    t = dbr('SELECT * FROM tribes WHERE id=?', (tid,), one=True)
    if not t:
        abort(404)

    def _do():
        dbw('UPDATE players SET tribe_id=0, tribe_role="" WHERE tribe_id=?', (tid,))
        dbw('DELETE FROM tribe_requests WHERE tribe_id=?', (tid,))
        dbw('DELETE FROM tribes WHERE id=?', (tid,))
    try_write(_do, 'Tribe "%s" deleted' % t['name'], 'Delete tribe failed')
    return redirect(url_for('tribes'))


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------
@app.route('/sessions')
@login_required
def sessions_list():
    rows = dbr(
        'SELECT s.*, p.name player_name, p.blocked blocked '
        'FROM sessions s LEFT JOIN players p ON p.id=s.player_id '
        'ORDER BY s.created_at DESC LIMIT 200')
    return render_template('sessions.html', rows=rows)


@app.route('/sessions/revoke', methods=['POST'])
@login_required
def sessions_revoke():
    cookie = request.form.get('cookie', '')
    try:
        dbw('DELETE FROM sessions WHERE cookie=?', (cookie,))
        flash('Session revoked', 'ok')
    except Exception as e:   # noqa: BLE001
        flash('Revoke failed: %s' % e, 'err')
    return redirect(url_for('sessions_list'))


@app.route('/sessions/revoke_player', methods=['POST'])
@login_required
def sessions_revoke_player():
    try:
        pid = int(request.form.get('player_id'))
    except (TypeError, ValueError):
        flash('Invalid player', 'err')
        return redirect(url_for('sessions_list'))
    try:
        dbw('DELETE FROM sessions WHERE player_id=?', (pid,))
        flash('All sessions of player #%d revoked' % pid, 'ok')
    except Exception as e:   # noqa: BLE001
        flash('Revoke failed: %s' % e, 'err')
    return redirect(url_for('sessions_list'))


# ---------------------------------------------------------------------------
# Gift codes (kv rows: gift_<code> -> JSON reward)
# ---------------------------------------------------------------------------
@app.route('/gifts')
@login_required
def gifts():
    rows = dbr("SELECT rowid AS rid, k, v FROM kv WHERE k LIKE 'gift\\_%' ESCAPE '\\' "
               "ORDER BY k")
    return render_template('gifts.html', rows=rows)


def _valid_reward_json(text):
    """Parse and sanity-check a gift reward payload; raises on bad input."""
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError('reward must be a JSON object, e.g. {"gold": 1000}')
    return json.dumps(data)


@app.route('/gifts/save', methods=['POST'])
@login_required
def gifts_save():
    code = request.form.get('code', '').strip()
    if not code or '/' in code or ' ' in code:
        flash('Invalid code', 'err')
        return redirect(url_for('gifts'))
    try:
        reward = _valid_reward_json(request.form.get('reward', ''))
    except Exception as e:   # noqa: BLE001
        flash('Reward JSON invalid: %s' % e, 'err')
        return redirect(url_for('gifts'))

    def _do():
        dbw('INSERT INTO kv (k, v) VALUES (?,?) '
            'ON CONFLICT(k) DO UPDATE SET v=excluded.v', ('gift_' + code, reward))
    try_write(_do, 'Gift code "%s" saved' % code, 'Save failed')
    return redirect(url_for('gifts'))


@app.route('/gifts/delete', methods=['POST'])
@login_required
def gifts_delete():
    key = request.form.get('k', '')
    if not key.startswith('gift_'):
        flash('Only gift_ keys can be deleted here', 'err')
        return redirect(url_for('gifts'))
    try:
        dbw('DELETE FROM kv WHERE k=?', (key,))
        flash('Gift code deleted', 'ok')
    except Exception as e:   # noqa: BLE001
        flash('Delete failed: %s' % e, 'err')
    return redirect(url_for('gifts'))


# ---------------------------------------------------------------------------
# Battles / Auction (read-only)
# ---------------------------------------------------------------------------
@app.route('/battles')
@login_required
def battles():
    page = max(1, int(request.args.get('page', 1) or 1))
    per = 30
    total = dbr('SELECT COUNT(*) c FROM battles', one=True)['c']
    rows = dbr(
        'SELECT b.*, a.name aname, d.name dname FROM battles b '
        'LEFT JOIN players a ON a.id=b.attacker_id '
        'LEFT JOIN players d ON d.id=b.defender_id '
        'ORDER BY b.id DESC LIMIT ? OFFSET ?', (per, (page - 1) * per))
    return render_template('battles.html', rows=rows, page=page,
                           pages=max(1, math.ceil(total / per)), total=total)


@app.route('/auction')
@login_required
def auction():
    rows = dbr(
        'SELECT a.*, p.name seller_name, c.power card_power FROM auction a '
        'LEFT JOIN players p ON p.id=a.seller_id '
        'LEFT JOIN cards c ON c.id=a.card_id ORDER BY a.id DESC LIMIT 200')
    return render_template('auction.html', rows=rows)


# ---------------------------------------------------------------------------
# Card database browser
# ---------------------------------------------------------------------------
@app.route('/cards')
@login_required
def cards_db():
    q = request.args.get('q', '').strip().lower()
    rarity = request.args.get('rarity', '')
    fruit = request.args.get('fruit', '')
    page = max(1, int(request.args.get('page', 1) or 1))
    per = 60

    items = sorted(CARDS.values(), key=lambda c: (c.get('fruitId', 0), c.get('id', 0)))
    if q:
        items = [c for c in items if q in c.get('name', '').lower()
                 or q in c.get('image', '').lower()]
    if rarity:
        items = [c for c in items if str(c.get('rarity')) == rarity]
    if fruit:
        items = [c for c in items if str(c.get('fruitId')) == fruit]

    total = len(items)
    pages = max(1, math.ceil(total / per))
    items = items[(page - 1) * per: page * per]

    rarities = sorted({c.get('rarity') for c in CARDS.values()})
    fruit_rows = sorted(FRUITS.values(), key=lambda f: f.get('name', ''))
    return render_template('cards.html', items=items, q=q, rarity=rarity,
                           fruit=fruit, page=page, pages=pages, total=total,
                           all_count=len(CARDS), rarities=rarities,
                           fruit_list=fruit_list())


# ---------------------------------------------------------------------------
# constants.json viewer / editor
# ---------------------------------------------------------------------------
@app.route('/constants', methods=['GET', 'POST'])
@login_required
def constants_editor():
    path = os.path.join(DATA_DIR, 'constants.json')
    if request.method == 'POST':
        raw = request.form.get('content', '')
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError('top level must be a JSON object')
        except Exception as e:   # noqa: BLE001
            flash('JSON validation failed: %s — nothing saved' % e, 'err')
            return render_template('constants.html', content=raw)
        try:
            if os.path.exists(path):
                with open(path, encoding='utf-8') as f:
                    backup = f.read()
                with open(path + '.bak', 'w', encoding='utf-8') as f:
                    f.write(backup)
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            load_game_data()
            flash('constants.json saved (backup written to constants.json.bak)', 'ok')
        except Exception as e:   # noqa: BLE001
            flash('Save failed: %s' % e, 'err')
            return render_template('constants.html', content=raw)
        return redirect(url_for('constants_editor'))
    with open(path, encoding='utf-8') as f:
        content = f.read()
    return render_template('constants.html', content=content)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
if __name__ == '__main__':
    app.run(host='0.0.0.0', port=8081, debug=False)
