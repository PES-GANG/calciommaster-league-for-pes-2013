"""End-to-end smoke test for PES 2013 Manager (uses a temporary copy of EDIT.bin, never touches the live file)."""

import os
import shutil
import sys
import tempfile
import threading
import urllib.request
import json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from pes13manager import db as dbmod, engine, membridge, pes13_io, server


def run_tests() -> None:
    detected = pes13_io.autodetect_paths()
    real_edit = detected["edit_path"]
    game_dir = detected["game_dir"]
    assert real_edit and os.path.isfile(real_edit), f"EDIT.bin no detectado: {real_edit}"

    tmp = tempfile.mkdtemp(prefix="pes13mgr_test_")
    tmp_edit = os.path.join(tmp, "EDIT.bin")
    shutil.copy2(real_edit, tmp_edit)
    cid = None

    try:
        eb = pes13_io.EditBin(tmp_edit)
        lgs = eb.leagues()
        print("Ligas detectadas:", [(l.id, l.name, len(l.team_ids)) for l in lgs])
        assert len(lgs) >= 2

        primera = next((l for l in lgs if "primera" in l.name.lower()), lgs[0])
        ascenso = next((l for l in lgs if l.id != primera.id and "sexo" in l.name.lower()), lgs[1])

        ext = pes13_io.EmblemExtractor(game_dir, os.path.join(tmp, "cache"))
        emblems_ok = sum(1 for tid in primera.team_ids if ext.get_team_emblem_png(eb, tid) is not None)
        print(f"Escudos extraídos para {primera.name}: {emblems_ok}/{len(primera.team_ids)}")

        res = engine.create_career({
            "edit_path": tmp_edit,
            "game_dir": game_dir,
            "name": "Test Chile ML",
            "mode": "master_league",
            "main_league_id": primera.id,
            "second_league_id": ascenso.id,
            "cup_name": "Copa Chile",
            "user_team_id": primera.team_ids[0],
        })
        cid = res["career_id"]
        print("Carrera creada:", res)

        cdb = dbmod.CareerDB(dbmod.career_db_path(cid))
        try:
            # Tactics & auto-pick XI + full PES-13-EDITOR fields (arrows, emphasis, marking, takers, sliders)
            engine.apply_formation_preset(cdb, primera.team_ids[0], "4-3-3")
            engine.update_formation_slot(cdb, primera.team_ids[0], 9, depth=44, width=52, pos_name="CF", arrows=0x10, emphasis=2, marking=3)
            engine.update_team_strategy(cdb, primera.team_ids[0], [75, 65, 50, 80, 70, 60, 55])
            engine.update_team_takers(cdb, primera.team_ids[0], [9, 8, 7, 7, 9, 8, 2])
            sq = engine.auto_pick_xi(cdb, primera.team_ids[0])
            assert len(sq) >= 11
            engine.swap_squad_players(cdb, primera.team_ids[0], sq[1]["player_id"], sq[11]["player_id"])

            # Transfer offer test
            ut = cdb.get_team(primera.team_ids[0])
            target = cdb.conn.execute(
                "SELECT * FROM players WHERE team_id != ? AND market_value <= ? ORDER BY ovr DESC LIMIT 1",
                (ut["team_id"], ut["budget"]),
            ).fetchone()
            assert target is not None
            tr = engine.make_transfer_offer(
                cdb, target["player_id"], int(target["market_value"] * 1.15), int(target["wage"] * 1.1), "transfer"
            )
            print("Traspaso:", tr)
            assert tr["accepted"], tr

            # Sync to temp EDIT.bin & verify binary integrity + clean-session auto-restore
            import hashlib
            orig_md5 = hashlib.md5(open(tmp_edit, "rb").read()).hexdigest()
            nxt = cdb.conn.execute("SELECT id FROM fixtures WHERE season=1 AND played=0 LIMIT 1").fetchone()
            sync_res = engine.sync_to_editbin(cdb, fixture_id=nxt["id"])
            print("Sync EDIT.bin:", sync_res)
            assert os.path.getsize(tmp_edit) == pes13_io.SIZE
            assert os.path.isfile(tmp_edit + ".pes13manager-original")
            assert sync_res["session_active"] is True
            eb2 = pes13_io.EditBin(tmp_edit)
            assert len(eb2.pidx) == len(eb.pidx)
            # Confirm transferred player & full tactics (arrows, emphasis, marking, sliders, takers) are in EDIT.bin!
            synced_sq_ids = {pid for pid, _ in eb2.squad(eb2.teams[primera.team_ids[0]])}
            assert target["player_id"] in synced_sq_ids, "Fichaje no reflejado en EDIT.bin"
            f_synced = eb2.formation(eb2.teams[primera.team_ids[0]])
            assert f_synced[9][3] == 0x10 and f_synced[9][4] == 2 and f_synced[9][5] == 3, f"Táctica slot 9 no coincidió: {f_synced[9]}"
            assert eb2.strategy(eb2.teams[primera.team_ids[0]]) == [75, 65, 50, 80, 70, 60, 55], "Estrategia no coincidió"
            assert eb2.takers(eb2.teams[primera.team_ids[0]]) == [9, 8, 7, 7, 9, 8, 2], "Lanzadores/Capitán no coincidieron"
            # Verify automatic session restore puts the exact original bytes back!
            ok_rest, msg_rest = membridge.restore_session(reason="test")
            assert ok_rest, msg_rest
            restored_md5 = hashlib.md5(open(tmp_edit, "rb").read()).hexdigest()
            assert restored_md5 == orig_md5, "EDIT.bin restaurado no coincide byte-a-byte con el original"
            print("Verificación de EDIT.bin cifrado, fichaje y restauración exacta: OK")

            # Simulate full season (League + Cup + Promotion Playoff)
            rounds_run = 0
            while cdb.get_meta("season_finished") != "true" and rounds_run < 60:
                engine.advance_round(cdb)
                rounds_run += 1
            assert cdb.get_meta("season_finished") == "true", f"No terminó en {rounds_run} rondas"
            st1 = engine.compute_standings(cdb, 1, 1)
            st2 = engine.compute_standings(cdb, 2, 1)
            print(f"Temporada 1 terminada en {rounds_run} fechas.")
            print(f"  Campeón {primera.name}: {st1[0]['name']} ({st1[0]['pts']} pts)")
            print(f"  Campeón {ascenso.name}: {st2[0]['name']} ({st2[0]['pts']} pts)")
            po = cdb.conn.execute("SELECT * FROM fixtures WHERE comp_type='playoff'").fetchall()
            assert len(po) == 1, f"Esperaba 1 liguilla de promoción, hay {len(po)}"

            # Advance to Season 2 & verify promotion/relegation + AI consistency stat evolution
            s2 = engine.advance_to_next_season(cdb)
            print("Temporada 2 iniciada:", s2)
            ai_risers = cdb.conn.execute(
                "SELECT p.name, p.base_ovr, p.ovr, t.name AS club FROM players p JOIN teams t ON p.team_id=t.team_id "
                "WHERE t.division_id > 0 AND t.team_id != ? AND p.ovr > p.base_ovr ORDER BY (p.ovr - p.base_ovr) DESC LIMIT 5",
                (primera.team_ids[0],),
            ).fetchall()
            ai_fallers = cdb.conn.execute(
                "SELECT p.name, p.base_ovr, p.ovr, t.name AS club FROM players p JOIN teams t ON p.team_id=t.team_id "
                "WHERE t.division_id > 0 AND t.team_id != ? AND p.ovr < p.base_ovr ORDER BY (p.ovr - p.base_ovr) ASC LIMIT 5",
                (primera.team_ids[0],),
            ).fetchall()
            print("Rivales IA que subieron OVR:", [(r["name"], r["club"], f"{r['base_ovr']}->{r['ovr']}") for r in ai_risers])
            print("Rivales IA que bajaron OVR:", [(r["name"], r["club"], f"{r['base_ovr']}->{r['ovr']}") for r in ai_fallers])
            assert len(ai_risers) >= 3, "Esperaba subidas de OVR en clubes IA con buenas rachas"
            assert len(ai_fallers) >= 3, "Esperaba bajadas de OVR en clubes IA en crisis/declive"
            div1_s2 = {t["team_id"] for t in cdb.get_teams_in_division(1)}
            assert st2[0]["team_id"] in div1_s2, "Campeón de 2da no ascendió"
            assert st1[-1]["team_id"] not in div1_s2, "Último de 1ra no descendió"
            hist = cdb.conn.execute("SELECT * FROM season_history").fetchall()
            print("Palmarés:", [(h["division_name"], h["champion_name"], h["cup_winner_name"]) for h in hist])
            assert len(hist) == 2
        finally:
            cdb.close()

        # Quick HTTP API smoke test on ephemeral port
        httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.ManagerHandler)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            for endpoint in [
                "/",
                "/styles.css",
                "/app.js",
                "/api/system/info",
                "/api/careers",
                f"/api/careers/{cid}/dashboard",
                f"/api/careers/{cid}/standings?division_id=1",
                f"/api/careers/{cid}/squad",
                f"/api/careers/{cid}/transfers",
                f"/api/careers/{cid}/finances",
            ]:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}{endpoint}", timeout=5) as resp:
                    assert resp.status == 200, f"HTTP {resp.status} on {endpoint}"
            print("Todos los endpoints HTTP + estáticos respondieron 200 OK.")
        finally:
            httpd.shutdown()
    finally:
        if cid and os.path.isfile(dbmod.career_db_path(cid)):
            os.remove(dbmod.career_db_path(cid))
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n✅ TODAS LAS PRUEBAS PASARON EXITOSAMENTE.")


if __name__ == "__main__":
    run_tests()
