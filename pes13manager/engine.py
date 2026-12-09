"""Core game engine for PES 2013 Manager: Liga/Copa Normal, Liga Máster, simulation, transfers & EDIT.bin sync."""

from __future__ import annotations

import json
import math
import os
import random
import time
from typing import Any, Dict, List, Optional, Tuple

from . import membridge
from .db import CareerDB, career_db_path, slugify
from .pes13_io import (
    ABIL,
    ABIL_ES,
    FORMATION_PRESETS,
    ROLE_TO_POS,
    SLOTS,
    EditBin,
    formation_shape,
    patch_option_bin_teams,
    role_for_position,
    update_role_lane,
)

# ------------------------------------------------------------------ Valuation & Helpers

def estimate_market_value(ovr: int, age: int) -> int:
    """Realistic market value in EUR based on PES 2013 OVR (40..99) and age."""
    base = max(0, ovr - 52)
    val = int(120_000 * (1.175 ** base))
    if age <= 21:
        val = int(val * 1.30)
    elif age <= 24:
        val = int(val * 1.15)
    elif age >= 34:
        val = int(val * 0.25)
    elif age >= 31:
        val = int(val * 0.45)
    elif age >= 29:
        val = int(val * 0.72)
    # Round nicely
    if val >= 1_000_000:
        return max(100_000, round(val / 100_000) * 100_000)
    return max(50_000, round(val / 25_000) * 25_000)


def estimate_wage(ovr: int, age: int) -> int:
    """Annual salary in EUR."""
    val = estimate_market_value(ovr, age)
    wage = max(40_000, int(val * 0.085))
    return round(wage / 5_000) * 5_000


def estimate_club_budget(avg_ovr: float, tier: int) -> Tuple[int, int]:
    """Returns (transfer_budget, annual_wage_budget) in EUR."""
    scale = max(1.0, (avg_ovr - 58.0) / 10.0)
    budget = int(2_000_000 * (2.6 ** scale))
    if tier >= 2:
        budget = int(budget * 0.45)
    budget = max(500_000, min(150_000_000, round(budget / 100_000) * 100_000))
    wage_budget = max(800_000, int(budget * 0.9))
    return budget, wage_budget


def role_to_pos_name(role_code: int) -> str:
    return ROLE_TO_POS.get(role_code, "CMF")


def position_group(pos: str) -> str:
    if pos == "GK":
        return "GK"
    if pos in ("CB", "CWP", "LB", "RB"):
        return "DEF"
    if pos in ("DMF", "CMF", "LMF", "RMF", "AMF"):
        return "MID"
    return "FWD"


def position_compatibility(player: Dict[str, Any], target_pos: str) -> float:
    reg = player["reg_pos"]
    if reg == target_pos:
        return 1.0
    try:
        compat = json.loads(player.get("positions_json") or "[]")
    except Exception:
        compat = []
    if target_pos in compat:
        return 0.95
    if target_pos == "GK" or reg == "GK":
        return 0.25
    if position_group(reg) == position_group(target_pos):
        return 0.85
    return 0.65


# ------------------------------------------------------------------ Schedule Generators

def generate_round_robin(team_ids: List[int], two_legs: bool = True, seed: Optional[int] = None) -> List[List[Tuple[int, int]]]:
    """Berger table round-robin generator with balanced Home/Away alternation."""
    rng = random.Random(seed)
    teams = list(team_ids)
    rng.shuffle(teams)
    has_bye = len(teams) % 2 == 1
    if has_bye:
        teams.append(0)  # 0 = bye
    n = len(teams)
    half = n // 2
    first_leg: List[List[Tuple[int, int]]] = []
    arr = list(teams)
    for r in range(n - 1):
        round_matches: List[Tuple[int, int]] = []
        for i in range(half):
            t1, t2 = arr[i], arr[n - 1 - i]
            if t1 == 0 or t2 == 0:
                continue
            # the fixed team alternates by round; every other pairing by table position
            if (r if i == 0 else i) % 2 == 0:
                round_matches.append((t1, t2))
            else:
                round_matches.append((t2, t1))
        first_leg.append(round_matches)
        arr = [arr[0]] + [arr[-1]] + arr[1:-1]

    if not two_legs:
        return first_leg
    second_leg = [[(away, home) for (home, away) in rnd] for rnd in first_leg]
    # start the return leg one round later so nobody plays three in a row at the turn
    return first_leg + second_leg[1:] + second_leg[:1]


def _venue_cost(timeline: List[bool]) -> int:
    """Penalty for consecutive home (True) or away games: two in a row is mild, three or more is bad."""
    cost, run = 0, 1
    for prev, cur in zip(timeline, timeline[1:]):
        run = run + 1 if cur == prev else 1
        if run > 1:
            cost += 1 if run == 2 else 20 * (run - 2)
    return cost


def rebalance_home_away(db: CareerDB) -> int:
    """Repairs league calendars made by the old generator (half a season away, half at home).

    Only unplayed matches change venue; pairings and rounds stay, and the two legs stay mirrored.
    Runs once per season. Returns the number of matches whose venue changed.
    """
    season = int(db.get_meta("season", "1") or 1)
    flag = f"venues_balanced_s{season}"
    if db.get_meta(flag):
        return 0
    rows = db.conn.execute(
        "SELECT id, comp_id, round_num, home_team_id, away_team_id, played FROM fixtures "
        "WHERE season = ? AND comp_type = 'league' ORDER BY round_num, id",
        (season,),
    ).fetchall()
    changed = 0
    for comp in sorted({r["comp_id"] for r in rows}):
        games = [dict(r) for r in rows if r["comp_id"] == comp]
        pairs: Dict[frozenset, List[Dict[str, Any]]] = {}
        by_team: Dict[int, List[Dict[str, Any]]] = {}
        for g in games:
            pairs.setdefault(frozenset((g["home_team_id"], g["away_team_id"])), []).append(g)
            by_team.setdefault(g["home_team_id"], []).append(g)
            by_team.setdefault(g["away_team_id"], []).append(g)

        def cost(team: int) -> int:
            return _venue_cost([g["home_team_id"] == team for g in by_team[team]])

        def flip(legs: List[Dict[str, Any]]) -> None:
            for g in legs:
                g["home_team_id"], g["away_team_id"] = g["away_team_id"], g["home_team_id"]

        if not any(cost(t) >= 60 for t in by_team):
            continue  # already reasonable
        original = {g["id"]: g["home_team_id"] for g in games}
        free = [(tuple(k), v) for k, v in pairs.items() if len(k) == 2 and not any(g["played"] for g in v)]
        if not free:
            continue
        rng = random.Random(season * 1000 + int(comp or 0))
        costs = {t: cost(t) for t in by_team}
        for step in range(60000):
            picks = [rng.choice(free)]
            if step % 2:
                picks.append(rng.choice(free))
                if picks[1] is picks[0]:
                    continue
            teams = {t for k, _ in picks for t in k}
            before = sum(costs[t] for t in teams)
            for _, legs in picks:
                flip(legs)
            after = {t: cost(t) for t in teams}
            if sum(after.values()) <= before:
                costs.update(after)
            else:
                for _, legs in picks:
                    flip(legs)
        for g in games:
            if g["home_team_id"] != original[g["id"]]:
                db.conn.execute(
                    "UPDATE fixtures SET home_team_id = ?, away_team_id = ? WHERE id = ?",
                    (g["home_team_id"], g["away_team_id"], g["id"]),
                )
                changed += 1
    db.set_meta(flag, "1")
    db.commit()
    return changed


def cup_round_label(num_teams: int) -> str:
    if num_teams <= 2:
        return "Final Copa"
    if num_teams <= 4:
        return "Semifinales Copa"
    if num_teams <= 8:
        return "Cuartos de Final Copa"
    if num_teams <= 16:
        return "Octavos de Final Copa"
    if num_teams <= 32:
        return "Dieciseisavos de Final Copa"
    return f"Ronda Preliminar Copa ({num_teams})"


# ------------------------------------------------------------------ Career Creation

def create_career(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Creates a brand-new SQLite career database from EDIT.bin."""
    edit_path = payload["edit_path"]
    game_dir = payload.get("game_dir", "")
    mode = payload.get("mode", "league")  # 'league' or 'master_league'
    career_name = (payload.get("name") or "Mi Master League+").strip()
    user_team_id = int(payload.get("user_team_id", 0))
    main_league_id = payload["main_league_id"]
    second_league_id = payload.get("second_league_id") or ""
    cup_name = (payload.get("cup_name") or "Copa Nacional").strip()

    default_ml = mode == "master_league"
    req_feat = payload.get("features") or {}
    features = {
        "finances": bool(req_feat.get("finances", default_ml)),
        "transfers": bool(req_feat.get("transfers", default_ml)),
        "fatigue": bool(req_feat.get("fatigue", default_ml)),
        "injuries": bool(req_feat.get("injuries", default_ml)),
        "development": bool(req_feat.get("development", default_ml)),
        "suspensions": bool(req_feat.get("suspensions", True)),
        "cup": bool(req_feat.get("cup", True)),
        "two_legs": bool(req_feat.get("two_legs", True)),
        "promotion_playoff": bool(req_feat.get("promotion_playoff", bool(second_league_id))),
        "relegation_count": int(req_feat.get("relegation_count", 2 if second_league_id else 0)),
        "yellow_limit": int(req_feat.get("yellow_limit", 5)),
        "start_year": int(req_feat.get("start_year", 2026)),
    }

    eb = EditBin(edit_path)
    all_leagues = {lg.id: lg for lg in eb.leagues()}
    if main_league_id not in all_leagues:
        raise ValueError("La liga principal seleccionada no existe en EDIT.bin")
    main_lg = all_leagues[main_league_id]
    second_lg = all_leagues.get(second_league_id) if second_league_id and second_league_id != main_league_id else None

    # Allow custom team subset in Liga normal if provided
    custom_main_ids = payload.get("main_team_ids")
    main_team_ids = [int(x) for x in custom_main_ids if int(x) in eb.teams] if custom_main_ids else list(main_lg.team_ids)
    if len(main_team_ids) < 4:
        raise ValueError("Se necesitan al menos 4 equipos en la liga principal.")

    second_team_ids: List[int] = []
    if second_lg:
        second_team_ids = [tid for tid in second_lg.team_ids if tid not in set(main_team_ids)]
        if len(second_team_ids) < 4:
            second_lg = None
            second_team_ids = []

    base_slug = slugify(career_name)
    career_id = base_slug
    idx = 2
    while os.path.isfile(career_db_path(career_id)):
        career_id = f"{base_slug}_{idx}"
        idx += 1

    db = CareerDB(career_db_path(career_id))
    try:
        start_year = features["start_year"]
        season_label = f"{start_year}/{str(start_year + 1)[-2:]}"

        db.set_meta("career_id", career_id)
        db.set_meta("name", career_name)
        db.set_meta("mode", mode)
        db.set_meta("season", 1)
        db.set_meta("season_label", season_label)
        db.set_meta("current_round", 1)
        db.set_meta("user_team_id", user_team_id)
        db.set_meta("edit_path", edit_path)
        db.set_meta("game_dir", game_dir)
        db.set_meta("cup_name", cup_name)
        db.set_meta("features_json", features)
        db.set_meta("transfer_window_open", True)
        db.set_meta("season_finished", False)
        db.set_meta("last_sync_at", "")

        rel_spots = features["relegation_count"] if second_lg else 0
        playoff_spots = 1 if (second_lg and features["promotion_playoff"]) else 0

        # Insert Divisions
        db.conn.execute(
            "INSERT INTO divisions(id, tier, name, pes_league_id, logo_entry, promotion_spots, relegation_spots, playoff_spots) "
            "VALUES (1, 1, ?, ?, ?, 0, ?, ?)",
            (main_lg.name, main_lg.id, main_lg.logo_entry, rel_spots, playoff_spots),
        )
        if second_lg:
            db.conn.execute(
                "INSERT INTO divisions(id, tier, name, pes_league_id, logo_entry, promotion_spots, relegation_spots, playoff_spots) "
                "VALUES (2, 2, ?, ?, ?, ?, 0, ?)",
                (second_lg.name, second_lg.id, second_lg.logo_entry, rel_spots, playoff_spots),
            )

        # Map team_id -> division_id
        team_div_map: Dict[int, int] = {tid: 1 for tid in main_team_ids}
        for tid in second_team_ids:
            team_div_map[tid] = 2

        # Insert ALL club teams from EDIT.bin (active divisions get div 1/2, others get 0 for transfer market)
        player_club_map: Dict[int, Tuple[int, int, int]] = {}  # pid -> (team_id, slot, shirt_num)
        for tid, team in eb.teams.items():
            if team.s_idx is None or team.is_national():
                continue
            div_id = team_div_map.get(tid, 0)
            sq = eb.squad(team)
            ovrs = [eb.overall(pid) for pid, _ in sq if pid and pid in eb.pidx]
            avg_ovr = sum(ovrs) / len(ovrs) if ovrs else 65.0
            tier = div_id if div_id > 0 else 1
            budget, wage_budget = estimate_club_budget(avg_ovr, tier)
            prestige = max(20, min(99, int((avg_ovr - 52) * 2.5)))
            form_slots = eb.formation(team)
            strat = eb.strategy(team)
            takers = eb.takers(team)
            db.conn.execute(
                "INSERT INTO teams(team_id, division_id, name, abbr, color1, color2, budget, wage_budget, prestige, "
                "formation_name, formation_json, strategy_json, takers_json, is_user) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    tid, div_id, team.name(), team.abbr, team.color1, team.color2,
                    budget, wage_budget, prestige,
                    "Original PES",
                    json.dumps(form_slots),
                    json.dumps(strat),
                    json.dumps(takers),
                    1 if tid == user_team_id else 0,
                ),
            )
            # Prioritize active division teams when a player appears in multiple squads
            for slot_idx, (pid, num) in enumerate(sq):
                if not pid or pid not in eb.pidx:
                    continue
                if pid not in player_club_map or (div_id > 0 and team_div_map.get(player_club_map[pid][0], 0) == 0):
                    player_club_map[pid] = (tid, slot_idx, num or (slot_idx + 1))

        # Insert ALL players from EDIT.bin (active + external + free agents!)
        rng = random.Random(42)
        player_rows = []
        for pid in eb.pidx:
            tid, slot_idx, shirt_num = player_club_map.get(pid, (0, 99, 0))
            age = eb.player_age(pid)
            ovr = eb.overall(pid)
            val = estimate_market_value(ovr, age)
            wage = estimate_wage(ovr, age)
            contract_yrs = rng.choice([1, 2, 2, 3, 3, 4]) if tid else 0
            player_rows.append((
                pid, tid, 0, 0, slot_idx, shirt_num,
                eb.player_name(pid) or f"Player {pid}",
                eb.shirt_name(pid),
                eb.reg_pos(pid),
                json.dumps(eb.positions(pid)),
                age,
                eb.player_height(pid),
                eb.get(pid, "weight") + 30 if eb.get(pid, "weight") < 50 else eb.get(pid, "weight"),
                eb.get(pid, "foot"),
                ovr, ovr,
                json.dumps(eb.abilities(pid)),
                100,  # stamina
                2,    # form (0=red down .. 4=red up; 2=green neutral)
                75,   # morale
                0, 0, 0, 0, 0, 0, 0, 0.0,
                contract_yrs, wage, val, 0, 0, 0,
            ))

        db.conn.executemany(
            "INSERT INTO players(player_id, team_id, loan_from_team_id, loan_seasons_left, squad_slot, shirt_number, "
            "name, shirt_name, reg_pos, positions_json, age, height, weight, foot, ovr, base_ovr, abilities_json, "
            "stamina, form, morale, injured_rounds, suspended_rounds, yellow_cards, red_cards, goals, assists, "
            "matches_played, rating_sum, contract_years, wage, market_value, growth_xp, for_sale, for_loan) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            player_rows,
        )

        # Generate Season 1 Fixtures (League Div 1 + Div 2 + National Cup)
        total_rounds = _generate_season_fixtures(db, 1)
        db.set_meta("total_rounds", total_rounds)

        user_team = db.get_team(user_team_id) if user_team_id else None
        mode_lbl = "Liga Máster" if mode == "master_league" else "Liga Normal"
        welcome_body = (
            f"¡Bienvenido a {career_name}! Has iniciado en modo {mode_lbl} ({season_label}) "
            f"con {user_team['name'] if user_team else 'control libre de la liga'}. "
            f"Calendario generado con {total_rounds} fechas."
        )
        db.add_news(1, 1, "club", f"Inicio de temporada {season_label}", welcome_body)
        if features["transfers"]:
            db.add_news(
                1, 1, "transfer", "Mercado de pases abierto",
                "La ventana de fichajes inicial está abierta durante las primeras 4 fechas de la temporada."
            )

        db.commit()
        return {"career_id": career_id, "name": career_name, "total_rounds": total_rounds}
    finally:
        db.close()


def _generate_season_fixtures(db: CareerDB, season: int) -> int:
    """Generates League (Div 1 + Div 2) and optional National Cup fixtures for `season`."""
    features = db.get_features()
    two_legs = bool(features.get("two_legs", True))
    divs = db.get_divisions()

    div_schedules: Dict[int, List[List[Tuple[int, int]]]] = {}
    max_league_rounds = 0
    for d in divs:
        tids = [t["team_id"] for t in db.get_teams_in_division(d["id"])]
        sched = generate_round_robin(tids, two_legs=two_legs, seed=season * 1009 + d["id"])
        div_schedules[d["id"]] = sched
        max_league_rounds = max(max_league_rounds, len(sched))

    # Determine cup rounds to interleave if cup is enabled
    cup_enabled = bool(features.get("cup", True))
    cup_teams: List[int] = []
    if cup_enabled:
        for d in divs:
            cup_teams.extend([t["team_id"] for t in db.get_teams_in_division(d["id"])])
        if len(cup_teams) < 4:
            cup_enabled = False

    # Power of 2 bracket size (e.g. 16 or 32)
    cup_slots: List[int] = []
    cup_round_indices: List[int] = []
    if cup_enabled:
        rng = random.Random(season * 7919)
        rng.shuffle(cup_teams)
        bracket = 4
        while bracket * 2 <= len(cup_teams) and bracket < 32:
            bracket *= 2
        cup_slots = cup_teams[:bracket]
        num_cup_rounds = int(math.log2(bracket))
        # Interleave cup rounds evenly throughout the season (starting around round 4)
        step = max(2, max_league_rounds // (num_cup_rounds + 1))
        for k in range(num_cup_rounds):
            cup_round_indices.append(min(max_league_rounds + k + 1, (k + 1) * step))

    # Build unified timeline of round_nums
    cup_set = set(cup_round_indices)
    total_slots = max_league_rounds + len(cup_round_indices)
    league_cursor = 0
    cup_cursor = 0
    first_cup_round_num = None
    cup_name = db.get_meta("cup_name", "Copa Nacional") or "Copa Nacional"

    for r_num in range(1, total_slots + 1):
        if r_num in cup_set and cup_cursor < len(cup_round_indices):
            if first_cup_round_num is None:
                first_cup_round_num = r_num
                # Seed Round 1 of the Cup immediately
                lbl = cup_round_label(len(cup_slots))
                for i in range(0, len(cup_slots), 2):
                    db.conn.execute(
                        "INSERT INTO fixtures(season, comp_type, comp_id, comp_name, round_num, round_label, home_team_id, away_team_id) "
                        "VALUES (?, 'cup', 99, ?, ?, ?, ?, ?)",
                        (season, cup_name, r_num, lbl, cup_slots[i], cup_slots[i + 1]),
                    )
            cup_cursor += 1
        elif league_cursor < max_league_rounds:
            for d in divs:
                sched = div_schedules[d["id"]]
                if league_cursor < len(sched):
                    for home_id, away_id in sched[league_cursor]:
                        db.conn.execute(
                            "INSERT INTO fixtures(season, comp_type, comp_id, comp_name, round_num, round_label, home_team_id, away_team_id) "
                            "VALUES (?, 'league', ?, ?, ?, ?, ?, ?)",
                            (season, d["id"], d["name"], r_num, f"Fecha {league_cursor + 1}", home_id, away_id),
                        )
            league_cursor += 1

    # Store upcoming cup round slots in meta so subsequent cup rounds get populated once the previous cup round finishes
    db.set_meta("cup_round_nums", cup_round_indices)
    db.set_meta("playoffs_generated", False)

    row = db.conn.execute("SELECT MAX(round_num) AS mx FROM fixtures WHERE season = ?", (season,)).fetchone()
    actual_max = max(row["mx"] or 1, max(cup_round_indices) if cup_round_indices else 1)
    return actual_max


# ------------------------------------------------------------------ Standings & Stats

def compute_standings(db: CareerDB, division_id: int, season: Optional[int] = None) -> List[Dict[str, Any]]:
    season = season or int(db.get_meta("season", "1"))
    teams = db.get_teams_in_division(division_id)
    table: Dict[int, Dict[str, Any]] = {}
    for t in teams:
        table[t["team_id"]] = {
            "team_id": t["team_id"],
            "name": t["name"],
            "abbr": t["abbr"],
            "color1": t["color1"],
            "is_user": bool(t["is_user"]),
            "pj": 0, "pg": 0, "pe": 0, "pp": 0,
            "gf": 0, "gc": 0, "dg": 0, "pts": 0,
            "form": [],
        }

    fixtures = db.conn.execute(
        "SELECT * FROM fixtures WHERE season = ? AND comp_type = 'league' AND comp_id = ? AND played = 1 "
        "ORDER BY round_num ASC, id ASC",
        (season, division_id),
    ).fetchall()

    h2h: Dict[Tuple[int, int], int] = {}
    for f in fixtures:
        hid, aid = f["home_team_id"], f["away_team_id"]
        hg, ag = f["home_goals"], f["away_goals"]
        if hid not in table or aid not in table:
            continue
        th, ta = table[hid], table[aid]
        th["pj"] += 1
        ta["pj"] += 1
        th["gf"] += hg
        th["gc"] += ag
        ta["gf"] += ag
        ta["gc"] += hg
        if hg > ag:
            th["pg"] += 1
            th["pts"] += 3
            th["form"].append("G")
            ta["pp"] += 1
            ta["form"].append("P")
            h2h[(hid, aid)] = h2h.get((hid, aid), 0) + 3
        elif hg < ag:
            ta["pg"] += 1
            ta["pts"] += 3
            ta["form"].append("G")
            th["pp"] += 1
            th["form"].append("P")
            h2h[(aid, hid)] = h2h.get((aid, hid), 0) + 3
        else:
            th["pe"] += 1
            th["pts"] += 1
            th["form"].append("E")
            ta["pe"] += 1
            ta["pts"] += 1
            ta["form"].append("E")
            h2h[(hid, aid)] = h2h.get((hid, aid), 0) + 1
            h2h[(aid, hid)] = h2h.get((aid, hid), 0) + 1

    rows = list(table.values())
    for r in rows:
        r["dg"] = r["gf"] - r["gc"]
        r["form"] = r["form"][-5:]

    rows.sort(key=lambda r: (-r["pts"], -r["dg"], -r["gf"], r["name"].lower()))
    for idx, r in enumerate(rows):
        r["pos"] = idx + 1
    return rows


# ------------------------------------------------------------------ Squad & Tactics Helpers

def auto_pick_xi(db: CareerDB, team_id: int) -> List[Dict[str, Any]]:
    """Reorders squad_slot 0..31 to pick the best available XI matching the team's 11 formation roles."""
    team = db.get_team(team_id)
    if not team:
        return []
    squad = db.get_squad(team_id)
    if not squad:
        return []
    try:
        formation = json.loads(team["formation_json"] or "[]")
    except Exception:
        formation = list(FORMATION_PRESETS["4-4-2"])
    if len(formation) < 11:
        formation = list(FORMATION_PRESETS["4-4-2"])

    available = [p for p in squad if p["injured_rounds"] == 0 and p["suspended_rounds"] == 0]
    unavailable = [p for p in squad if p["injured_rounds"] > 0 or p["suspended_rounds"] > 0]
    pool = list(available) if len(available) >= 11 else list(squad)
    chosen: List[Dict[str, Any]] = []
    used_ids = set()

    for slot_idx in range(min(11, len(pool))):
        role_code = formation[slot_idx][0]
        target_pos = role_to_pos_name(role_code)
        best_p = None
        best_score = -1.0
        for p in pool:
            if p["player_id"] in used_ids:
                continue
            compat = position_compatibility(p, target_pos)
            stamina_factor = 0.75 + 0.25 * (p["stamina"] / 100.0)
            form_bonus = (p["form"] - 2) * 1.5
            score = (p["ovr"] + form_bonus) * compat * stamina_factor
            if p["injured_rounds"] > 0 or p["suspended_rounds"] > 0:
                score -= 50.0
            if score > best_score:
                best_score = score
                best_p = p
        if best_p:
            chosen.append(best_p)
            used_ids.add(best_p["player_id"])

    rest = [p for p in available if p["player_id"] not in used_ids]
    rest.sort(key=lambda x: -x["ovr"])
    unavail_rest = [p for p in unavailable if p["player_id"] not in used_ids]
    unavail_rest.sort(key=lambda x: -x["ovr"])
    ordered = chosen + rest + unavail_rest

    for idx, p in enumerate(ordered):
        db.conn.execute("UPDATE players SET squad_slot = ? WHERE player_id = ?", (idx, p["player_id"]))
    return db.get_squad(team_id)


def swap_squad_players(db: CareerDB, team_id: int, player_a_id: int, player_b_id: int) -> None:
    pa = db.get_player(player_a_id)
    pb = db.get_player(player_b_id)
    if not pa or not pb or pa["team_id"] != team_id or pb["team_id"] != team_id:
        raise ValueError("Ambos jugadores deben pertenecer al mismo equipo.")
    db.conn.execute("UPDATE players SET squad_slot = ? WHERE player_id = ?", (pb["squad_slot"], player_a_id))
    db.conn.execute("UPDATE players SET squad_slot = ? WHERE player_id = ?", (pa["squad_slot"], player_b_id))


def _normalize_formation(raw_slots: List[Any]) -> List[List[int]]:
    """Normalizes any 3-tuple or 6-tuple formation list to 11 [role, depth, width, arrows, emphasis, marking]."""
    if not raw_slots or len(raw_slots) < 11:
        raw_slots = FORMATION_PRESETS["4-4-2"]
    out: List[List[int]] = []
    for i in range(11):
        s = raw_slots[i]
        role = int(s[0])
        depth = int(s[1])
        width = int(s[2])
        arrows = int(s[3]) if len(s) >= 4 else 0
        emph = int(s[4]) if len(s) >= 5 else (0 if role in (0, 1, 2, 3, 4, 7, 10, 12, 14) else (2 if role >= 29 else 1))
        mark = int(s[5]) if len(s) >= 6 else 255
        out.append([role, depth, width, arrows, emph, mark])
    return out


def apply_formation_preset(db: CareerDB, team_id: int, preset_name: str) -> None:
    if preset_name not in FORMATION_PRESETS:
        raise ValueError(f"Formación desconocida: {preset_name}")
    slots = _normalize_formation(FORMATION_PRESETS[preset_name])
    db.conn.execute(
        "UPDATE teams SET formation_name = ?, formation_json = ? WHERE team_id = ?",
        (preset_name, json.dumps(slots), team_id),
    )


def update_formation_slot(
    db: CareerDB,
    team_id: int,
    slot_index: int,
    depth: Optional[int] = None,
    width: Optional[int] = None,
    pos_name: Optional[str] = None,
    arrows: Optional[int] = None,
    emphasis: Optional[int] = None,
    marking: Optional[int] = None,
) -> List[List[int]]:
    team = db.get_team(team_id)
    if not team:
        raise ValueError("Equipo no encontrado")
    slots = _normalize_formation(json.loads(team["formation_json"] or "[]"))
    if not (0 <= slot_index <= 10):
        raise ValueError("Casillero fuera de rango (0..10)")

    cur = list(slots[slot_index])
    if slot_index >= 1:
        if depth is not None:
            cur[1] = max(3, min(48, int(depth)))
        if width is not None:
            cur[2] = max(4, min(96, int(width)))
        if pos_name is not None and pos_name != "GK":
            cur[0] = role_for_position(pos_name, cur[2])
        elif width is not None:
            cur[0] = update_role_lane(cur[0], cur[2])
    if arrows is not None:
        cur[3] = int(arrows) & 0xFF
    if emphasis is not None:
        cur[4] = max(0, min(2, int(emphasis)))
    if marking is not None:
        m = int(marking)
        cur[5] = m if (0 <= m <= 10) else 255

    slots[slot_index] = cur
    shape = formation_shape(slots)
    db.conn.execute(
        "UPDATE teams SET formation_name = ?, formation_json = ? WHERE team_id = ?",
        (shape, json.dumps(slots), team_id),
    )
    return slots


def update_team_strategy(db: CareerDB, team_id: int, sliders: List[int]) -> List[int]:
    if len(sliders) < 7:
        raise ValueError("Se requieren 7 valores de estrategia (0..100)")
    clean = [max(0, min(100, int(v))) for v in sliders[:7]]
    db.conn.execute("UPDATE teams SET strategy_json = ? WHERE team_id = ?", (json.dumps(clean), team_id))
    return clean


def update_team_takers(db: CareerDB, team_id: int, takers: List[int]) -> List[int]:
    if len(takers) < 7:
        raise ValueError("Se requieren 7 lanzadores/capitán (0..31)")
    clean = [max(0, min(31, int(v))) for v in takers[:7]]
    db.conn.execute("UPDATE teams SET takers_json = ? WHERE team_id = ?", (json.dumps(clean), team_id))
    return clean


def copy_tactics_from_team(db: CareerDB, dest_team_id: int, src_team_id: int) -> None:
    src = db.get_team(src_team_id)
    if not src:
        raise ValueError("Equipo origen no encontrado")
    slots = _normalize_formation(json.loads(src["formation_json"] or "[]"))
    shape = formation_shape(slots)
    db.conn.execute(
        "UPDATE teams SET formation_name = ?, formation_json = ?, strategy_json = ? WHERE team_id = ?",
        (shape, json.dumps(slots), src["strategy_json"], dest_team_id),
    )


# ------------------------------------------------------------------ Match Simulation & Recording

def _team_match_strength(db: CareerDB, team_id: int, is_home: bool) -> Tuple[float, float, float, List[Dict[str, Any]]]:
    squad = db.get_squad(team_id)
    xi = [p for p in squad if p["injured_rounds"] == 0 and p["suspended_rounds"] == 0][:11]
    if len(xi) < 11:
        xi = squad[:11]
    if not xi:
        return 65.0, 65.0, 65.0, []

    att_vals, mid_vals, def_vals = [], [], []
    for p in xi:
        eff = p["ovr"] * (0.85 + 0.15 * (p["stamina"] / 100.0)) + (p["form"] - 2) * 1.4
        grp = position_group(p["reg_pos"])
        if grp == "FWD":
            att_vals.append(eff)
        elif grp == "MID":
            mid_vals.append(eff)
        else:
            def_vals.append(eff)
    avg_all = sum(p["ovr"] for p in xi) / len(xi)
    att = (sum(att_vals) / len(att_vals) if att_vals else avg_all) + (2.0 if is_home else 0.0)
    mid = (sum(mid_vals) / len(mid_vals) if mid_vals else avg_all) + (1.5 if is_home else 0.0)
    dfn = (sum(def_vals) / len(def_vals) if def_vals else avg_all) + (1.5 if is_home else 0.0)
    return att, mid, dfn, xi


def _poisson_goals(lam: float, rng: random.Random) -> int:
    lam = max(0.15, min(4.8, lam))
    L = math.exp(-lam)
    k = 0
    p = 1.0
    while p > L:
        k += 1
        p *= rng.random()
    return max(0, k - 1)


def _pick_weighted_player(players: List[Dict[str, Any]], weights: List[float], rng: random.Random, exclude_id: int = 0) -> Optional[Dict[str, Any]]:
    filtered = [(p, w) for p, w in zip(players, weights) if p["player_id"] != exclude_id and w > 0]
    if not filtered:
        return players[0] if players else None
    tot = sum(w for _, w in filtered)
    r = rng.random() * tot
    acc = 0.0
    for p, w in filtered:
        acc += w
        if acc >= r:
            return p
    return filtered[-1][0]


def simulate_fixture(db: CareerDB, fixture_id: int) -> Dict[str, Any]:
    """Simulates a single unplayed fixture realistically and applies all post-match effects."""
    fix = db.conn.execute("SELECT * FROM fixtures WHERE id = ?", (fixture_id,)).fetchone()
    if not fix:
        raise ValueError("Partido no encontrado")
    if fix["played"]:
        return dict(fix)

    hid, aid = fix["home_team_id"], fix["away_team_id"]
    # Auto-pick AI teams' XIs so they don't play injured/suspended players
    user_tid = int(db.get_meta("user_team_id", "0"))
    if hid != user_tid:
        auto_pick_xi(db, hid)
    if aid != user_tid:
        auto_pick_xi(db, aid)

    h_att, h_mid, h_def, h_xi = _team_match_strength(db, hid, is_home=True)
    a_att, a_mid, a_def, a_xi = _team_match_strength(db, aid, is_home=False)

    rng = random.Random()
    h_lam = 1.38 * math.exp((h_att + 0.35 * h_mid - a_def - 0.25 * a_mid) / 18.0)
    a_lam = 1.08 * math.exp((a_att + 0.35 * a_mid - h_def - 0.25 * h_mid) / 18.0)

    hg = _poisson_goals(h_lam, rng)
    ag = _poisson_goals(a_lam, rng)

    # Knockout tie-breaker (cup or single-leg playoff)
    h_pen = a_pen = None
    if fix["comp_type"] in ("cup", "playoff") and hg == ag:
        # Penalties
        h_pen = rng.randint(3, 5)
        a_pen = rng.randint(2, 5)
        if h_pen == a_pen:
            if rng.random() < 0.5:
                h_pen += 1
            else:
                a_pen += 1

    # Generate match events
    events: List[Dict[str, Any]] = []
    for side_tid, goals, xi in ((hid, hg, h_xi), (aid, ag, a_xi)):
        if not xi:
            continue
        goal_weights = []
        assist_weights = []
        for p in xi:
            g = position_group(p["reg_pos"])
            gw = 5.0 if g == "FWD" else (2.4 if g == "MID" else (0.55 if g == "DEF" else 0.02))
            aw = 2.6 if g == "FWD" else (4.2 if g == "MID" else (1.4 if g == "DEF" else 0.05))
            goal_weights.append(gw * (p["ovr"] / 70.0))
            assist_weights.append(aw * (p["ovr"] / 70.0))

        for _ in range(goals):
            scorer = _pick_weighted_player(xi, goal_weights, rng)
            assister = _pick_weighted_player(xi, assist_weights, rng, exclude_id=scorer["player_id"]) if rng.random() < 0.72 else None
            events.append({
                "minute": rng.randint(2, 92),
                "team_id": side_tid,
                "player_id": scorer["player_id"],
                "assist_player_id": assister["player_id"] if assister else 0,
                "event_type": "goal",
                "detail": "",
            })

        # Yellow & red cards
        for p in xi:
            card_prob = 0.14 if position_group(p["reg_pos"]) in ("DEF", "MID") else 0.07
            if rng.random() < card_prob:
                if rng.random() < 0.07:
                    events.append({
                        "minute": rng.randint(20, 89),
                        "team_id": side_tid,
                        "player_id": p["player_id"],
                        "assist_player_id": 0,
                        "event_type": "red",
                        "detail": "Roja directa",
                    })
                else:
                    events.append({
                        "minute": rng.randint(10, 90),
                        "team_id": side_tid,
                        "player_id": p["player_id"],
                        "assist_player_id": 0,
                        "event_type": "yellow",
                        "detail": "",
                    })

        # Injuries if enabled
        features = db.get_features()
        if features.get("injuries"):
            for p in xi:
                risk = 0.012 + (0.04 if p["stamina"] < 70 else 0.0)
                if rng.random() < risk:
                    dur = rng.choices([1, 2, 3, 5], weights=[45, 30, 18, 7])[0]
                    events.append({
                        "minute": rng.randint(12, 85),
                        "team_id": side_tid,
                        "player_id": p["player_id"],
                        "assist_player_id": 0,
                        "event_type": "injury",
                        "detail": str(dur),
                    })
                    break

    events.sort(key=lambda e: e["minute"])

    mid_diff = h_mid - a_mid
    h_poss = max(32, min(68, int(round(50 + mid_diff * 0.9 + rng.uniform(-5, 5)))))
    h_shots = max(hg + 1, int(round(hg * 2.5 + rng.randint(3, 10))))
    a_shots = max(ag + 1, int(round(ag * 2.5 + rng.randint(2, 9))))

    return record_match_result(
        db=db,
        fixture_id=fixture_id,
        home_goals=hg,
        away_goals=ag,
        events=events,
        home_pen=h_pen,
        away_pen=a_pen,
        home_shots=h_shots,
        away_shots=a_shots,
        home_possession=h_poss,
        played_in_pes=False,
    )


def record_match_result(
    db: CareerDB,
    fixture_id: int,
    home_goals: int,
    away_goals: int,
    events: List[Dict[str, Any]],
    home_pen: Optional[int] = None,
    away_pen: Optional[int] = None,
    home_shots: Optional[int] = None,
    away_shots: Optional[int] = None,
    home_possession: Optional[int] = None,
    mvp_player_id: Optional[int] = None,
    played_in_pes: bool = True,
) -> Dict[str, Any]:
    """Persists a match result (manual from PES 2013 or simulated), updates stats, fatigue, cards, development & finances."""
    fix = db.conn.execute("SELECT * FROM fixtures WHERE id = ?", (fixture_id,)).fetchone()
    if not fix:
        raise ValueError("Partido no encontrado")
    if fix["played"]:
        raise ValueError("Este partido ya fue registrado.")

    hid, aid = fix["home_team_id"], fix["away_team_id"]
    season = fix["season"]
    round_num = fix["round_num"]
    features = db.get_features()
    yellow_limit = int(features.get("yellow_limit", 5))
    user_tid = int(db.get_meta("user_team_id", "0"))

    # Determine lineups that played (top 11 slots)
    h_xi = db.get_squad(hid)[:11]
    a_xi = db.get_squad(aid)[:11]
    h_xi_ids = {p["player_id"] for p in h_xi}
    a_xi_ids = {p["player_id"] for p in a_xi}

    # Pick MVP if not provided
    if not mvp_player_id:
        scorer_counts: Dict[int, int] = {}
        for ev in events:
            if ev["event_type"] in ("goal", "penalty_goal"):
                scorer_counts[ev["player_id"]] = scorer_counts.get(ev["player_id"], 0) + 2
            if ev.get("assist_player_id"):
                scorer_counts[ev["assist_player_id"]] = scorer_counts.get(ev["assist_player_id"], 0) + 1
        if scorer_counts:
            mvp_player_id = max(scorer_counts.items(), key=lambda kv: kv[1])[0]
        else:
            win_xi = h_xi if home_goals >= away_goals else a_xi
            mvp_player_id = win_xi[0]["player_id"] if win_xi else 0

    db.conn.execute(
        "UPDATE fixtures SET played = 1, home_goals = ?, away_goals = ?, home_pen = ?, away_pen = ?, "
        "home_shots = ?, away_shots = ?, home_possession = ?, mvp_player_id = ?, played_in_pes = ? WHERE id = ?",
        (
            int(home_goals), int(away_goals), home_pen, away_pen,
            home_shots, away_shots, home_possession, mvp_player_id or 0,
            1 if played_in_pes else 0, fixture_id,
        ),
    )

    # Save events & update player stats
    scorer_events_by_pid: Dict[int, int] = {}
    assist_events_by_pid: Dict[int, int] = {}
    for ev in events:
        etype = ev["event_type"]
        pid = int(ev.get("player_id") or 0)
        apid = int(ev.get("assist_player_id") or 0)
        tid = int(ev.get("team_id") or 0)
        minute = int(ev.get("minute") or 45)
        detail = str(ev.get("detail") or "")
        if not pid:
            continue
        db.conn.execute(
            "INSERT INTO match_events(fixture_id, minute, team_id, player_id, assist_player_id, event_type, detail) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (fixture_id, minute, tid, pid, apid, etype, detail),
        )
        if etype in ("goal", "penalty_goal"):
            db.conn.execute("UPDATE players SET goals = goals + 1 WHERE player_id = ?", (pid,))
            scorer_events_by_pid[pid] = scorer_events_by_pid.get(pid, 0) + 1
            if apid:
                db.conn.execute("UPDATE players SET assists = assists + 1 WHERE player_id = ?", (apid,))
                assist_events_by_pid[apid] = assist_events_by_pid.get(apid, 0) + 1
        elif etype == "yellow":
            db.conn.execute("UPDATE players SET yellow_cards = yellow_cards + 1 WHERE player_id = ?", (pid,))
            if features.get("suspensions", True):
                p = db.get_player(pid)
                if p and p["yellow_cards"] > 0 and (p["yellow_cards"] % yellow_limit == 0):
                    db.conn.execute(
                        "UPDATE players SET suspended_rounds = MAX(suspended_rounds, 1) WHERE player_id = ?", (pid,)
                    )
                    if tid == user_tid:
                        db.add_news(
                            season, round_num, "discipline",
                            f"Suspensión: {p['name']}",
                            f"{p['name']} alcanzó {p['yellow_cards']} tarjetas amarillas y se perderá el próximo partido."
                        )
        elif etype == "red":
            db.conn.execute("UPDATE players SET red_cards = red_cards + 1 WHERE player_id = ?", (pid,))
            if features.get("suspensions", True):
                db.conn.execute(
                    "UPDATE players SET suspended_rounds = MAX(suspended_rounds, 1) WHERE player_id = ?", (pid,)
                )
                if tid == user_tid:
                    p = db.get_player(pid)
                    if p:
                        db.add_news(
                            season, round_num, "discipline",
                            f"Expulsión: {p['name']}",
                            f"{p['name']} vio la tarjeta roja y queda suspendido para la próxima fecha."
                        )
        elif etype == "injury" and features.get("injuries"):
            dur = max(1, int(detail) if detail.isdigit() else 2)
            db.conn.execute("UPDATE players SET injured_rounds = MAX(injured_rounds, ?) WHERE player_id = ?", (dur, pid))
            if tid == user_tid:
                p = db.get_player(pid)
                if p:
                    db.add_news(
                        season, round_num, "injury",
                        f"Lesión: {p['name']} ({dur} fechas)",
                        f"Parte médico: {p['name']} estará fuera de las canchas por {dur} fechas."
                    )

    # Update matches_played, ratings, fatigue, morale & player development
    rng = random.Random(fixture_id * 31)
    for side_tid, xi, gf, ga in ((hid, h_xi, home_goals, away_goals), (aid, a_xi, away_goals, home_goals)):
        res_bonus = 0.45 if gf > ga else (0.0 if gf == ga else -0.35)
        morale_delta = 4 if gf > ga else (0 if gf == ga else -4)
        for p in xi:
            pid = p["player_id"]
            g_cnt = scorer_events_by_pid.get(pid, 0)
            a_cnt = assist_events_by_pid.get(pid, 0)
            rating = min(9.8, max(4.5, 6.4 + res_bonus + g_cnt * 0.9 + a_cnt * 0.55 + rng.uniform(-0.4, 0.5)))
            new_stamina = max(48, p["stamina"] - rng.randint(12, 22)) if features.get("fatigue") else 100
            new_morale = max(25, min(99, p["morale"] + morale_delta))
            new_form = max(0, min(4, p["form"] + (1 if rating >= 7.6 and rng.random() < 0.45 else (-1 if rating <= 5.6 and rng.random() < 0.45 else 0))))
            db.conn.execute(
                "UPDATE players SET matches_played = matches_played + 1, rating_sum = rating_sum + ?, "
                "stamina = ?, morale = ?, form = ? WHERE player_id = ?",
                (round(rating, 2), new_stamina, new_morale, new_form, pid),
            )
            # Development XP in Master League
            if features.get("development"):
                _apply_player_development(db, pid, p["age"], p["ovr"], rating, season, round_num, side_tid == user_tid)

        # Bench players recover stamina
        bench = db.get_squad(side_tid)[11:]
        for p in bench:
            if features.get("fatigue"):
                rec = min(100, p["stamina"] + 22)
                db.conn.execute("UPDATE players SET stamina = ? WHERE player_id = ?", (rec, p["player_id"]))

    # Finances (gate receipts + win/draw bonus)
    if features.get("finances"):
        for side_tid, is_home, gf, ga in ((hid, True, home_goals, away_goals), (aid, False, away_goals, home_goals)):
            if is_home:
                team = db.get_team(side_tid)
                gate = int(80_000 + (team["prestige"] if team else 50) * 4_500)
                if side_tid == user_tid:
                    db.add_finance(season, round_num, side_tid, "taquilla", gate, f"Recaudación local ({fix['round_label']})")
                else:
                    db.conn.execute("UPDATE teams SET budget = budget + ? WHERE team_id = ?", (gate, side_tid))
            if gf > ga:
                bonus = 180_000 if fix["comp_type"] == "cup" else 120_000
                if side_tid == user_tid:
                    db.add_finance(season, round_num, side_tid, "premio", bonus, f"Premio por victoria ({fix['round_label']})")
                else:
                    db.conn.execute("UPDATE teams SET budget = budget + ? WHERE team_id = ?", (bonus, side_tid))
            elif gf == ga:
                bonus = 45_000
                if side_tid == user_tid:
                    db.add_finance(season, round_num, side_tid, "premio", bonus, f"Premio por empate ({fix['round_label']})")
                else:
                    db.conn.execute("UPDATE teams SET budget = budget + ? WHERE team_id = ?", (bonus, side_tid))

    # News for user's match
    if hid == user_tid or aid == user_tid:
        ht = db.get_team(hid)
        at = db.get_team(aid)
        pen_txt = f" (Pen: {home_pen}-{away_pen})" if home_pen is not None else ""
        src_txt = "Jugado en PES 2013" if played_in_pes else "Simulado"
        db.add_news(
            season, round_num, "match",
            f"{ht['name']} {home_goals}-{away_goals} {at['name']}{pen_txt}",
            f"{fix['comp_name']} · {fix['round_label']} ({src_txt}).",
        )

    return dict(db.conn.execute("SELECT * FROM fixtures WHERE id = ?", (fixture_id,)).fetchone())


# Position-focused PES 2013 ability indices (0..25, matching pes13_io.ABIL)
_POS_KEY_ABILS: Dict[str, Tuple[int, ...]] = {
    "GK": (25, 1, 6, 20, 2, 24, 21),                  # GK, Def, Resp, Jump, Bal, Ment, Tmw
    "DEF": (1, 5, 2, 6, 19, 20, 21, 24, 10, 12),      # Def, DefAw, Bal, Resp, Hdr, Jmp, Tmw, Ment, SP, LP
    "MID": (10, 11, 12, 13, 22, 8, 3, 21, 24, 16),    # SP/LP, Tech, Drib, Sta, Tmw, Ment, TacAw
    "FWD": (0, 14, 15, 8, 9, 6, 7, 22, 23, 24),       # Atk, ShA, ShP, Drib, Resp, Exp, Tech, AtkAw, Ment
}


def _apply_ability_delta(abilities: List[int], reg_pos: str, delta: int, focus: str = "balanced") -> List[int]:
    """Adjusts position-relevant PES 2013 abilities smoothly (delta in {-1, +1})."""
    if len(abilities) != 26:
        return abilities
    ab = list(abilities)
    grp = position_group(reg_pos)
    primary = set(_POS_KEY_ABILS.get(grp, _POS_KEY_ABILS["MID"]))
    if focus == "attack":
        primary.update((0, 14, 15, 8, 10, 22, 23, 24))
    elif focus == "defense":
        primary.update((1, 5, 6, 2, 20, 21, 24, 25 if grp == "GK" else 19))

    for idx in range(26):
        if idx in primary:
            ab[idx] = max(40, min(99, ab[idx] + delta))
        elif idx in (3, 16, 21, 24):  # Stamina, Tactical, Teamwork, Mentality drift gently
            ab[idx] = max(40, min(99, ab[idx] + delta))
    return ab


def _commit_player_ovr_change(
    db: CareerDB, p: Dict[str, Any], delta_ovr: int, new_xp: int, focus: str = "balanced"
) -> Optional[int]:
    """Applies a bounded OVR + ability shift to a player and recalculates market value. Returns new OVR or None."""
    base_ovr = int(p.get("base_ovr") or p["ovr"])
    min_ovr = max(46, base_ovr - 6)
    max_ovr = min(96, base_ovr + 7)
    new_ovr = max(min_ovr, min(max_ovr, int(p["ovr"]) + delta_ovr))
    if new_ovr == int(p["ovr"]):
        db.conn.execute("UPDATE players SET growth_xp = ? WHERE player_id = ?", (new_xp, p["player_id"]))
        return None
    actual_delta = 1 if new_ovr > int(p["ovr"]) else -1
    try:
        ab = json.loads(p["abilities_json"] or "[]")
        if len(ab) == 26:
            ab = _apply_ability_delta(ab, p["reg_pos"], actual_delta, focus=focus)
            db.conn.execute(
                "UPDATE players SET ovr = ?, abilities_json = ?, growth_xp = ?, market_value = ? WHERE player_id = ?",
                (new_ovr, json.dumps(ab), new_xp, estimate_market_value(new_ovr, p["age"]), p["player_id"]),
            )
        else:
            db.conn.execute(
                "UPDATE players SET ovr = ?, growth_xp = ?, market_value = ? WHERE player_id = ?",
                (new_ovr, new_xp, estimate_market_value(new_ovr, p["age"]), p["player_id"]),
            )
    except Exception:
        db.conn.execute("UPDATE players SET ovr = ?, growth_xp = ? WHERE player_id = ?", (new_ovr, new_xp, p["player_id"]))
    return new_ovr


def _apply_player_development(
    db: CareerDB, player_id: int, age: int, ovr: int, rating: float, season: int, round_num: int, is_user: bool
) -> None:
    p = db.get_player(player_id)
    if not p:
        return
    xp = int(p["growth_xp"] or 0)
    mp = int(p["matches_played"] or 0)
    avg_rating = (float(p["rating_sum"] or 0.0) / mp) if mp >= 4 else rating

    # Individual match & sustained season form XP (applies to BOTH user and AI players!)
    if age <= 23:
        xp += int((rating - 5.6) * 12)
        if mp >= 5 and avg_rating >= 7.0:
            xp += 6
    elif age <= 29:
        xp += int((rating - 6.35) * 9)
        if mp >= 6 and avg_rating >= 7.25:
            xp += 7
        elif mp >= 6 and avg_rating <= 5.95:
            xp -= 7
    elif age <= 31:
        xp += int((rating - 6.6) * 6)
        if mp >= 6 and avg_rating <= 6.0:
            xp -= 6
    else:
        xp -= int((age - 30) * 3)
        if rating >= 7.5:
            xp += 6  # Great form slows veteran decline

    delta_ovr = 0
    if xp >= 180:
        delta_ovr = 1
        xp -= 180
    elif xp <= -180:
        delta_ovr = -1
        xp += 180

    if delta_ovr != 0:
        new_ovr = _commit_player_ovr_change(db, p, delta_ovr, xp)
        if new_ovr is not None and is_user:
            verb = "sube" if delta_ovr > 0 else "baja"
            db.add_news(
                season, round_num, "development",
                f"Evolución: {p['name']} {verb} a {new_ovr} OVR",
                f"Por su rendimiento sostenido en cancha, {p['name']} ({age} años) cambió su media a {new_ovr}."
            )
    else:
        db.conn.execute("UPDATE players SET growth_xp = ? WHERE player_id = ?", (xp, player_id))


def _apply_team_consistency_evolution(db: CareerDB, season: int, round_num: int) -> None:
    """Applies sustained team-form evolution across ALL active clubs (especially AI rivals).

    Evaluates each club's last 6 league matches so only *consistent* runs (hot streaks or
    prolonged slumps, not 1-match luck) gradually lift or lower regular starters' stats.
    """
    if round_num < 5:
        return

    user_tid = int(db.get_meta("user_team_id", "0"))
    active_teams = db.conn.execute("SELECT * FROM teams WHERE division_id > 0").fetchall()
    news_posted = 0

    for t in active_teams:
        tid = t["team_id"]
        recent = db.conn.execute(
            "SELECT home_team_id, away_team_id, home_goals, away_goals FROM fixtures "
            "WHERE season = ? AND comp_type = 'league' AND played = 1 AND (home_team_id = ? OR away_team_id = ?) "
            "ORDER BY round_num DESC, id DESC LIMIT 6",
            (season, tid, tid),
        ).fetchall()
        if len(recent) < 5:
            continue

        pts = 0
        gf = 0
        ga = 0
        for f in recent:
            if f["home_team_id"] == tid:
                mg, og = f["home_goals"], f["away_goals"]
            else:
                mg, og = f["away_goals"], f["home_goals"]
            gf += mg
            ga += og
            pts += 3 if mg > og else (1 if mg == og else 0)

        n_m = len(recent)
        max_pts = n_m * 3
        ratio = pts / max_pts
        gf_pg = gf / n_m
        ga_pg = ga / n_m

        # Only trigger on genuinely consistent streaks (hot >= 72% pts OR slump <= 24% pts)
        if ratio >= 0.72:
            team_xp_base = 14 if ratio >= 0.85 else 9
            focus = "attack" if gf_pg >= 1.9 else ("defense" if ga_pg <= 0.75 else "balanced")
            # Nudge club prestige slightly upward on sustained dominance
            if round_num % 4 == 0:
                db.conn.execute("UPDATE teams SET prestige = MIN(99, prestige + 1) WHERE team_id = ?", (tid,))
        elif ratio <= 0.24:
            team_xp_base = -13 if ratio <= 0.12 else -8
            focus = "defense" if ga_pg >= 1.8 else ("attack" if gf_pg <= 0.6 else "balanced")
            if round_num % 4 == 0:
                db.conn.execute("UPDATE teams SET prestige = MAX(20, prestige - 1) WHERE team_id = ?", (tid,))
        else:
            continue

        # Affect regular starters (matches_played >= 4) of this club
        regulars = db.conn.execute(
            "SELECT * FROM players WHERE team_id = ? AND matches_played >= 4 ORDER BY squad_slot ASC LIMIT 14",
            (tid,),
        ).fetchall()

        changed_names: List[str] = []
        for row in regulars:
            p = dict(row)
            grp = position_group(p["reg_pos"])
            xp_delta = team_xp_base
            # Positional weighting: attackers benefit/suffer most from scoring streaks, GK/DEF from defensive runs
            if focus == "attack" and grp in ("FWD", "MID"):
                xp_delta = int(xp_delta * 1.25)
            elif focus == "defense" and grp in ("GK", "DEF"):
                xp_delta = int(xp_delta * 1.25)
            # Protect young players slightly from harsh drops, reward them more on hot runs
            if xp_delta > 0 and p["age"] <= 24:
                xp_delta = int(xp_delta * 1.2)
            elif xp_delta < 0 and p["age"] <= 21:
                xp_delta = int(xp_delta * 0.5)

            new_xp = int(p["growth_xp"] or 0) + xp_delta
            delta_ovr = 0
            if new_xp >= 180:
                delta_ovr = 1
                new_xp -= 180
            elif new_xp <= -180:
                delta_ovr = -1
                new_xp += 180

            if delta_ovr != 0:
                new_ovr = _commit_player_ovr_change(db, p, delta_ovr, new_xp, focus=focus)
                if new_ovr is not None:
                    changed_names.append(f"{p['name']} ({new_ovr})")
            else:
                db.conn.execute("UPDATE players SET growth_xp = ? WHERE player_id = ?", (new_xp, p["player_id"]))

        # Surface notable rival (or user) streak evolutions in the Press feed without spamming
        if changed_names and (tid == user_tid or news_posted < 2):
            sample = ", ".join(changed_names[:3])
            if team_xp_base > 0:
                db.add_news(
                    season, round_num, "development",
                    f"📈 Racha imparable de {t['name']} ({pts}/{max_pts} pts)",
                    f"El gran momento sostenido de {t['name']} impulsa la media de sus figuras: {sample}."
                )
            else:
                db.add_news(
                    season, round_num, "development",
                    f"📉 Crisis prolongada en {t['name']} ({pts}/{max_pts} pts)",
                    f"La mala racha sostenida de {t['name']} pasa factura a sus jugadores: {sample}."
                )
            if tid != user_tid:
                news_posted += 1


def advance_round(db: CareerDB) -> Dict[str, Any]:
    """Simulates all remaining unplayed fixtures in the current round, ticks injuries/suspensions/cup/playoffs, and advances."""
    season = int(db.get_meta("season", "1"))
    cur_round = int(db.get_meta("current_round", "1"))
    total_rounds = int(db.get_meta("total_rounds", "1"))
    features = db.get_features()

    unplayed = db.conn.execute(
        "SELECT id FROM fixtures WHERE season = ? AND round_num = ? AND played = 0",
        (season, cur_round),
    ).fetchall()

    sim_count = 0
    for row in unplayed:
        simulate_fixture(db, row["id"])
        sim_count += 1

    # Tick down injuries & suspensions across all teams & recover stamina slightly between matchweeks
    db.conn.execute("UPDATE players SET injured_rounds = MAX(0, injured_rounds - 1) WHERE injured_rounds > 0")
    db.conn.execute("UPDATE players SET suspended_rounds = MAX(0, suspended_rounds - 1) WHERE suspended_rounds > 0")
    if features.get("fatigue"):
        db.conn.execute("UPDATE players SET stamina = MIN(100, stamina + 10) WHERE team_id > 0")

    # Apply sustained team-consistency stat evolution for ALL clubs (every 2 rounds once >= 5 rounds played)
    if features.get("development") and cur_round >= 5 and cur_round % 2 == 0:
        _apply_team_consistency_evolution(db, season, cur_round)

    # Check if a Cup round just finished -> seed next Cup round!
    _check_cup_progression(db, season, cur_round)

    # AI transfers during open window
    next_round = cur_round + 1
    window_open = _is_transfer_window_open(next_round, total_rounds, features)
    db.set_meta("transfer_window_open", window_open)
    if features.get("transfers") and window_open:
        _run_ai_transfers(db, season, cur_round)

    # Check if all regular fixtures are done -> maybe generate Promotion Playoff
    remaining = db.conn.execute(
        "SELECT COUNT(*) AS c FROM fixtures WHERE season = ? AND played = 0", (season,)
    ).fetchone()["c"]

    if remaining == 0:
        if _maybe_generate_promotion_playoff(db, season, cur_round):
            next_round = cur_round + 1
            db.set_meta("current_round", next_round)
            db.set_meta("total_rounds", next_round)
            db.set_meta("season_finished", False)
        else:
            db.set_meta("season_finished", True)
            db.add_news(
                season, cur_round, "season",
                f"¡Fin de la Temporada {db.get_meta('season_label')}!",
                "Todos los partidos de la temporada se han completado. Revisa la tabla final y avanza a la siguiente temporada cuando estés listo."
            )
    else:
        # Advance to next round that has fixtures
        nxt = db.conn.execute(
            "SELECT MIN(round_num) AS nr FROM fixtures WHERE season = ? AND played = 0", (season,)
        ).fetchone()["nr"]
        db.set_meta("current_round", int(nxt or next_round))

    db.commit()
    return {
        "simulated_matches": sim_count,
        "current_round": int(db.get_meta("current_round", "1")),
        "season_finished": db.get_meta("season_finished") == "true",
        "transfer_window_open": window_open,
    }


def _is_transfer_window_open(round_num: int, total_rounds: int, features: Dict[str, Any]) -> bool:
    if not features.get("transfers"):
        return False
    mid = max(6, total_rounds // 2)
    return (1 <= round_num <= 4) or (mid <= round_num <= mid + 3)


def _check_cup_progression(db: CareerDB, season: int, finished_round: int) -> None:
    cup_fixtures = db.conn.execute(
        "SELECT * FROM fixtures WHERE season = ? AND comp_type = 'cup' AND round_num = ?",
        (season, finished_round),
    ).fetchall()
    if not cup_fixtures or any(f["played"] == 0 for f in cup_fixtures):
        return

    winners: List[int] = []
    for f in cup_fixtures:
        if f["home_goals"] > f["away_goals"]:
            winners.append(f["home_team_id"])
        elif f["away_goals"] > f["home_goals"]:
            winners.append(f["away_team_id"])
        else:
            winners.append(f["home_team_id"] if (f["home_pen"] or 0) >= (f["away_pen"] or 0) else f["away_team_id"])

    cup_name = db.get_meta("cup_name", "Copa Nacional") or "Copa Nacional"
    if len(winners) == 1:
        champ = db.get_team(winners[0])
        if champ:
            db.add_news(
                season, finished_round, "cup",
                f"🏆 ¡{champ['name']} campeón de {cup_name}!",
                f"{champ['name']} se coronó campeón de la {cup_name} en la temporada {db.get_meta('season_label')}."
            )
            if db.get_features().get("finances"):
                db.add_finance(season, finished_round, champ["team_id"], "premio", 1_500_000, f"Premio Campeón {cup_name}")
        return

    try:
        cup_rounds = json.loads(db.get_meta("cup_round_nums", "[]") or "[]")
    except Exception:
        cup_rounds = []
    next_cup_round = next((r for r in cup_rounds if r > finished_round), finished_round + 2)
    lbl = cup_round_label(len(winners))
    for i in range(0, len(winners) - 1, 2):
        db.conn.execute(
            "INSERT INTO fixtures(season, comp_type, comp_id, comp_name, round_num, round_label, home_team_id, away_team_id) "
            "VALUES (?, 'cup', 99, ?, ?, ?, ?, ?)",
            (season, cup_name, next_cup_round, lbl, winners[i], winners[i + 1]),
        )


def _maybe_generate_promotion_playoff(db: CareerDB, season: int, cur_round: int) -> bool:
    if db.get_meta("playoffs_generated") == "true":
        return False
    features = db.get_features()
    divs = db.get_divisions()
    if len(divs) < 2 or not features.get("promotion_playoff"):
        return False
    rel_n = int(divs[0]["relegation_spots"])
    st1 = compute_standings(db, 1, season)
    st2 = compute_standings(db, 2, season)
    if len(st1) <= rel_n or len(st2) <= rel_n:
        return False
    # Team just above direct relegation in Div 1 vs Team just below direct promotion in Div 2
    div1_playoff_team = st1[-(rel_n + 1)]
    div2_playoff_team = st2[rel_n]
    playoff_round = cur_round + 1
    db.conn.execute(
        "INSERT INTO fixtures(season, comp_type, comp_id, comp_name, round_num, round_label, home_team_id, away_team_id) "
        "VALUES (?, 'playoff', 100, 'Liguilla de Promoción', ?, 'Partido Único de Promoción', ?, ?)",
        (season, playoff_round, div1_playoff_team["team_id"], div2_playoff_team["team_id"]),
    )
    db.set_meta("playoffs_generated", True)
    db.add_news(
        season, playoff_round, "season",
        "Liguilla de Promoción definida",
        f"{div1_playoff_team['name']} ({divs[0]['name']}) enfrentará a {div2_playoff_team['name']} ({divs[1]['name']}) por un cupo en Primera División."
    )
    return True


# ------------------------------------------------------------------ Season Transition

def advance_to_next_season(db: CareerDB) -> Dict[str, Any]:
    """Closes current season: records history, promotes/relegates teams, ages players, returns loans, generates next season."""
    if db.get_meta("season_finished") != "true":
        raise ValueError("La temporada actual todavía tiene partidos pendientes.")

    season = int(db.get_meta("season", "1"))
    season_label = db.get_meta("season_label", f"Temporada {season}") or f"Temporada {season}"
    features = db.get_features()
    divs = db.get_divisions()
    user_tid = int(db.get_meta("user_team_id", "0"))

    # Cup winner
    cup_final = db.conn.execute(
        "SELECT * FROM fixtures WHERE season = ? AND comp_type = 'cup' AND played = 1 ORDER BY id DESC LIMIT 1",
        (season,),
    ).fetchone()
    cup_winner_name = ""
    if cup_final:
        w_id = (
            cup_final["home_team_id"]
            if (cup_final["home_goals"] > cup_final["away_goals"] or (cup_final["home_goals"] == cup_final["away_goals"] and (cup_final["home_pen"] or 0) >= (cup_final["away_pen"] or 0)))
            else cup_final["away_team_id"]
        )
        wt = db.get_team(w_id)
        cup_winner_name = wt["name"] if wt else ""

    # Compute promotion/relegation between Div 1 and Div 2
    promoted_ids: List[int] = []
    relegated_ids: List[int] = []
    standings_by_div: Dict[int, List[Dict[str, Any]]] = {}
    for d in divs:
        standings_by_div[d["id"]] = compute_standings(db, d["id"], season)

    if len(divs) >= 2:
        rel_n = int(divs[0]["relegation_spots"])
        st1 = standings_by_div[1]
        st2 = standings_by_div[2]
        if rel_n > 0:
            relegated_ids.extend([r["team_id"] for r in st1[-rel_n:]])
            promoted_ids.extend([r["team_id"] for r in st2[:rel_n]])

        # Playoff result
        po = db.conn.execute(
            "SELECT * FROM fixtures WHERE season = ? AND comp_type = 'playoff' AND played = 1 ORDER BY id DESC LIMIT 1",
            (season,),
        ).fetchone()
        if po:
            div1_tid, div2_tid = po["home_team_id"], po["away_team_id"]
            div2_won = (po["away_goals"] > po["home_goals"]) or (
                po["away_goals"] == po["home_goals"] and (po["away_pen"] or 0) > (po["home_pen"] or 0)
            )
            if div2_won:
                relegated_ids.append(div1_tid)
                promoted_ids.append(div2_tid)

    # Record season_history & end-of-season prizes
    for d in divs:
        st = standings_by_div[d["id"]]
        if not st:
            continue
        champ = st[0]
        runner = st[1]["name"] if len(st) > 1 else ""
        # Division top scorer
        top_sc = db.conn.execute(
            "SELECT p.name, p.goals FROM players p JOIN teams t ON p.team_id = t.team_id "
            "WHERE t.division_id = ? ORDER BY p.goals DESC, p.assists DESC LIMIT 1",
            (d["id"],),
        ).fetchone()
        prom_names = [db.get_team(tid)["name"] for tid in promoted_ids if db.get_team(tid)] if d["id"] == 2 else []
        rel_names = [db.get_team(tid)["name"] for tid in relegated_ids if db.get_team(tid)] if d["id"] == 1 else []

        db.conn.execute(
            "INSERT INTO season_history(season, season_label, division_id, division_name, champion_team_id, "
            "champion_name, runner_up_name, top_scorer_name, top_scorer_goals, cup_winner_name, promoted_json, relegated_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                season, season_label, d["id"], d["name"], champ["team_id"], champ["name"], runner,
                top_sc["name"] if top_sc else "", top_sc["goals"] if top_sc else 0,
                cup_winner_name if d["id"] == 1 else "",
                json.dumps(prom_names, ensure_ascii=False),
                json.dumps(rel_names, ensure_ascii=False),
            ),
        )

        # End-of-season prize money & annual wage deductions
        if features.get("finances"):
            n_teams = len(st)
            for idx, row in enumerate(st):
                tid = row["team_id"]
                base_prize = 4_000_000 if d["id"] == 1 else 1_200_000
                prize = int(base_prize * (n_teams - idx) / n_teams)
                if tid == user_tid:
                    db.add_finance(season, 99, tid, "premio_liga", prize, f"Premio posición #{idx + 1} en {d['name']}")
                else:
                    db.conn.execute("UPDATE teams SET budget = budget + ? WHERE team_id = ?", (prize, tid))

    # End-of-season consistency evolution across ALL clubs (champions, top scorers, promoted & relegated)
    if features.get("development"):
        _apply_end_of_season_evolution(db, season, standings_by_div, promoted_ids, relegated_ids)

    # Apply promotion / relegation swaps
    for tid in relegated_ids:
        db.conn.execute("UPDATE teams SET division_id = 2 WHERE team_id = ?", (tid,))
    for tid in promoted_ids:
        db.conn.execute("UPDATE teams SET division_id = 1 WHERE team_id = ?", (tid,))

    # Return expired loans
    loaned = db.conn.execute("SELECT * FROM players WHERE loan_from_team_id > 0").fetchall()
    for lp in loaned:
        left = lp["loan_seasons_left"] - 1
        if left <= 0:
            orig_tid = lp["loan_from_team_id"]
            next_slot = _next_free_slot(db, orig_tid)
            db.conn.execute(
                "UPDATE players SET team_id = ?, loan_from_team_id = 0, loan_seasons_left = 0, squad_slot = ? "
                "WHERE player_id = ?",
                (orig_tid, next_slot, lp["player_id"]),
            )
        else:
            db.conn.execute("UPDATE players SET loan_seasons_left = ? WHERE player_id = ?", (left, lp["player_id"]))

    # Age players +1, handle contract decrement, reset season counters
    db.conn.execute(
        "UPDATE players SET age = MIN(45, age + 1), goals = 0, assists = 0, matches_played = 0, rating_sum = 0.0, "
        "yellow_cards = 0, red_cards = 0, suspended_rounds = 0, injured_rounds = 0, stamina = 100, form = 2"
    )
    if features.get("transfers"):
        # Decrement contracts; non-user players auto-renew 85% of the time, 15% become free agents
        db.conn.execute("UPDATE players SET contract_years = MAX(0, contract_years - 1) WHERE team_id > 0")
        expiring_ai = db.conn.execute(
            "SELECT player_id, team_id, age FROM players WHERE team_id > 0 AND team_id != ? AND contract_years = 0",
            (user_tid,),
        ).fetchall()
        rng = random.Random(season * 999)
        for p in expiring_ai:
            if p["age"] >= 37 or rng.random() < 0.12:
                db.conn.execute("UPDATE players SET team_id = 0, squad_slot = 99 WHERE player_id = ?", (p["player_id"],))
            else:
                db.conn.execute("UPDATE players SET contract_years = ? WHERE player_id = ?", (rng.randint(2, 4), p["player_id"]))
        # User expiring contracts -> keep 1 year warning if not renewed rather than silently deleting them
        exp_user = db.conn.execute(
            "SELECT player_id, name FROM players WHERE team_id = ? AND contract_years = 0", (user_tid,)
        ).fetchall()
        for p in exp_user:
            db.conn.execute("UPDATE players SET contract_years = 1 WHERE player_id = ?", (p["player_id"],))
        if exp_user:
            names = ", ".join(p["name"] for p in exp_user[:5])
            db.add_news(
                season + 1, 1, "club", "Contratos prorrogados por urgencia",
                f"Estos jugadores estaban por vencer y aceptaron 1 año de prórroga automática (renuévalos en Finanzas): {names}."
            )

    # Start next season
    new_season = season + 1
    start_year = int(features.get("start_year", 2026)) + (new_season - 1)
    new_label = f"{start_year}/{str(start_year + 1)[-2:]}"
    db.set_meta("season", new_season)
    db.set_meta("season_label", new_label)
    db.set_meta("current_round", 1)
    db.set_meta("season_finished", False)
    db.set_meta("transfer_window_open", bool(features.get("transfers")))

    total_rounds = _generate_season_fixtures(db, new_season)
    db.set_meta("total_rounds", total_rounds)

    promo_msg = ""
    if promoted_ids:
        p_names = ", ".join(db.get_team(t)["name"] for t in promoted_ids if db.get_team(t))
        r_names = ", ".join(db.get_team(t)["name"] for t in relegated_ids if db.get_team(t))
        promo_msg = f" Ascendieron: {p_names}. Descendieron: {r_names}."

    db.add_news(
        new_season, 1, "season",
        f"Comienza la Temporada {new_label}",
        f"Nuevo calendario generado ({total_rounds} fechas).{promo_msg}",
    )
    db.commit()
    return {"season": new_season, "season_label": new_label, "total_rounds": total_rounds}


# ------------------------------------------------------------------ Transfers, Loans & Contracts (Master League)

def _apply_end_of_season_evolution(
    db: CareerDB,
    season: int,
    standings_by_div: Dict[int, List[Dict[str, Any]]],
    promoted_ids: List[int],
    relegated_ids: List[int],
) -> None:
    """Applies seasonal reward/decline to players of clubs with consistently strong or poor campaigns."""
    promo_set = set(promoted_ids)
    rel_set = set(relegated_ids)

    for div_id, st in standings_by_div.items():
        if not st:
            continue
        n = len(st)
        # Golden Boot winner of each division gets +1 OVR in attacking attributes
        top_sc = db.conn.execute(
            "SELECT p.* FROM players p JOIN teams t ON p.team_id = t.team_id "
            "WHERE t.division_id = ? AND p.goals >= 8 ORDER BY p.goals DESC, p.assists DESC LIMIT 1",
            (div_id,),
        ).fetchone()
        if top_sc:
            p = dict(top_sc)
            new_ovr = _commit_player_ovr_change(db, p, 1, int(p["growth_xp"] or 0), focus="attack")
            if new_ovr is not None:
                t = db.get_team(p["team_id"])
                db.add_news(
                    season, 99, "development",
                    f"🏅 Bota de Oro: {p['name']} sube a {new_ovr} OVR",
                    f"Tras marcar {p['goals']} goles con {t['name'] if t else ''}, {p['name']} mejora sus estadísticas ofensivas."
                )

        for idx, row in enumerate(st):
            tid = row["team_id"]
            pj = max(1, row["pj"])
            min_apps = max(6, pj // 2)
            # Top 2 or promoted -> reward top performers
            if idx < 2 or tid in promo_set:
                db.conn.execute("UPDATE teams SET prestige = MIN(99, prestige + ?) WHERE team_id = ?", (3 if idx == 0 else 2, tid))
                stars = db.conn.execute(
                    "SELECT * FROM players WHERE team_id = ? AND matches_played >= ? AND age <= 30 "
                    "ORDER BY (rating_sum / MAX(1, matches_played)) DESC LIMIT 4",
                    (tid, min_apps),
                ).fetchall()
                for s in stars:
                    p = dict(s)
                    if (p["rating_sum"] / max(1, p["matches_played"])) >= 6.8:
                        _commit_player_ovr_change(db, p, 1, int(p["growth_xp"] or 0), focus="balanced")
            # Bottom 2 or relegated -> penalize underperforming regulars
            elif idx >= n - 2 or tid in rel_set:
                db.conn.execute("UPDATE teams SET prestige = MAX(20, prestige - 2) WHERE team_id = ?", (tid,))
                strugglers = db.conn.execute(
                    "SELECT * FROM players WHERE team_id = ? AND matches_played >= ? AND age >= 23 "
                    "ORDER BY (rating_sum / MAX(1, matches_played)) ASC LIMIT 4",
                    (tid, min_apps),
                ).fetchall()
                for s in strugglers:
                    p = dict(s)
                    if (p["rating_sum"] / max(1, p["matches_played"])) <= 6.35:
                        _commit_player_ovr_change(db, p, -1, int(p["growth_xp"] or 0), focus="balanced")


def _next_free_slot(db: CareerDB, team_id: int) -> int:
    used = {r["squad_slot"] for r in db.conn.execute("SELECT squad_slot FROM players WHERE team_id = ?", (team_id,)).fetchall()}
    for s in range(SLOTS):
        if s not in used:
            return s
    return len(used)


def _next_free_number(db: CareerDB, team_id: int, preferred: int = 0) -> int:
    used = {r["shirt_number"] for r in db.conn.execute("SELECT shirt_number FROM players WHERE team_id = ?", (team_id,)).fetchall()}
    if preferred and 1 <= preferred <= 99 and preferred not in used:
        return preferred
    for n in range(1, 100):
        if n not in used:
            return n
    return 99


def make_transfer_offer(db: CareerDB, player_id: int, offer_fee: int, offer_wage: int, kind: str = "transfer") -> Dict[str, Any]:
    """Handles a user club's transfer or loan offer with realistic negotiation logic."""
    features = db.get_features()
    if not features.get("transfers"):
        raise ValueError("Los traspasos están desactivados en este modo.")
    if db.get_meta("transfer_window_open") != "true":
        raise ValueError("La ventana de fichajes está cerrada en este momento.")

    user_tid = int(db.get_meta("user_team_id", "0"))
    user_team = db.get_team(user_tid)
    player = db.get_player(player_id)
    if not user_team or not player:
        raise ValueError("Club o jugador inválido.")
    if player["team_id"] == user_tid:
        raise ValueError("Este jugador ya pertenece a tu club.")
    if len(db.get_squad(user_tid)) >= SLOTS:
        raise ValueError(f"Tu plantel ya alcanzó el máximo de {SLOTS} jugadores permitido por PES 2013.")

    season = int(db.get_meta("season", "1"))
    round_num = int(db.get_meta("current_round", "1"))
    from_tid = player["team_id"]
    from_team = db.get_team(from_tid) if from_tid else None
    from_name = from_team["name"] if from_team else "Agente Libre"

    market_val = player["market_value"]
    min_wage = int(player["wage"] * 0.9)

    if kind == "loan":
        if from_tid == 0:
            raise ValueError("Los agentes libres se fichan gratis, no a préstamo.")
        loan_fee = max(0, int(offer_fee))
        required_loan_fee = int(market_val * 0.12)
        if features.get("finances") and user_team["budget"] < loan_fee:
            return {"accepted": False, "message": "No tienes presupuesto suficiente para cubrir la cesión."}
        if loan_fee < required_loan_fee:
            return {
                "accepted": False,
                "counter_fee": required_loan_fee,
                "message": f"{from_name} exige al menos €{required_loan_fee:,} por el préstamo de 1 temporada.",
            }
        # Complete loan
        slot = _next_free_slot(db, user_tid)
        num = _next_free_number(db, user_tid, player["shirt_number"])
        db.conn.execute(
            "UPDATE players SET team_id = ?, loan_from_team_id = ?, loan_seasons_left = 1, squad_slot = ?, shirt_number = ? "
            "WHERE player_id = ?",
            (user_tid, from_tid, slot, num, player_id),
        )
        if features.get("finances") and loan_fee > 0:
            db.add_finance(season, round_num, user_tid, "traspaso", -loan_fee, f"Préstamo de {player['name']} ({from_name})")
            db.conn.execute("UPDATE teams SET budget = budget + ? WHERE team_id = ?", (loan_fee, from_tid))
        db.conn.execute(
            "INSERT INTO transfers(season, round_num, player_id, player_name, from_team_id, from_team_name, "
            "to_team_id, to_team_name, kind, fee, wage, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (season, round_num, player_id, player["name"], from_tid, from_name, user_tid, user_team["name"],
             "Préstamo", loan_fee, player["wage"], time.strftime("%Y-%m-%d %H:%M:%S")),
        )
        db.add_news(season, round_num, "transfer", f"Fichaje a préstamo: {player['name']}", f"{user_team['name']} incorporó a {player['name']} desde {from_name} por 1 temporada.")
        db.commit()
        return {"accepted": True, "message": f"¡Acuerdo cerrado! {player['name']} llega a préstamo (#{num})."}

    # Permanent transfer or free agent
    fee = 0 if from_tid == 0 else max(0, int(offer_fee))
    wage = max(20_000, int(offer_wage))
    if features.get("finances") and user_team["budget"] < fee:
        return {"accepted": False, "message": "Presupuesto de fichajes insuficiente para esa oferta."}

    if from_tid != 0:
        ask_price = int(market_val * (0.85 if player["contract_years"] <= 1 else 1.05))
        if fee < int(ask_price * 0.92):
            return {
                "accepted": False,
                "counter_fee": ask_price,
                "message": f"{from_name} rechazó la oferta. Piden alrededor de €{ask_price:,} por {player['name']}.",
            }
    if wage < min_wage:
        return {
            "accepted": False,
            "counter_wage": int(player["wage"] * 1.05),
            "message": f"{player['name']} pide un salario cercano a €{int(player['wage'] * 1.05):,}/año.",
        }

    # Transfer accepted!
    slot = _next_free_slot(db, user_tid)
    num = _next_free_number(db, user_tid, player["shirt_number"])
    db.conn.execute(
        "UPDATE players SET team_id = ?, loan_from_team_id = 0, loan_seasons_left = 0, squad_slot = ?, "
        "shirt_number = ?, wage = ?, contract_years = 3, for_sale = 0, for_loan = 0 WHERE player_id = ?",
        (user_tid, slot, num, wage, player_id),
    )
    if features.get("finances") and fee > 0:
        db.add_finance(season, round_num, user_tid, "traspaso", -fee, f"Fichaje de {player['name']} ({from_name})")
        if from_tid:
            db.conn.execute("UPDATE teams SET budget = budget + ? WHERE team_id = ?", (fee, from_tid))
    db.conn.execute(
        "INSERT INTO transfers(season, round_num, player_id, player_name, from_team_id, from_team_name, "
        "to_team_id, to_team_name, kind, fee, wage, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (season, round_num, player_id, player["name"], from_tid, from_name, user_tid, user_team["name"],
         "Libre" if from_tid == 0 else "Traspaso", fee, wage, time.strftime("%Y-%m-%d %H:%M:%S")),
    )
    db.add_news(
        season, round_num, "transfer",
        f"Nuevo fichaje: {player['name']} ({player['ovr']} OVR)",
        f"{user_team['name']} fichó a {player['name']} procedente de {from_name}" + (f" por €{fee:,}." if fee else " como agente libre."),
    )
    db.commit()
    return {"accepted": True, "message": f"¡Fichaje confirmado! {player['name']} ya está en tu plantel con el dorsal #{num}."}


def sell_player(db: CareerDB, player_id: int) -> Dict[str, Any]:
    """Quickly sells a user player to an interested club during an open transfer window."""
    features = db.get_features()
    if not features.get("transfers"):
        raise ValueError("Los traspasos están desactivados.")
    if db.get_meta("transfer_window_open") != "true":
        raise ValueError("La ventana de fichajes está cerrada.")

    user_tid = int(db.get_meta("user_team_id", "0"))
    user_team = db.get_team(user_tid)
    p = db.get_player(player_id)
    if not p or p["team_id"] != user_tid:
        raise ValueError("El jugador no pertenece a tu club.")
    if p["loan_from_team_id"] > 0:
        raise ValueError("No puedes vender a un jugador que está a préstamo.")
    if len(db.get_squad(user_tid)) <= 16:
        raise ValueError("Necesitas mantener al menos 16 jugadores en tu plantel.")

    # Pick a realistic buyer team from DB
    buyers = db.conn.execute(
        "SELECT * FROM teams WHERE team_id != ? AND budget >= ? ORDER BY RANDOM() LIMIT 1",
        (user_tid, int(p["market_value"] * 0.7)),
    ).fetchall()
    buyer = dict(buyers[0]) if buyers else None
    buyer_id = buyer["team_id"] if buyer else 0
    buyer_name = buyer["name"] if buyer else "Club del Exterior"
    sale_fee = int(p["market_value"] * random.uniform(0.90, 1.12))
    sale_fee = round(sale_fee / 25_000) * 25_000

    season = int(db.get_meta("season", "1"))
    round_num = int(db.get_meta("current_round", "1"))
    new_slot = _next_free_slot(db, buyer_id) if buyer_id else 99

    db.conn.execute(
        "UPDATE players SET team_id = ?, squad_slot = ?, for_sale = 0, for_loan = 0 WHERE player_id = ?",
        (buyer_id, new_slot, player_id),
    )
    # Compact user's squad slots
    _compact_squad_slots(db, user_tid)

    if features.get("finances"):
        db.add_finance(season, round_num, user_tid, "venta", sale_fee, f"Venta de {p['name']} a {buyer_name}")
        if buyer_id:
            db.conn.execute("UPDATE teams SET budget = MAX(0, budget - ?) WHERE team_id = ?", (sale_fee, buyer_id))

    db.conn.execute(
        "INSERT INTO transfers(season, round_num, player_id, player_name, from_team_id, from_team_name, "
        "to_team_id, to_team_name, kind, fee, wage, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (season, round_num, player_id, p["name"], user_tid, user_team["name"], buyer_id, buyer_name,
         "Venta", sale_fee, p["wage"], time.strftime("%Y-%m-%d %H:%M:%S")),
    )
    db.add_news(season, round_num, "transfer", f"Venta: {p['name']} a {buyer_name}", f"{user_team['name']} vendió a {p['name']} por €{sale_fee:,}.")
    db.commit()
    return {"sold": True, "buyer": buyer_name, "fee": sale_fee, "message": f"{p['name']} fue vendido a {buyer_name} por €{sale_fee:,}."}


def renew_contract(db: CareerDB, player_id: int, years: int, new_wage: int) -> Dict[str, Any]:
    user_tid = int(db.get_meta("user_team_id", "0"))
    p = db.get_player(player_id)
    if not p or p["team_id"] != user_tid:
        raise ValueError("Jugador no pertenece a tu club.")
    years = max(1, min(5, int(years)))
    min_acceptable = int(p["wage"] * 0.95)
    if new_wage < min_acceptable:
        return {"accepted": False, "message": f"{p['name']} espera al menos €{min_acceptable:,}/año para renovar."}
    db.conn.execute(
        "UPDATE players SET contract_years = ?, wage = ?, morale = MIN(99, morale + 8) WHERE player_id = ?",
        (years, int(new_wage), player_id),
    )
    season = int(db.get_meta("season", "1"))
    round_num = int(db.get_meta("current_round", "1"))
    db.add_news(season, round_num, "club", f"Renovación: {p['name']}", f"{p['name']} firmó nuevo contrato por {years} temporadas (€{new_wage:,}/año).")
    db.commit()
    return {"accepted": True, "message": f"¡Contrato renovado! {p['name']} firmó por {years} temporadas."}


def _compact_squad_slots(db: CareerDB, team_id: int) -> None:
    sq = db.get_squad(team_id)
    for idx, p in enumerate(sq):
        db.conn.execute("UPDATE players SET squad_slot = ? WHERE player_id = ?", (idx, p["player_id"]))


def _run_ai_transfers(db: CareerDB, season: int, round_num: int) -> None:
    """Runs 1-2 realistic AI-to-AI transfers per round during open transfer windows."""
    user_tid = int(db.get_meta("user_team_id", "0"))
    ai_teams = db.conn.execute(
        "SELECT * FROM teams WHERE division_id > 0 AND team_id != ? ORDER BY RANDOM() LIMIT 2", (user_tid,)
    ).fetchall()
    rng = random.Random()
    for t in ai_teams:
        if rng.random() > 0.45:
            continue
        sq = db.get_squad(t["team_id"])
        if len(sq) >= SLOTS - 1:
            continue
        target = db.conn.execute(
            "SELECT * FROM players WHERE team_id != ? AND team_id != ? AND market_value <= ? "
            "AND ovr BETWEEN 64 AND 84 ORDER BY RANDOM() LIMIT 1",
            (t["team_id"], user_tid, max(200_000, int(t["budget"] * 0.65))),
        ).fetchone()
        if not target:
            continue
        from_tid = target["team_id"]
        if from_tid and len(db.get_squad(from_tid)) <= 16:
            continue
        from_team = db.get_team(from_tid) if from_tid else None
        from_name = from_team["name"] if from_team else "Agente Libre"
        fee = 0 if from_tid == 0 else target["market_value"]
        slot = _next_free_slot(db, t["team_id"])
        num = _next_free_number(db, t["team_id"], target["shirt_number"])
        db.conn.execute(
            "UPDATE players SET team_id = ?, squad_slot = ?, shirt_number = ?, contract_years = 3 WHERE player_id = ?",
            (t["team_id"], slot, num, target["player_id"]),
        )
        if from_tid:
            _compact_squad_slots(db, from_tid)
            db.conn.execute("UPDATE teams SET budget = budget + ? WHERE team_id = ?", (fee, from_tid))
        db.conn.execute("UPDATE teams SET budget = MAX(0, budget - ?) WHERE team_id = ?", (fee, t["team_id"]))
        db.conn.execute(
            "INSERT INTO transfers(season, round_num, player_id, player_name, from_team_id, from_team_name, "
            "to_team_id, to_team_name, kind, fee, wage, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (season, round_num, target["player_id"], target["name"], from_tid, from_name,
             t["team_id"], t["name"], "Traspaso", fee, target["wage"], time.strftime("%Y-%m-%d %H:%M:%S")),
        )


# ------------------------------------------------------------------ Safe PES 2013 EDIT.bin Sync Bridge

def sync_to_editbin(db: CareerDB, fixture_id: Optional[int] = None, auto_restore: bool = True) -> Dict[str, Any]:
    """Writes career squads, transfers, development, and matchday XIs safely into EDIT.bin.

    Always preserves an immutable backup at EDIT.bin.pes13manager-original AND begins a clean
    session snapshot (.mlplus-session-bak) so EDIT.bin is automatically restored when pes2013.exe
    or Master League+ closes.
    If `fixture_id` is given, ensures injured/suspended players of BOTH match teams are moved off the starting XI.
    """
    edit_path = db.get_meta("edit_path") or ""
    if not edit_path or not os.path.isfile(edit_path):
        raise ValueError(f"No se encontró EDIT.bin en: {edit_path}")

    # Snapshot pre-session EDIT.bin & OPTION.bin before modifying them
    career_id = db.get_meta("career_id") or ""
    game_dir = db.get_meta("game_dir") or ""
    membridge.begin_clean_session(edit_path, career_id=career_id, fixture_id=fixture_id, auto_restore=auto_restore, game_dir=game_dir)

    eb = EditBin(edit_path)
    features = db.get_features()

    # Determine teams to sync: all active division teams + any team involved in transfers
    active_teams = db.conn.execute("SELECT * FROM teams WHERE division_id > 0").fetchall()
    match_team_ids = set()
    match_info = None
    match_home_id = 0
    match_away_id = 0
    if fixture_id:
        fix = db.conn.execute("SELECT * FROM fixtures WHERE id = ?", (fixture_id,)).fetchone()
        if fix:
            match_home_id = int(fix["home_team_id"])
            match_away_id = int(fix["away_team_id"])
            match_team_ids = {match_home_id, match_away_id}
            ht = db.get_team(match_home_id)
            at = db.get_team(match_away_id)
            match_info = f"{ht['name']} vs {at['name']}" if ht and at else ""

    # Collect all players belonging to synced teams so we remove duplicates from other club squads in EDIT.bin
    synced_team_ids = {t["team_id"] for t in active_teams} | match_team_ids
    claimed_pids: Dict[int, int] = {}
    squads_to_write: Dict[int, List[Tuple[int, int]]] = {}
    benched_warnings: List[str] = []

    for tid in synced_team_ids:
        sq = db.get_squad(tid)
        if tid in match_team_ids:
            # Move injured/suspended players out of the starting XI (0..10) into bench slots (11..31)
            starters = list(sq[:11])
            bench = list(sq[11:])
            avail_bench = [p for p in bench if p["injured_rounds"] == 0 and p["suspended_rounds"] == 0]
            unavail_bench = [p for p in bench if p["injured_rounds"] > 0 or p["suspended_rounds"] > 0]
            new_starters = []
            moved_out = []
            for p in starters:
                if p["injured_rounds"] > 0 or p["suspended_rounds"] > 0:
                    moved_out.append(p)
                    reason = "lesionado" if p["injured_rounds"] > 0 else "suspendido"
                    benched_warnings.append(f"{p['name']} ({reason}) movido al banco para el partido.")
                    if avail_bench:
                        # Pick best compatible sub
                        avail_bench.sort(key=lambda b: (-position_compatibility(b, p["reg_pos"]), -b["ovr"]))
                        new_starters.append(avail_bench.pop(0))
                    else:
                        new_starters.append(p)
                        moved_out.pop()
                else:
                    new_starters.append(p)
            sq = new_starters + avail_bench + unavail_bench + moved_out

        entries = [(p["player_id"], p["shirt_number"] or (idx + 1)) for idx, p in enumerate(sq[:SLOTS]) if p["player_id"] in eb.pidx]
        squads_to_write[tid] = entries
        for pid, _ in entries:
            claimed_pids[pid] = tid

    # Clean duplicate appearances from non-synced club squads (never touch national teams 1..99!)
    for tid, pes_team in eb.teams.items():
        if pes_team.s_idx is None or pes_team.is_national() or tid in synced_team_ids:
            continue
        orig_sq = eb.squad(pes_team)
        changed = False
        cleaned = []
        for pid, num in orig_sq:
            if pid and pid in claimed_pids and claimed_pids[pid] != tid:
                changed = True
                continue
            cleaned.append((pid, num))
        if changed:
            eb.set_squad(pes_team, cleaned)

    # Write squads, formations, strategies & takers
    teams_written = 0
    for t in active_teams:
        tid = t["team_id"]
        pes_team = eb.teams.get(tid)
        if not pes_team or pes_team.s_idx is None:
            continue
        eb.set_squad(pes_team, squads_to_write.get(tid, []))
        try:
            form_slots = _normalize_formation(json.loads(t["formation_json"] or "[]"))
            if len(form_slots) == 11:
                eb.set_formation(pes_team, [tuple(int(v) for v in x) for x in form_slots])
            strat = json.loads(t["strategy_json"] or "[]")
            if len(strat) == 7:
                eb.set_strategy(pes_team, [int(x) for x in strat])
            takers = json.loads(t["takers_json"] or "[]")
            if len(takers) == 7:
                eb.set_takers(pes_team, [int(x) for x in takers])
        except Exception:
            pass
        teams_written += 1

    # Write player progression (OVR/abilities & age) if development is enabled
    players_updated = 0
    if features.get("development"):
        grown = db.conn.execute(
            "SELECT player_id, age, abilities_json FROM players WHERE team_id IN ("
            + ",".join(str(x) for x in synced_team_ids) + ") AND ovr != base_ovr"
        ).fetchall() if synced_team_ids else []
        for p in grown:
            pid = p["player_id"]
            if pid not in eb.pidx:
                continue
            try:
                ab = json.loads(p["abilities_json"] or "[]")
                if len(ab) == 26:
                    for k, v in enumerate(ab):
                        eb.set_ability(pid, k, v)
                    eb.set_player_age(pid, p["age"])
                    players_updated += 1
            except Exception:
                continue

    eb.save(edit_path, make_backup=True)

    # Pre-select exact Home & Away teams in OPTION.bin (0x33E / 0x340) so Exhibition opens with them ready!
    option_patched = False
    if match_home_id > 0 and match_away_id > 0:
        try:
            option_patched = patch_option_bin_teams(edit_path, match_home_id, match_away_id)
        except Exception:
            option_patched = False

    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    db.set_meta("last_sync_at", ts)
    db.commit()

    return {
        "ok": True,
        "edit_path": edit_path,
        "teams_written": teams_written,
        "players_updated": players_updated,
        "match_info": match_info,
        "home_team_id": match_home_id,
        "away_team_id": match_away_id,
        "option_patched": option_patched,
        "warnings": benched_warnings,
        "synced_at": ts,
        "backup_exists": os.path.isfile(edit_path + ".pes13manager-original"),
        "session_active": membridge.load_active_session() is not None,
        "auto_restore": auto_restore,
    }
