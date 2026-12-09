"""SQLite persistence layer for PES 2013 Manager careers and global app config."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import time
from typing import Any, Dict, List, Optional

if getattr(sys, "frozen", False):
    BASE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    DATA_DIR = os.path.join(os.path.expanduser("~"), "Documents", "Master League+")
else:
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    DATA_DIR = os.path.join(BASE_DIR, "data")
CAREERS_DIR = os.path.join(DATA_DIR, "careers")
CACHE_DIR = os.path.join(DATA_DIR, "cache")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")


def ensure_dirs() -> None:
    os.makedirs(CAREERS_DIR, exist_ok=True)
    os.makedirs(CACHE_DIR, exist_ok=True)


def load_config() -> Dict[str, Any]:
    ensure_dirs()
    if os.path.isfile(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def save_config(cfg: Dict[str, Any]) -> None:
    ensure_dirs()
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)


def slugify(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "_", name.strip().lower()).strip("_")
    return s[:40] or f"career_{int(time.time())}"


def career_db_path(career_id: str) -> str:
    ensure_dirs()
    safe = re.sub(r"[^a-zA-Z0-9_-]", "", career_id)
    return os.path.join(CAREERS_DIR, f"{safe}.db")


def list_careers() -> List[Dict[str, Any]]:
    ensure_dirs()
    out: List[Dict[str, Any]] = []
    for fname in sorted(os.listdir(CAREERS_DIR)):
        if not fname.endswith(".db"):
            continue
        cid = fname[:-3]
        path = os.path.join(CAREERS_DIR, fname)
        try:
            db = CareerDB(path)
            meta = db.get_all_meta()
            user_tid = int(meta.get("user_team_id", "0"))
            user_team = db.get_team(user_tid) if user_tid else None
            divs = db.get_divisions()
            db.close()
            out.append({
                "id": cid,
                "name": meta.get("name", cid),
                "mode": meta.get("mode", "league"),
                "season": int(meta.get("season", "1")),
                "season_label": meta.get("season_label", "Temporada 1"),
                "current_round": int(meta.get("current_round", "1")),
                "total_rounds": int(meta.get("total_rounds", "1")),
                "user_team_id": user_tid,
                "user_team_name": user_team["name"] if user_team else "Todos los equipos",
                "main_division": divs[0]["name"] if divs else "",
                "updated_at": meta.get("updated_at", ""),
            })
        except Exception:
            continue
    out.sort(key=lambda x: x.get("updated_at", ""), reverse=True)
    return out


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS divisions (
    id INTEGER PRIMARY KEY,
    tier INTEGER NOT NULL,
    name TEXT NOT NULL,
    pes_league_id TEXT,
    logo_entry INTEGER DEFAULT -1,
    promotion_spots INTEGER DEFAULT 0,
    relegation_spots INTEGER DEFAULT 0,
    playoff_spots INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS teams (
    team_id INTEGER PRIMARY KEY,
    division_id INTEGER DEFAULT 0,
    name TEXT NOT NULL,
    abbr TEXT NOT NULL,
    color1 TEXT DEFAULT '#22c55e',
    color2 TEXT DEFAULT '#ffffff',
    budget INTEGER DEFAULT 0,
    wage_budget INTEGER DEFAULT 0,
    prestige INTEGER DEFAULT 50,
    formation_name TEXT DEFAULT 'Original PES',
    formation_json TEXT DEFAULT '[]',
    strategy_json TEXT DEFAULT '[]',
    takers_json TEXT DEFAULT '[]',
    is_user INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS players (
    player_id INTEGER PRIMARY KEY,
    team_id INTEGER DEFAULT 0,
    loan_from_team_id INTEGER DEFAULT 0,
    loan_seasons_left INTEGER DEFAULT 0,
    squad_slot INTEGER DEFAULT 99,
    shirt_number INTEGER DEFAULT 0,
    name TEXT NOT NULL,
    shirt_name TEXT DEFAULT '',
    reg_pos TEXT DEFAULT 'CMF',
    positions_json TEXT DEFAULT '[]',
    age INTEGER DEFAULT 24,
    height INTEGER DEFAULT 178,
    weight INTEGER DEFAULT 74,
    foot INTEGER DEFAULT 0,
    ovr INTEGER DEFAULT 70,
    base_ovr INTEGER DEFAULT 70,
    abilities_json TEXT DEFAULT '[]',
    stamina INTEGER DEFAULT 100,
    form INTEGER DEFAULT 2,
    morale INTEGER DEFAULT 75,
    injured_rounds INTEGER DEFAULT 0,
    suspended_rounds INTEGER DEFAULT 0,
    yellow_cards INTEGER DEFAULT 0,
    red_cards INTEGER DEFAULT 0,
    goals INTEGER DEFAULT 0,
    assists INTEGER DEFAULT 0,
    matches_played INTEGER DEFAULT 0,
    rating_sum REAL DEFAULT 0.0,
    contract_years INTEGER DEFAULT 2,
    wage INTEGER DEFAULT 5000,
    market_value INTEGER DEFAULT 500000,
    growth_xp INTEGER DEFAULT 0,
    for_sale INTEGER DEFAULT 0,
    for_loan INTEGER DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_players_team ON players(team_id, squad_slot);
CREATE INDEX IF NOT EXISTS idx_players_ovr ON players(ovr DESC);

CREATE TABLE IF NOT EXISTS fixtures (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    season INTEGER NOT NULL,
    comp_type TEXT NOT NULL,
    comp_id INTEGER DEFAULT 0,
    comp_name TEXT NOT NULL,
    round_num INTEGER NOT NULL,
    round_label TEXT NOT NULL,
    home_team_id INTEGER NOT NULL,
    away_team_id INTEGER NOT NULL,
    played INTEGER DEFAULT 0,
    home_goals INTEGER,
    away_goals INTEGER,
    home_pen INTEGER,
    away_pen INTEGER,
    home_shots INTEGER,
    away_shots INTEGER,
    home_possession INTEGER,
    mvp_player_id INTEGER,
    played_in_pes INTEGER DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_fixtures_season_round ON fixtures(season, round_num);

CREATE TABLE IF NOT EXISTS match_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fixture_id INTEGER NOT NULL,
    minute INTEGER NOT NULL,
    team_id INTEGER NOT NULL,
    player_id INTEGER NOT NULL,
    assist_player_id INTEGER DEFAULT 0,
    event_type TEXT NOT NULL,
    detail TEXT DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_events_fixture ON match_events(fixture_id);

CREATE TABLE IF NOT EXISTS transfers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    season INTEGER NOT NULL,
    round_num INTEGER NOT NULL,
    player_id INTEGER NOT NULL,
    player_name TEXT NOT NULL,
    from_team_id INTEGER NOT NULL,
    from_team_name TEXT NOT NULL,
    to_team_id INTEGER NOT NULL,
    to_team_name TEXT NOT NULL,
    kind TEXT NOT NULL,
    fee INTEGER DEFAULT 0,
    wage INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS finances (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    season INTEGER NOT NULL,
    round_num INTEGER NOT NULL,
    team_id INTEGER NOT NULL,
    category TEXT NOT NULL,
    amount INTEGER NOT NULL,
    description TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS news (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    season INTEGER NOT NULL,
    round_num INTEGER NOT NULL,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS season_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    season INTEGER NOT NULL,
    season_label TEXT NOT NULL,
    division_id INTEGER NOT NULL,
    division_name TEXT NOT NULL,
    champion_team_id INTEGER NOT NULL,
    champion_name TEXT NOT NULL,
    runner_up_name TEXT DEFAULT '',
    top_scorer_name TEXT DEFAULT '',
    top_scorer_goals INTEGER DEFAULT 0,
    cup_winner_name TEXT DEFAULT '',
    promoted_json TEXT DEFAULT '[]',
    relegated_json TEXT DEFAULT '[]'
);
"""


class CareerDB:
    def __init__(self, path: str):
        self.path = path
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def set_meta(self, key: str, value: Any) -> None:
        v = json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list, bool)) else str(value)
        self.conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, v))

    def get_meta(self, key: str, default: Optional[str] = None) -> Optional[str]:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def get_all_meta(self) -> Dict[str, str]:
        rows = self.conn.execute("SELECT key, value FROM meta").fetchall()
        return {r["key"]: r["value"] for r in rows}

    def get_features(self) -> Dict[str, Any]:
        raw = self.get_meta("features_json", "{}")
        try:
            return json.loads(raw or "{}")
        except Exception:
            return {}

    def touch_updated(self) -> None:
        self.set_meta("updated_at", time.strftime("%Y-%m-%d %H:%M:%S"))

    def get_divisions(self) -> List[Dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM divisions ORDER BY tier ASC").fetchall()
        return [dict(r) for r in rows]

    def get_team(self, team_id: int) -> Optional[Dict[str, Any]]:
        row = self.conn.execute("SELECT * FROM teams WHERE team_id = ?", (team_id,)).fetchone()
        return dict(row) if row else None

    def get_teams_in_division(self, division_id: int) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM teams WHERE division_id = ? ORDER BY name COLLATE NOCASE", (division_id,)
        ).fetchall()
        return [dict(r) for r in rows]

    def get_squad(self, team_id: int) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM players WHERE team_id = ? ORDER BY squad_slot ASC, ovr DESC",
            (team_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_player(self, player_id: int) -> Optional[Dict[str, Any]]:
        row = self.conn.execute("SELECT * FROM players WHERE player_id = ?", (player_id,)).fetchone()
        return dict(row) if row else None

    def add_news(self, season: int, round_num: int, category: str, title: str, body: str) -> None:
        self.conn.execute(
            "INSERT INTO news(season, round_num, category, title, body, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (season, round_num, category, title, body, time.strftime("%Y-%m-%d %H:%M:%S")),
        )

    def add_finance(self, season: int, round_num: int, team_id: int, category: str, amount: int, desc: str) -> None:
        self.conn.execute(
            "INSERT INTO finances(season, round_num, team_id, category, amount, description, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (season, round_num, team_id, category, amount, desc, time.strftime("%Y-%m-%d %H:%M:%S")),
        )
        self.conn.execute("UPDATE teams SET budget = budget + ? WHERE team_id = ?", (amount, team_id))

    def commit(self) -> None:
        self.touch_updated()
        self.conn.commit()
