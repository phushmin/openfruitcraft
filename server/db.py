#!/usr/bin/env python3
"""SQLite schema + helpers for the Fruitcraft private server."""
import json
import os
import sqlite3
import threading

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fruitcraft.db')

_local = threading.local()

SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS players (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    udid TEXT UNIQUE,
    name TEXT UNIQUE,
    realname TEXT DEFAULT '',
    restore_key TEXT UNIQUE,
    invite_key TEXT,
    gold INTEGER DEFAULT 3000,
    nectar INTEGER DEFAULT 180,
    xp INTEGER DEFAULT 0,
    level INTEGER DEFAULT 1,
    league_id INTEGER DEFAULT 0,
    league_rank INTEGER DEFAULT 0,
    weekly_score INTEGER DEFAULT 0,
    avatar_id INTEGER DEFAULT 1,
    avatars TEXT DEFAULT '[]',
    mood_id INTEGER DEFAULT 0,
    gender INTEGER DEFAULT 0,
    birth_year INTEGER DEFAULT 0,
    phone TEXT DEFAULT '',
    blocked INTEGER DEFAULT 0,
    mobile_verified INTEGER DEFAULT 0,
    email TEXT DEFAULT '',
    address TEXT DEFAULT '',
    q INTEGER DEFAULT 0,
    potion_number INTEGER DEFAULT 3,
    cooldowns_bought_today INTEGER DEFAULT 0,
    ladder_step INTEGER DEFAULT 0,
    total_quests INTEGER DEFAULT 0,
    total_battles INTEGER DEFAULT 0,
    won_battle_num INTEGER DEFAULT 0,
    lost_battle_num INTEGER DEFAULT 0,
    gold_building_level INTEGER DEFAULT 0,
    bank_building_level INTEGER DEFAULT 0,
    bank_balance INTEGER DEFAULT 0,
    gold_building_cards TEXT DEFAULT '[]',
    offense_building_cards TEXT DEFAULT '[]',
    defense_building_cards TEXT DEFAULT '[]',
    auction_building_cards TEXT DEFAULT '[]',
    gold_collection_at INTEGER DEFAULT 0,
    wheel_at INTEGER DEFAULT 0,
    ad_at INTEGER DEFAULT 0,
    daily_reward TEXT DEFAULT '[]',
    achievements TEXT DEFAULT '{}',
    tutorial_id INTEGER DEFAULT 0,
    tutorial_index INTEGER DEFAULT 1,
    lang TEXT DEFAULT 'en',
    is_name_temp INTEGER DEFAULT 1,
    tribe_id INTEGER DEFAULT 0,
    tribe_role TEXT DEFAULT '',
    hero_id INTEGER DEFAULT 0,
    created_at INTEGER,
    last_login INTEGER
);
CREATE TABLE IF NOT EXISTS cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    player_id INTEGER,
    base_card_id INTEGER,
    power INTEGER,
    last_used_at INTEGER DEFAULT 0,
    slot TEXT DEFAULT ''          -- '', 'gold', 'offense', 'defense', 'auction'
);
CREATE INDEX IF NOT EXISTS idx_cards_player ON cards(player_id);
CREATE TABLE IF NOT EXISTS sessions (
    cookie TEXT PRIMARY KEY,
    player_id INTEGER,
    created_at INTEGER
);
CREATE TABLE IF NOT EXISTS tribes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE,
    description TEXT DEFAULT '',
    chief_id INTEGER,
    gold INTEGER DEFAULT 0,
    status INTEGER DEFAULT 1,
    score INTEGER DEFAULT 0,
    weekly_score INTEGER DEFAULT 0,
    weekly_rank INTEGER DEFAULT 0,
    defense_level INTEGER DEFAULT 0,
    offense_level INTEGER DEFAULT 0,
    cooldown_level INTEGER DEFAULT 0,
    evolution_level INTEGER DEFAULT 0,
    bank_level INTEGER DEFAULT 0,
    mine_level INTEGER DEFAULT 0,
    mainhall_level INTEGER DEFAULT 0,
    created_at INTEGER
);
CREATE TABLE IF NOT EXISTS tribe_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tribe_id INTEGER,
    player_id INTEGER,
    type TEXT,           -- 'join' | 'invite'
    status TEXT DEFAULT 'pending'   -- pending|accepted|rejected
);
CREATE TABLE IF NOT EXISTS battles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    attacker_id INTEGER,
    defender_id INTEGER,
    outcome INTEGER,
    gold_delta INTEGER,
    created_at INTEGER
);
CREATE TABLE IF NOT EXISTS auction (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    card_id INTEGER,
    seller_id INTEGER,
    base_card_id INTEGER,
    min_price INTEGER,
    buy_now_price INTEGER,
    current_bid INTEGER DEFAULT 0,
    bidder_id INTEGER DEFAULT 0,
    status TEXT DEFAULT 'open',   -- open|sold|closed
    created_at INTEGER,
    ends_at INTEGER
);
CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    room TEXT,
    player_id INTEGER,
    sender TEXT,
    text TEXT,
    created_at INTEGER
);
CREATE TABLE IF NOT EXISTS system_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    player_id INTEGER DEFAULT 0,   -- 0 = all
    text TEXT,
    created_at INTEGER
);
CREATE TABLE IF NOT EXISTS kv (
    k TEXT PRIMARY KEY,
    v TEXT
);
"""


def db() -> sqlite3.Connection:
    conn = getattr(_local, 'conn', None)
    if conn is None:
        conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA foreign_keys=ON')
        _local.conn = conn
    return conn


def init_db():
    conn = db()
    conn.executescript(SCHEMA)
    conn.commit()
    # lightweight migrations for older DB files
    cols = {r['name'] for r in q('PRAGMA table_info(players)')}
    for col, typedef in [('lang', "TEXT DEFAULT 'en'"), ('is_name_temp', 'INTEGER DEFAULT 1'),
                         ('blocked', 'INTEGER DEFAULT 0'), ('mobile_verified', 'INTEGER DEFAULT 0'),
                         ('ladder_step', 'INTEGER DEFAULT 0')]:
        if col not in cols:
            conn.execute(f'ALTER TABLE players ADD COLUMN {col} {typedef}')
    tcols = {r['name'] for r in q('PRAGMA table_info(tribes)')}
    for col in ('score', 'weekly_score', 'weekly_rank', 'mine_level', 'mainhall_level'):
        if col not in tcols:
            conn.execute(f'ALTER TABLE tribes ADD COLUMN {col} INTEGER DEFAULT 0')
    conn.commit()


def row_to_dict(row) -> dict:
    return dict(row) if row is not None else {}


def q(sql, params=(), one=False):
    cur = db().execute(sql, params)
    rows = cur.fetchall()
    return (row_to_dict(rows[0]) if rows else None) if one else [row_to_dict(r) for r in rows]


def execute(sql, params=()):
    cur = db().execute(sql, params)
    db().commit()
    return cur.lastrowid


def jget(obj, key, default=None):
    try:
        return json.loads(obj.get(key) or 'null') if isinstance(obj, dict) else default
    except Exception:
        return default
