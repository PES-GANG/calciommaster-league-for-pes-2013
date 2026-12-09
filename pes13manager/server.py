"""Local HTTP server + REST API for Master League+ (PES 2013)."""

from __future__ import annotations

import json
import mimetypes
import os
import traceback
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple

from . import engine, membridge
from .db import (
    BASE_DIR,
    CACHE_DIR,
    CareerDB,
    career_db_path,
    list_careers,
    load_config,
    save_config,
)
from .pes13_io import (
    ABIL_ES,
    FORMATION_PRESETS,
    POS,
    ROLE_TO_POS,
    EditBin,
    EmblemExtractor,
    autodetect_paths,
    formation_shape,
    install_kitserver_mlplus,
    is_pes2013_running,
    kitserver_mlplus_status,
    launch_pes2013,
    restore_original_editbin,
    uninstall_kitserver_mlplus,
    write_kitserver_match_trigger,
)

STATIC_DIR = os.path.join(BASE_DIR, "static")

# In-memory cache of loaded EditBin + EmblemExtractor to make preview/emblems instantaneous
_EDIT_CACHE: Dict[str, Tuple[float, EditBin]] = {}
_EXTRACTOR_CACHE: Dict[str, EmblemExtractor] = {}


def _get_editbin(edit_path: str) -> EditBin:
    mtime = os.path.getmtime(edit_path)
    cached = _EDIT_CACHE.get(edit_path)
    if cached and cached[0] == mtime:
        return cached[1]
    eb = EditBin(edit_path)
    _EDIT_CACHE[edit_path] = (mtime, eb)
    return eb


def _get_extractor(game_dir: str) -> EmblemExtractor:
    key = os.path.normpath(game_dir or "")
    if key not in _EXTRACTOR_CACHE:
        _EXTRACTOR_CACHE[key] = EmblemExtractor(key, CACHE_DIR)
    return _EXTRACTOR_CACHE[key]


def _open_career(career_id: str) -> CareerDB:
    p = career_db_path(career_id)
    if not os.path.isfile(p):
        raise FileNotFoundError(f"Carrera '{career_id}' no encontrada.")
    return CareerDB(p)


def _enrich_fixtures(db: CareerDB, rows: List[Any]) -> List[Dict[str, Any]]:
    teams_map = {r["team_id"]: dict(r) for r in db.conn.execute("SELECT team_id, name, abbr, color1, color2 FROM teams").fetchall()}
    out = []
    for f in rows:
        d = dict(f)
        ht = teams_map.get(d["home_team_id"], {"name": f"Team {d['home_team_id']}", "abbr": "CLB", "color1": "#22c55e"})
        at = teams_map.get(d["away_team_id"], {"name": f"Team {d['away_team_id']}", "abbr": "CLB", "color1": "#3b82f6"})
        d["home_name"] = ht["name"]
        d["home_abbr"] = ht["abbr"]
        d["home_color"] = ht["color1"]
        d["away_name"] = at["name"]
        d["away_abbr"] = at["abbr"]
        d["away_color"] = at["color1"]
        out.append(d)
    return out


class ManagerHandler(BaseHTTPRequestHandler):
    server_version = "MasterLeaguePlus/0.1"

    def log_message(self, format: str, *args: Any) -> None:
        # Keep console clean unless error
        pass

    def _send_json(self, data: Any, status: int = 200) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_bytes(self, data: bytes, content_type: str, cache: bool = False, etag: Optional[str] = None) -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        if etag:
            self.send_header("ETag", f'"{etag}"')
            self.send_header("Cache-Control", "no-cache")
        elif cache:
            self.send_header("Cache-Control", "public, max-age=86400")
        else:
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        body = self.rfile.read(length)
        return json.loads(body.decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        try:
            if path.startswith("/api/"):
                self._handle_api_get(path, qs)
            else:
                self._serve_static(path)
        except FileNotFoundError as e:
            self._send_json({"error": str(e)}, status=404)
        except Exception as e:
            traceback.print_exc()
            self._send_json({"error": str(e)}, status=500)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            body = self._read_json()
            self._handle_api_post(path, body)
        except ValueError as e:
            self._send_json({"error": str(e)}, status=400)
        except FileNotFoundError as e:
            self._send_json({"error": str(e)}, status=404)
        except Exception as e:
            traceback.print_exc()
            self._send_json({"error": str(e)}, status=500)

    def do_DELETE(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            parts = [p for p in path.split("/") if p]
            if len(parts) == 3 and parts[0] == "api" and parts[1] == "careers":
                cid = parts[2]
                p = career_db_path(cid)
                if os.path.isfile(p):
                    os.remove(p)
                self._send_json({"ok": True})
                return
            self._send_json({"error": "Ruta DELETE no encontrada"}, status=404)
        except Exception as e:
            self._send_json({"error": str(e)}, status=500)

    # -------------------------------------------------- Static files
    def _serve_static(self, path: str) -> None:
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        full = os.path.normpath(os.path.join(STATIC_DIR, rel))
        if not full.startswith(STATIC_DIR) or not os.path.isfile(full):
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        ctype, _ = mimetypes.guess_type(full)
        with open(full, "rb") as f:
            self._send_bytes(f.read(), ctype or "application/octet-stream", cache=False)

    # -------------------------------------------------- GET API
    def _handle_api_get(self, path: str, qs: Dict[str, List[str]]) -> None:
        # System & setup endpoints
        if path == "/api/system/ping":
            self._send_json({"ok": True, "app": "Master League+"})
            return

        if path == "/api/system/info":
            cfg = load_config()
            detected = autodetect_paths()
            edit_path = cfg.get("edit_path") or str(detected["edit_path"])
            game_dir = cfg.get("game_dir") or str(detected["game_dir"])
            if game_dir and not os.path.isfile(os.path.join(game_dir, "pes2013.exe")):
                game_dir = str(detected["game_dir"])
            sig = _get_extractor(game_dir).source_signature(edit_path) if game_dir else ""
            self._send_json({
                "edit_path": edit_path,
                "edit_paths": detected.get("edit_paths", []),
                "game_dir": game_dir,
                "game_dirs": detected.get("game_dirs", []),
                "detected_game_dir": str(detected["game_dir"]),
                "emblem_sig": sig,
                "edit_exists": bool(edit_path and os.path.isfile(edit_path)),
                "game_exists": bool(game_dir and os.path.isfile(os.path.join(game_dir, "pes2013.exe"))),
                "pes2013_running": is_pes2013_running(),
                "backup_exists": bool(edit_path and os.path.isfile(edit_path + ".pes13manager-original")),
                "formations": list(FORMATION_PRESETS.keys()),
                "abilities_es": list(ABIL_ES),
            })
            return

        if path == "/api/editbin/inspect":
            cfg = load_config()
            detected = autodetect_paths()
            edit_path = (qs.get("edit_path", [""])[0] or cfg.get("edit_path") or str(detected["edit_path"])).strip()
            game_dir = (qs.get("game_dir", [""])[0] or cfg.get("game_dir") or str(detected["game_dir"])).strip()
            if not edit_path or not os.path.isfile(edit_path):
                self._send_json({"error": f"No se encontró EDIT.bin en: {edit_path}"}, status=400)
                return
            # Persist valid paths into global config
            cfg["edit_path"] = edit_path
            if game_dir:
                cfg["game_dir"] = game_dir
            save_config(cfg)

            eb = _get_editbin(edit_path)
            ext = _get_extractor(game_dir)
            sig = ext.source_signature(edit_path)
            leagues_out = []
            for lg in eb.leagues():
                teams_list = []
                for tid in lg.team_ids:
                    t = eb.teams[tid]
                    sq = eb.squad(t)
                    ovrs = [eb.overall(pid) for pid, _ in sq if pid and pid in eb.pidx]
                    avg_ovr = round(sum(ovrs) / len(ovrs), 1) if ovrs else 65.0
                    teams_list.append({
                        "team_id": tid,
                        "name": t.name(),
                        "abbr": t.abbr,
                        "color1": t.color1,
                        "color2": t.color2,
                        "avg_ovr": avg_ovr,
                        "squad_size": len(ovrs),
                    })
                leagues_out.append({
                    "id": lg.id,
                    "name": lg.name,
                    "logo_entry": lg.logo_entry,
                    "team_count": len(teams_list),
                    "teams": teams_list,
                })
            self._send_json({
                "edit_path": edit_path,
                "game_dir": game_dir,
                "emblem_sig": sig,
                "total_players": len(eb.pidx),
                "total_teams": len(eb.teams),
                "leagues": leagues_out,
            })
            return

        if path.startswith("/api/emblem/"):
            tid_str = path.split("/")[-1].replace(".png", "")
            tid = int(tid_str)
            cfg = load_config()
            detected = autodetect_paths()
            edit_path = (qs.get("edit_path", [""])[0] or "").strip()
            game_dir = (qs.get("game_dir", [""])[0] or "").strip()
            cid = (qs.get("cid", [""])[0] or "").strip()
            if cid and (not game_dir or not edit_path):
                try:
                    cdb = _open_career(cid)
                    try:
                        edit_path = edit_path or (cdb.get_meta("edit_path") or "")
                        game_dir = game_dir or (cdb.get_meta("game_dir") or "")
                    finally:
                        cdb.close()
                except Exception:
                    pass
            edit_path = edit_path or cfg.get("edit_path") or str(detected["edit_path"])
            game_dir = game_dir or cfg.get("game_dir") or str(detected["game_dir"])
            if edit_path and os.path.isfile(edit_path):
                eb = _get_editbin(edit_path)
                ext = _get_extractor(game_dir)
                sig = ext.source_signature(edit_path)
                png = ext.get_team_emblem_png(eb, tid)
                if png:
                    self._send_bytes(png, "image/png", etag=f"{sig}-{tid}")
                    return
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        if path.startswith("/api/league_logo/"):
            entry_str = path.split("/")[-1].replace(".png", "")
            entry_id = int(entry_str)
            cfg = load_config()
            detected = autodetect_paths()
            game_dir = (qs.get("game_dir", [""])[0] or cfg.get("game_dir") or str(detected["game_dir"])).strip()
            ext = _get_extractor(game_dir)
            sig = ext.source_signature()
            png = ext.get_league_logo_png(entry_id)
            if png:
                self._send_bytes(png, "image/png", etag=f"{sig}-lg{entry_id}")
                return
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        if path == "/api/careers":
            self._send_json({"careers": list_careers()})
            return

        # Career-scoped endpoints: /api/careers/<cid>/...
        parts = [p for p in path.split("/") if p]
        if len(parts) >= 3 and parts[0] == "api" and parts[1] == "careers":
            cid = parts[2]
            sub = "/".join(parts[3:])
            db = _open_career(cid)
            try:
                self._handle_career_get(db, sub, qs)
            finally:
                db.close()
            return

        self._send_json({"error": "Endpoint GET no encontrado"}, status=404)

    def _handle_career_get(self, db: CareerDB, sub: str, qs: Dict[str, List[str]]) -> None:
        meta = db.get_all_meta()
        season = int(meta.get("season", "1"))
        cur_round = int(meta.get("current_round", "1"))
        user_tid = int(meta.get("user_team_id", "0"))
        features = db.get_features()

        if sub == "dashboard":
            engine.rebalance_home_away(db)
            divs = db.get_divisions()
            user_team = db.get_team(user_tid) if user_tid else None
            user_div_id = user_team["division_id"] if user_team and user_team["division_id"] > 0 else (divs[0]["id"] if divs else 1)

            # Next fixture for user (or first unplayed fixture of current round)
            if user_tid:
                nxt_row = db.conn.execute(
                    "SELECT * FROM fixtures WHERE season = ? AND played = 0 AND (home_team_id = ? OR away_team_id = ?) "
                    "ORDER BY round_num ASC, id ASC LIMIT 1",
                    (season, user_tid, user_tid),
                ).fetchone()
            else:
                nxt_row = db.conn.execute(
                    "SELECT * FROM fixtures WHERE season = ? AND played = 0 ORDER BY round_num ASC, id ASC LIMIT 1",
                    (season,),
                ).fetchone()

            next_fixture = _enrich_fixtures(db, [nxt_row])[0] if nxt_row else None

            # Current round fixtures
            cur_rows = db.conn.execute(
                "SELECT * FROM fixtures WHERE season = ? AND round_num = ? ORDER BY comp_type, comp_id, id",
                (season, cur_round),
            ).fetchall()
            current_fixtures = _enrich_fixtures(db, cur_rows)

            standings = engine.compute_standings(db, user_div_id, season)
            top_scorers = [
                dict(r) for r in db.conn.execute(
                    "SELECT p.player_id, p.name, p.reg_pos, p.ovr, p.goals, p.assists, p.matches_played, "
                    "t.team_id, t.name AS team_name, t.abbr AS team_abbr "
                    "FROM players p JOIN teams t ON p.team_id = t.team_id "
                    "WHERE t.division_id > 0 AND p.goals > 0 ORDER BY p.goals DESC, p.assists DESC, p.ovr DESC LIMIT 8"
                ).fetchall()
            ]
            news = [
                dict(r) for r in db.conn.execute(
                    "SELECT * FROM news ORDER BY id DESC LIMIT 20"
                ).fetchall()
            ]
            alerts = []
            if user_tid:
                alerts = [
                    dict(r) for r in db.conn.execute(
                        "SELECT player_id, name, reg_pos, ovr, injured_rounds, suspended_rounds, yellow_cards, stamina "
                        "FROM players WHERE team_id = ? AND (injured_rounds > 0 OR suspended_rounds > 0 OR stamina < 72) "
                        "ORDER BY injured_rounds DESC, suspended_rounds DESC, stamina ASC",
                        (user_tid,),
                    ).fetchall()
                ]
            edit_path = meta.get("edit_path", "")
            game_dir = meta.get("game_dir", "")
            emblem_sig = _get_extractor(game_dir).source_signature(edit_path) if game_dir else ""
            detected = autodetect_paths()
            self._send_json({
                "meta": {
                    "career_id": meta.get("career_id"),
                    "name": meta.get("name"),
                    "mode": meta.get("mode", "league"),
                    "season": season,
                    "season_label": meta.get("season_label", f"Temporada {season}"),
                    "current_round": cur_round,
                    "total_rounds": int(meta.get("total_rounds", "1")),
                    "user_team_id": user_tid,
                    "cup_name": meta.get("cup_name", "Copa Nacional"),
                    "transfer_window_open": meta.get("transfer_window_open") == "true",
                    "season_finished": meta.get("season_finished") == "true",
                    "last_sync_at": meta.get("last_sync_at", ""),
                    "edit_path": edit_path,
                    "game_dir": game_dir,
                    "game_dirs": detected.get("game_dirs", []),
                    "emblem_sig": emblem_sig,
                    "pes2013_running": is_pes2013_running(),
                    "backup_exists": bool(edit_path and os.path.isfile(edit_path + ".pes13manager-original")),
                    "session_active": membridge.load_active_session() is not None,
                    "live_match": membridge.get_live_or_captured_match(),
                    "kitserver_mlplus": kitserver_mlplus_status(game_dir),
                    "direct_mode": meta.get("direct_mode", "auto"),
                    "direct_auto_nav": meta.get("direct_auto_nav", "true") == "true",
                },
                "features": features,
                "divisions": divs,
                "user_team": user_team,
                "user_division_id": user_div_id,
                "next_fixture": next_fixture,
                "current_fixtures": current_fixtures,
                "standings": standings,
                "top_scorers": top_scorers,
                "news": news,
                "alerts": alerts,
            })
            return

        if sub == "standings":
            div_id = int(qs.get("division_id", ["1"])[0])
            st = engine.compute_standings(db, div_id, season)
            div = db.conn.execute("SELECT * FROM divisions WHERE id = ?", (div_id,)).fetchone()
            # Cup bracket fixtures
            cup_rows = db.conn.execute(
                "SELECT * FROM fixtures WHERE season = ? AND comp_type IN ('cup', 'playoff') ORDER BY round_num ASC, id ASC",
                (season,),
            ).fetchall()
            # Leaders
            scorers = [dict(r) for r in db.conn.execute(
                "SELECT p.player_id, p.name, p.reg_pos, p.ovr, p.goals, p.assists, p.matches_played, t.team_id, t.name AS team_name "
                "FROM players p JOIN teams t ON p.team_id = t.team_id WHERE t.division_id = ? AND p.goals > 0 "
                "ORDER BY p.goals DESC, p.assists DESC LIMIT 20", (div_id,)
            ).fetchall()]
            assisters = [dict(r) for r in db.conn.execute(
                "SELECT p.player_id, p.name, p.reg_pos, p.ovr, p.goals, p.assists, p.matches_played, t.team_id, t.name AS team_name "
                "FROM players p JOIN teams t ON p.team_id = t.team_id WHERE t.division_id = ? AND p.assists > 0 "
                "ORDER BY p.assists DESC, p.goals DESC LIMIT 20", (div_id,)
            ).fetchall()]
            cards = [dict(r) for r in db.conn.execute(
                "SELECT p.player_id, p.name, p.reg_pos, p.yellow_cards, p.red_cards, p.suspended_rounds, t.team_id, t.name AS team_name "
                "FROM players p JOIN teams t ON p.team_id = t.team_id WHERE t.division_id = ? AND (p.yellow_cards > 0 OR p.red_cards > 0 OR p.suspended_rounds > 0) "
                "ORDER BY p.suspended_rounds DESC, p.red_cards DESC, p.yellow_cards DESC LIMIT 25", (div_id,)
            ).fetchall()]
            history = [dict(r) for r in db.conn.execute("SELECT * FROM season_history ORDER BY season DESC, division_id ASC").fetchall()]
            self._send_json({
                "division": dict(div) if div else None,
                "divisions": db.get_divisions(),
                "standings": st,
                "cup_fixtures": _enrich_fixtures(db, cup_rows),
                "scorers": scorers,
                "assisters": assisters,
                "cards": cards,
                "history": history,
            })
            return

        if sub == "fixtures":
            round_filter = qs.get("round", [""])[0]
            team_filter = qs.get("team_id", [""])[0]
            comp_filter = qs.get("comp_type", [""])[0]
            sql = "SELECT * FROM fixtures WHERE season = ?"
            params: List[Any] = [season]
            if round_filter.isdigit():
                sql += " AND round_num = ?"
                params.append(int(round_filter))
            if team_filter.isdigit() and int(team_filter) > 0:
                sql += " AND (home_team_id = ? OR away_team_id = ?)"
                params.extend([int(team_filter), int(team_filter)])
            if comp_filter:
                sql += " AND comp_type = ?"
                params.append(comp_filter)
            sql += " ORDER BY round_num ASC, comp_type ASC, comp_id ASC, id ASC"
            rows = db.conn.execute(sql, params).fetchall()
            rounds = [r["round_num"] for r in db.conn.execute(
                "SELECT DISTINCT round_num FROM fixtures WHERE season = ? ORDER BY round_num ASC", (season,)
            ).fetchall()]
            self._send_json({
                "current_round": cur_round,
                "rounds": rounds,
                "fixtures": _enrich_fixtures(db, rows),
            })
            return

        if sub.startswith("fixture/"):
            fid = int(sub.split("/")[1])
            row = db.conn.execute("SELECT * FROM fixtures WHERE id = ?", (fid,)).fetchone()
            if not row:
                raise FileNotFoundError("Partido no encontrado")
            fix = _enrich_fixtures(db, [row])[0]
            events = [dict(r) for r in db.conn.execute(
                "SELECT e.*, p.name AS player_name, ap.name AS assist_name "
                "FROM match_events e "
                "LEFT JOIN players p ON e.player_id = p.player_id "
                "LEFT JOIN players ap ON e.assist_player_id = ap.player_id "
                "WHERE e.fixture_id = ? ORDER BY e.minute ASC, e.id ASC",
                (fid,),
            ).fetchall()]
            home_squad = db.get_squad(fix["home_team_id"])
            away_squad = db.get_squad(fix["away_team_id"])
            self._send_json({
                "fixture": fix,
                "events": events,
                "home_squad": home_squad,
                "away_squad": away_squad,
            })
            return

        if sub == "squad":
            tid = int(qs.get("team_id", [str(user_tid or 0)])[0])
            if not tid:
                first_t = db.conn.execute("SELECT team_id FROM teams WHERE division_id > 0 ORDER BY name LIMIT 1").fetchone()
                tid = first_t["team_id"] if first_t else 0
            team = db.get_team(tid)
            if not team:
                raise FileNotFoundError("Equipo no encontrado")
            squad = db.get_squad(tid)
            all_div_teams = [
                dict(r) for r in db.conn.execute(
                    "SELECT team_id, name, abbr, division_id, is_user FROM teams WHERE division_id > 0 ORDER BY division_id, name"
                ).fetchall()
            ]
            formation = engine._normalize_formation(json.loads(team["formation_json"] or "[]"))
            formation_labeled = [
                {
                    "slot": i,
                    "role": slot[0],
                    "pos": ROLE_TO_POS.get(slot[0], "CMF"),
                    "depth": slot[1],
                    "width": slot[2],
                    "arrows": slot[3],
                    "emphasis": slot[4],
                    "marking": slot[5],
                }
                for i, slot in enumerate(formation[:11])
            ]
            strat = json.loads(team["strategy_json"] or "[]")
            if len(strat) < 7:
                strat = [60, 55, 50, 55, 55, 50, 50]
            takers = json.loads(team["takers_json"] or "[]")
            if len(takers) < 7:
                takers = [0, 0, 0, 0, 0, 0, 0]
            self._send_json({
                "team": team,
                "squad": squad,
                "formation": formation_labeled,
                "shape": formation_shape(formation),
                "strategy": strat[:7],
                "takers": takers[:7],
                "presets": list(FORMATION_PRESETS.keys()),
                "positions_list": list(POS),
                "teams_list": all_div_teams,
                "is_editable": (tid == user_tid) or (user_tid == 0),
                "abilities_es": list(ABIL_ES),
            })
            return

        if sub == "transfers":
            q = (qs.get("q", [""])[0] or "").strip()
            pos = (qs.get("pos", [""])[0] or "").strip()
            min_ovr = int(qs.get("min_ovr", ["60"])[0] or 60)
            max_age = int(qs.get("max_age", ["45"])[0] or 45)
            free_only = qs.get("free_only", ["0"])[0] == "1"

            sql = (
                "SELECT p.player_id, p.name, p.reg_pos, p.age, p.ovr, p.market_value, p.wage, p.contract_years, "
                "p.team_id, COALESCE(t.name, 'Agente Libre') AS team_name "
                "FROM players p LEFT JOIN teams t ON p.team_id = t.team_id "
                "WHERE p.team_id != ? AND p.ovr >= ? AND p.age <= ?"
            )
            params = [user_tid, min_ovr, max_age]
            if q:
                sql += " AND (p.name LIKE ? OR t.name LIKE ?)"
                params.extend([f"%{q}%", f"%{q}%"])
            if pos:
                sql += " AND p.reg_pos = ?"
                params.append(pos)
            if free_only:
                sql += " AND p.team_id = 0"
            sql += " ORDER BY p.ovr DESC, p.age ASC LIMIT 80"
            players = [dict(r) for r in db.conn.execute(sql, params).fetchall()]
            recent = [dict(r) for r in db.conn.execute("SELECT * FROM transfers ORDER BY id DESC LIMIT 30").fetchall()]
            user_team = db.get_team(user_tid) if user_tid else None
            self._send_json({
                "window_open": meta.get("transfer_window_open") == "true",
                "enabled": bool(features.get("transfers")),
                "budget": user_team["budget"] if user_team else 0,
                "players": players,
                "recent_transfers": recent,
            })
            return

        if sub == "pes/live_match":
            snap = membridge.get_live_or_captured_match()
            if not snap:
                self._send_json({"available": False, "message": "No hay ningún partido activo o capturado en PES 2013."})
                return
            h_tid = snap["home_team_id"]
            a_tid = snap["away_team_id"]
            pes_running = membridge.is_pes2013_running()
            ht = db.get_team(h_tid)
            at = db.get_team(a_tid)
            h_sq = db.get_squad(h_tid) if ht else []
            a_sq = db.get_squad(a_tid) if at else []

            # Build minute lookup by player_id from recent_goals
            min_by_pid: Dict[int, List[int]] = {}
            for rg in snap.get("recent_goals") or []:
                min_by_pid.setdefault(rg["player_id"], []).append(rg["minute"])

            events: List[Dict[str, Any]] = []
            for tid, sq, slots_info in ((h_tid, h_sq, snap.get("home_slots", [])), (a_tid, a_sq, snap.get("away_slots", []))):
                assisters_pool: List[int] = []
                for s in slots_info:
                    if s["slot"] < len(sq) and s["assists"] > 0:
                        assisters_pool.extend([sq[s["slot"]]["player_id"]] * s["assists"])
                for s in slots_info:
                    if s["slot"] >= len(sq):
                        continue
                    p = sq[s["slot"]]
                    for g_i in range(s.get("goals", 0)):
                        m_list = min_by_pid.get(p["player_id"])
                        minute = m_list.pop() if m_list else min(90, 20 + len(events) * 18)
                        assist_pid = 0
                        for idx_a, cand in enumerate(assisters_pool):
                            if cand != p["player_id"]:
                                assist_pid = assisters_pool.pop(idx_a)
                                break
                        events.append({
                            "minute": minute,
                            "event_type": "goal",
                            "team_id": tid,
                            "player_id": p["player_id"],
                            "player_name": p["name"],
                            "assist_player_id": assist_pid,
                        })
                    for _ in range(s.get("yellows", 0)):
                        events.append({
                            "minute": 60,
                            "event_type": "yellow",
                            "team_id": tid,
                            "player_id": p["player_id"],
                            "player_name": p["name"],
                            "assist_player_id": 0,
                        })
                    for _ in range(s.get("reds", 0)):
                        events.append({
                            "minute": 75,
                            "event_type": "red",
                            "team_id": tid,
                            "player_id": p["player_id"],
                            "player_name": p["name"],
                            "assist_player_id": 0,
                        })
            events.sort(key=lambda e: e["minute"])
            self._send_json({
                "available": True, "pes_running": pes_running, 
                "live": snap.get("live", False),
                "captured_at": snap.get("captured_at", ""),
                "home_team_id": h_tid,
                "away_team_id": a_tid,
                "home_name": ht["name"] if ht else f"Team {h_tid}",
                "away_name": at["name"] if at else f"Team {a_tid}",
                "home_goals": snap["home_goals"],
                "away_goals": snap["away_goals"],
                "home_shots": snap["home_shots"],
                "away_shots": snap["away_shots"],
                "home_possession": snap["home_possession"],
                "events": events,
            })
            return

        if sub == "finances":
            user_team = db.get_team(user_tid) if user_tid else None
            squad = db.get_squad(user_tid) if user_tid else []
            wage_total = sum(p["wage"] for p in squad)
            ledger = [dict(r) for r in db.conn.execute(
                "SELECT * FROM finances WHERE team_id = ? ORDER BY id DESC LIMIT 50", (user_tid,)
            ).fetchall()]
            self._send_json({
                "enabled": bool(features.get("finances")),
                "team": user_team,
                "wage_total": wage_total,
                "squad_contracts": [
                    {
                        "player_id": p["player_id"], "name": p["name"], "reg_pos": p["reg_pos"],
                        "age": p["age"], "ovr": p["ovr"], "wage": p["wage"],
                        "contract_years": p["contract_years"], "market_value": p["market_value"],
                        "loan_from_team_id": p["loan_from_team_id"],
                    }
                    for p in squad
                ],
                "ledger": ledger,
            })
            return

        self._send_json({"error": f"Subruta GET desconocida: {sub}"}, status=404)

    # -------------------------------------------------- POST API
    def _handle_api_post(self, path: str, body: Dict[str, Any]) -> None:
        if path == "/api/careers":
            res = engine.create_career(body)
            self._send_json(res, status=201)
            return

        if path == "/api/system/launch_pes":
            cfg = load_config()
            game_dir = body.get("game_dir") or cfg.get("game_dir") or autodetect_paths()["game_dir"]
            ok, msg = launch_pes2013(game_dir)
            self._send_json({"ok": ok, "message": msg}, status=200 if ok else 400)
            return

        if path == "/api/system/restore_editbin":
            cfg = load_config()
            edit_path = body.get("edit_path") or cfg.get("edit_path") or str(autodetect_paths()["edit_path"])
            if membridge.load_active_session():
                ok, msg = membridge.restore_session(reason="botón restaurar")
            else:
                ok, msg = restore_original_editbin(edit_path)
            _EDIT_CACHE.pop(edit_path, None)
            self._send_json({"ok": ok, "message": msg}, status=200 if ok else 400)
            return

        parts = [p for p in path.split("/") if p]
        if len(parts) >= 4 and parts[0] == "api" and parts[1] == "careers":
            cid = parts[2]
            sub = "/".join(parts[3:])
            db = _open_career(cid)
            try:
                self._handle_career_post(db, sub, body)
            finally:
                db.close()
            return

        self._send_json({"error": "Endpoint POST no encontrado"}, status=404)

    def _handle_career_post(self, db: CareerDB, sub: str, body: Dict[str, Any]) -> None:
        if sub == "match/record":
            fid = int(body["fixture_id"])
            res = engine.record_match_result(
                db=db,
                fixture_id=fid,
                home_goals=int(body["home_goals"]),
                away_goals=int(body["away_goals"]),
                events=body.get("events") or [],
                home_pen=int(body["home_pen"]) if body.get("home_pen") not in (None, "") else None,
                away_pen=int(body["away_pen"]) if body.get("away_pen") not in (None, "") else None,
                home_shots=int(body["home_shots"]) if body.get("home_shots") not in (None, "") else None,
                away_shots=int(body["away_shots"]) if body.get("away_shots") not in (None, "") else None,
                home_possession=int(body["home_possession"]) if body.get("home_possession") not in (None, "") else None,
                mvp_player_id=int(body["mvp_player_id"]) if body.get("mvp_player_id") else None,
                played_in_pes=bool(body.get("played_in_pes", True)),
            )
            db.commit()
            membridge.clear_captured_match()
            auto_adv = body.get("advance_round", True)
            adv_res = engine.advance_round(db) if auto_adv else None
            self._send_json({"ok": True, "fixture": res, "advanced": adv_res})
            return

        if sub == "match/simulate":
            fid = int(body["fixture_id"])
            res = engine.simulate_fixture(db, fid)
            db.commit()
            membridge.clear_captured_match()
            auto_adv = body.get("advance_round", True)
            adv_res = engine.advance_round(db) if auto_adv else None
            self._send_json({"ok": True, "fixture": res, "advanced": adv_res})
            return

        if sub == "round/advance":
            res = engine.advance_round(db)
            self._send_json({"ok": True, **res})
            return

        if sub == "season/next":
            res = engine.advance_to_next_season(db)
            self._send_json({"ok": True, **res})
            return

        if sub == "squad/swap":
            tid = int(body["team_id"])
            engine.swap_squad_players(db, tid, int(body["player_a"]), int(body["player_b"]))
            db.commit()
            self._send_json({"ok": True})
            return

        if sub == "squad/autopick":
            tid = int(body["team_id"])
            engine.auto_pick_xi(db, tid)
            db.commit()
            self._send_json({"ok": True})
            return

        if sub == "squad/formation":
            tid = int(body["team_id"])
            if "preset" in body:
                engine.apply_formation_preset(db, tid, body["preset"])
            elif "slot" in body:
                engine.update_formation_slot(
                    db,
                    tid,
                    int(body["slot"]),
                    depth=body.get("depth"),
                    width=body.get("width"),
                    pos_name=body.get("pos_name"),
                    arrows=body.get("arrows"),
                    emphasis=body.get("emphasis"),
                    marking=body.get("marking"),
                )
            db.commit()
            self._send_json({"ok": True})
            return

        if sub == "squad/strategy":
            tid = int(body["team_id"])
            engine.update_team_strategy(db, tid, body["sliders"])
            db.commit()
            self._send_json({"ok": True})
            return

        if sub == "squad/takers":
            tid = int(body["team_id"])
            engine.update_team_takers(db, tid, body["takers"])
            db.commit()
            self._send_json({"ok": True})
            return

        if sub == "squad/copy_tactics":
            tid = int(body["team_id"])
            src_tid = int(body["source_team_id"])
            engine.copy_tactics_from_team(db, tid, src_tid)
            db.commit()
            self._send_json({"ok": True})
            return

        if sub == "squad/number":
            pid = int(body["player_id"])
            num = max(1, min(99, int(body["shirt_number"])))
            db.conn.execute("UPDATE players SET shirt_number = ? WHERE player_id = ?", (num, pid))
            db.commit()
            self._send_json({"ok": True})
            return

        if sub == "transfers/offer":
            res = engine.make_transfer_offer(
                db,
                player_id=int(body["player_id"]),
                offer_fee=int(body.get("fee", 0)),
                offer_wage=int(body.get("wage", 50000)),
                kind=body.get("kind", "transfer"),
            )
            self._send_json(res)
            return

        if sub == "transfers/sell":
            res = engine.sell_player(db, int(body["player_id"]))
            self._send_json(res)
            return

        if sub == "contracts/renew":
            res = engine.renew_contract(db, int(body["player_id"]), int(body["years"]), int(body["wage"]))
            self._send_json(res)
            return

        if sub == "pes/sync":
            fid = int(body["fixture_id"]) if body.get("fixture_id") else None
            auto_restore = bool(body.get("auto_restore", True))
            res = engine.sync_to_editbin(db, fixture_id=fid, auto_restore=auto_restore)
            _EDIT_CACHE.pop(res["edit_path"], None)

            if body.get("launch_game"):
                game_dir = db.get_meta("game_dir") or ""
                direct_mode = db.get_meta("direct_mode", "auto") or "auto"
                auto_nav = db.get_meta("direct_auto_nav", "true") == "true"
                user_tid = int(db.get_meta("user_team_id", "0"))
                h_id = int(res.get("home_team_id") or 0)
                a_id = int(res.get("away_team_id") or 0)
                user_side = "away" if (user_tid and user_tid == a_id) else "home"

                ks_stat = kitserver_mlplus_status(game_dir)
                chosen_direct = "off"
                pad_by_dll = False
                if h_id > 0 and a_id > 0 and direct_mode != "off":
                    if direct_mode == "kitserver" or (direct_mode == "auto" and ks_stat["has_kitserver"]):
                        if not ks_stat["dll_installed"] or not ks_stat["config_enabled"] or ks_stat.get("dll_outdated"):
                            install_kitserver_mlplus(game_dir)
                        # the DLL pins the teams and drives the gamepad; the app sends the keyboard presses
                        pad_by_dll = auto_nav and membridge.is_gamepad_connected()
                        settings = os.path.join(os.path.dirname(os.path.dirname(res["edit_path"])), "settings.dat")
                        buttons = membridge.read_pad_buttons(settings)
                        write_kitserver_match_trigger(
                            game_dir, h_id, a_id, user_side=user_side, pad_nav=pad_by_dll,
                            pad_cross=buttons["cross"], pad_circle=buttons["circle"],
                        )
                        chosen_direct = "kitserver"
                    elif direct_mode in ("external", "auto"):
                        chosen_direct = "external"

                ok, msg = launch_pes2013(game_dir)
                if ok and chosen_direct != "off":
                    user_dir = os.path.dirname(os.path.dirname(res["edit_path"]))
                    membridge.start_external_direct_match(
                        h_id, a_id, user_side=user_side, auto_nav=auto_nav,
                        settings_path=os.path.join(user_dir, "settings.dat"),
                        log_path=os.path.join(game_dir, "kitserver", "log", "mlplus_nav.log"),
                        pad_by_dll=pad_by_dll,
                    )
                res["launch_ok"] = ok
                res["direct_used"] = chosen_direct
                res["launch_message"] = msg
            self._send_json(res)
            return

        if sub == "pes/kitserver_install":
            game_dir = db.get_meta("game_dir") or ""
            ok, msg = install_kitserver_mlplus(game_dir)
            self._send_json({"ok": ok, "message": msg, "status": kitserver_mlplus_status(game_dir)}, status=200 if ok else 400)
            return

        if sub == "pes/kitserver_uninstall":
            game_dir = db.get_meta("game_dir") or ""
            ok, msg = uninstall_kitserver_mlplus(game_dir)
            self._send_json({"ok": ok, "message": msg, "status": kitserver_mlplus_status(game_dir)}, status=200 if ok else 400)
            return

        if sub == "settings/direct":
            mode = body.get("direct_mode", "auto")
            if mode not in ("auto", "kitserver", "external", "off"):
                raise ValueError("Modo de salto directo inválido")
            db.set_meta("direct_mode", mode)
            db.set_meta("direct_auto_nav", bool(body.get("direct_auto_nav", False)))
            db.commit()
            self._send_json({"ok": True, "direct_mode": mode, "direct_auto_nav": bool(body.get("direct_auto_nav", False))})
            return

        if sub == "settings/paths":
            new_edit = (body.get("edit_path") or "").strip()
            new_game = (body.get("game_dir") or "").strip()
            if new_edit:
                if not os.path.isfile(new_edit):
                    raise ValueError(f"No existe el archivo EDIT.bin: {new_edit}")
                db.set_meta("edit_path", new_edit)
            if new_game:
                if not os.path.isdir(new_game):
                    raise ValueError(f"No existe la carpeta del juego: {new_game}")
                db.set_meta("game_dir", new_game)
            db.commit()
            cfg = load_config()
            if new_edit:
                cfg["edit_path"] = new_edit
            if new_game:
                cfg["game_dir"] = new_game
            save_config(cfg)
            sig = _get_extractor(db.get_meta("game_dir") or "").source_signature(db.get_meta("edit_path") or "")
            self._send_json({"ok": True, "edit_path": db.get_meta("edit_path"), "game_dir": db.get_meta("game_dir"), "emblem_sig": sig})
            return

        if sub == "settings/features":
            cur = db.get_features()
            for k in ("finances", "transfers", "fatigue", "injuries", "development", "suspensions"):
                if k in body:
                    cur[k] = bool(body[k])
            db.set_meta("features_json", cur)
            if cur.get("transfers"):
                season_total = int(db.get_meta("total_rounds", "30"))
                cur_r = int(db.get_meta("current_round", "1"))
                db.set_meta("transfer_window_open", engine._is_transfer_window_open(cur_r, season_total, cur))
            db.commit()
            self._send_json({"ok": True, "features": cur})
            return

        self._send_json({"error": f"Subruta POST desconocida: {sub}"}, status=404)


def _bind_server(host: str, port: int) -> ThreadingHTTPServer:
    try:
        return ThreadingHTTPServer((host, port), ManagerHandler)
    except OSError:
        return ThreadingHTTPServer((host, 0), ManagerHandler)


def run_server(host: str = "127.0.0.1", port: int = 8713, open_browser: bool = True, desktop_window: bool = False) -> None:
    recovered = membridge.recover_stale_session_on_startup()
    if recovered:
        print(f"[Master League+] {recovered}")
    srv = _bind_server(host, port)
    actual_port = srv.server_address[1]
    url = f"http://{host}:{actual_port}"
    print(f"Master League+ ejecutándose en {url}")
    if desktop_window:
        import threading

        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            import webview

            webview.create_window(
                "Master League+ — PES 2013",
                url,
                width=1360,
                height=860,
                min_size=(1040, 680),
            )
            webview.start(gui="edgechromium")
            srv.shutdown()
            membridge.restore_on_window_close()
            return
        except Exception as e:
            print(f"Aviso: no se pudo iniciar ventana WebView2 ({e}); abriendo en navegador...")
            import webbrowser
            webbrowser.open(url)
            try:
                t.join()
            except KeyboardInterrupt:
                srv.shutdown()
                membridge.restore_on_app_exit()
            return

    if open_browser:
        import threading
        import webbrowser

        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nCerrando Master League+...")
        srv.shutdown()
        membridge.restore_on_app_exit()
