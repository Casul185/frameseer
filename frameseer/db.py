"""SQLite persistence for Frameseer: hardware, games, game data, versioned
recommendation profiles, measured sessions, and the learning/tweak memory.

Complex fields are stored as JSON. All getters return dataclasses (or None).
This module is the integration backbone shared by every Frameseer component.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict

from .config import DB_PATH, ensure_dirs
from .models import (
    GameData, GameInfo, HardwareProfile, RecommendationProfile,
    SessionMetrics, Setting, Tweak,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS hardware (
  id INTEGER PRIMARY KEY CHECK (id=1), json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS games (
  key TEXT PRIMARY KEY, app_id INTEGER, title TEXT, install_dir TEXT,
  drive TEXT, media_type TEXT);
CREATE TABLE IF NOT EXISTS game_data (
  key TEXT PRIMARY KEY, json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS profiles (
  id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL, version INTEGER NOT NULL,
  json TEXT NOT NULL, created_at TEXT);
CREATE TABLE IF NOT EXISTS sessions (
  id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL, json TEXT NOT NULL,
  captured_at TEXT);
CREATE TABLE IF NOT EXISTS tweaks (
  id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL, json TEXT NOT NULL);
"""


def connect() -> sqlite3.Connection:
    ensure_dirs()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    return conn


# ---- hardware -------------------------------------------------------------
def save_hardware(conn, hw: HardwareProfile) -> None:
    conn.execute("INSERT INTO hardware(id,json) VALUES(1,?) "
                 "ON CONFLICT(id) DO UPDATE SET json=excluded.json",
                 (json.dumps(asdict(hw)),))
    conn.commit()


def get_hardware(conn) -> HardwareProfile | None:
    row = conn.execute("SELECT json FROM hardware WHERE id=1").fetchone()
    return HardwareProfile(**json.loads(row["json"])) if row else None


# ---- games ----------------------------------------------------------------
def upsert_game(conn, gi: GameInfo) -> None:
    conn.execute(
        "INSERT INTO games(key,app_id,title,install_dir,drive,media_type) "
        "VALUES(?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET "
        "app_id=excluded.app_id,title=excluded.title,install_dir=excluded.install_dir,"
        "drive=excluded.drive,media_type=excluded.media_type",
        (gi.key, gi.app_id, gi.title, gi.install_dir, gi.drive, gi.media_type))
    conn.commit()


def get_game(conn, key: str) -> GameInfo | None:
    r = conn.execute("SELECT * FROM games WHERE key=?", (key,)).fetchone()
    return GameInfo(key=r["key"], app_id=r["app_id"] or 0, title=r["title"] or "",
                    install_dir=r["install_dir"] or "", drive=r["drive"] or "",
                    media_type=r["media_type"] or "") if r else None


def list_games(conn) -> list[GameInfo]:
    return [GameInfo(key=r["key"], app_id=r["app_id"] or 0, title=r["title"] or "",
                     install_dir=r["install_dir"] or "", drive=r["drive"] or "",
                     media_type=r["media_type"] or "")
            for r in conn.execute("SELECT * FROM games ORDER BY title")]


# ---- game data (PCGW cache) ----------------------------------------------
def save_game_data(conn, gd: GameData) -> None:
    conn.execute("INSERT INTO game_data(key,json) VALUES(?,?) "
                 "ON CONFLICT(key) DO UPDATE SET json=excluded.json",
                 (gd.key, json.dumps(asdict(gd))))
    conn.commit()


def get_game_data(conn, key: str) -> GameData | None:
    r = conn.execute("SELECT json FROM game_data WHERE key=?", (key,)).fetchone()
    return GameData(**json.loads(r["json"])) if r else None


# ---- profiles (versioned) -------------------------------------------------
def next_profile_version(conn, key: str) -> int:
    r = conn.execute("SELECT MAX(version) v FROM profiles WHERE key=?", (key,)).fetchone()
    return (r["v"] or 0) + 1


def save_profile(conn, rp: RecommendationProfile) -> int:
    """Persist a profile. If rp.version is 0, auto-assign the next version."""
    if not rp.version:
        rp.version = next_profile_version(conn, rp.key)
    payload = asdict(rp)  # settings serialize as list of dicts
    conn.execute("INSERT INTO profiles(key,version,json,created_at) VALUES(?,?,?,?)",
                 (rp.key, rp.version, json.dumps(payload), rp.created_at))
    conn.commit()
    return rp.version


def _profile_from_json(s: str) -> RecommendationProfile:
    d = json.loads(s)
    d["settings"] = [Setting(**x) for x in d.get("settings", [])]
    return RecommendationProfile(**d)


def get_latest_profile(conn, key: str) -> RecommendationProfile | None:
    r = conn.execute("SELECT json FROM profiles WHERE key=? ORDER BY version DESC "
                     "LIMIT 1", (key,)).fetchone()
    return _profile_from_json(r["json"]) if r else None


def get_profiles(conn, key: str) -> list[RecommendationProfile]:
    return [_profile_from_json(r["json"]) for r in conn.execute(
        "SELECT json FROM profiles WHERE key=? ORDER BY version", (key,))]


# ---- sessions -------------------------------------------------------------
def save_session(conn, sm: SessionMetrics) -> None:
    conn.execute("INSERT INTO sessions(key,json,captured_at) VALUES(?,?,?)",
                 (sm.key, json.dumps(asdict(sm)), sm.captured_at))
    conn.commit()


def get_sessions(conn, key: str) -> list[SessionMetrics]:
    return [SessionMetrics(**json.loads(r["json"])) for r in conn.execute(
        "SELECT json FROM sessions WHERE key=? ORDER BY captured_at", (key,))]


# ---- tweaks (learning memory) --------------------------------------------
def save_tweak(conn, t: Tweak) -> int:
    cur = conn.execute("INSERT INTO tweaks(key,json) VALUES(?,?)",
                       (t.key, json.dumps(asdict(t))))
    conn.commit()
    return cur.lastrowid


def get_tweaks(conn, key: str) -> list[tuple[int, Tweak]]:
    return [(r["id"], Tweak(**json.loads(r["json"]))) for r in conn.execute(
        "SELECT id,json FROM tweaks WHERE key=? ORDER BY id", (key,))]


def update_tweak(conn, tweak_id: int, t: Tweak) -> None:
    conn.execute("UPDATE tweaks SET json=? WHERE id=?",
                 (json.dumps(asdict(t)), tweak_id))
    conn.commit()
