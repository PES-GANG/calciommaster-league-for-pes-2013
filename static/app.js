/* Master League+ — Frontend SPA */

const state = {
  sysInfo: null,
  inspectData: null,
  wizardMode: "league",
  wizardSelectedTeamId: 0,
  careerId: null,
  dashboard: null,
  currentView: "dashboard",
  standingsDivId: 1,
  standingsSubTab: "table",
  fixturesRound: "current",
  fixturesOnlyMine: false,
  squadTeamId: null,
  swapSelectedPlayerId: null,
  selectedPitchSlot: 0,
  tacticsTab: "player",
  emblemSig: "init",
  wizardGameDir: "",
};

// ------------------------------------------------------------------ Helpers

async function api(url, opts = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `Error HTTP ${res.status}`);
  return data;
}

function toast(msg, isErr = false) {
  const box = document.getElementById("toast-container");
  const el = document.createElement("div");
  el.className = "toast" + (isErr ? " err" : "");
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

function fmtMoney(n) {
  const v = Number(n || 0);
  if (Math.abs(v) >= 1_000_000) return `€${(v / 1_000_000).toFixed(2)}M`;
  if (Math.abs(v) >= 1_000) return `€${Math.round(v / 1_000)}K`;
  return `€${v.toLocaleString("es-CL")}`;
}

function posGroup(pos) {
  if (pos === "GK") return "GK";
  if (["CB", "CWP", "LB", "RB"].includes(pos)) return "DEF";
  if (["DMF", "CMF", "LMF", "RMF", "AMF"].includes(pos)) return "MID";
  return "FWD";
}

function ovrClass(ovr) {
  if (ovr >= 85) return "ovr-90";
  if (ovr >= 78) return "ovr-80";
  if (ovr >= 70) return "ovr-70";
  return "ovr-low";
}

function formArrow(f) {
  const map = [
    { txt: "↓", color: "#a855f7", title: "Forma pésima" },
    { txt: "↘", color: "#38bdf8", title: "Forma baja" },
    { txt: "→", color: "#22c55e", title: "Forma normal" },
    { txt: "↗", color: "#f59e0b", title: "Buena forma" },
    { txt: "↑", color: "#ef4444", title: "Forma excelente" },
  ];
  const item = map[Math.max(0, Math.min(4, Number(f ?? 2)))];
  return `<span title="${item.title}" style="color:${item.color};font-weight:900;font-size:1rem;">${item.txt}</span>`;
}

function crestUrl(teamId, careerIdOverride = null) {
  if (!teamId) return "";
  const params = new URLSearchParams();
  const cid = careerIdOverride || state.careerId;
  if (cid) {
    params.set("cid", cid);
  } else if (state.wizardGameDir) {
    params.set("game_dir", state.wizardGameDir);
  }
  params.set("v", state.emblemSig || "1");
  return `/api/emblem/${teamId}.png?${params.toString()}`;
}

function crestImg(teamId, cls = "crest", careerIdOverride = null) {
  if (!teamId) return "";
  return `<img class="${cls}" src="${crestUrl(teamId, careerIdOverride)}" alt="" onerror="this.style.visibility='hidden'" />`;
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function openModal(html) {
  document.getElementById("modal-box").innerHTML = html;
  document.getElementById("modal-backdrop").classList.remove("hidden");
}

function closeModal() {
  document.getElementById("modal-backdrop").classList.add("hidden");
}

// ------------------------------------------------------------------ Launcher & Wizard

async function loadLauncher() {
  document.getElementById("career-screen").classList.add("hidden");
  document.getElementById("launcher-screen").classList.remove("hidden");
  try {
    const [sys, car] = await Promise.all([api("/api/system/info"), api("/api/careers")]);
    state.sysInfo = sys;
    state.emblemSig = sys.emblem_sig || String(Date.now());
    state.wizardGameDir = sys.game_dir || "";
    const pill = document.getElementById("launcher-pes-pill");
    if (sys.pes2013_running) {
      pill.className = "pill pill-green";
      pill.textContent = "● PES 2013 en ejecución";
    } else if (sys.game_exists) {
      pill.className = "pill pill-cyan";
      pill.textContent = "PES 2013 detectado";
    } else {
      pill.className = "pill pill-muted";
      pill.textContent = "PES 2013 sin configurar";
    }

    document.getElementById("wiz-edit-path").value = sys.edit_path || "";
    document.getElementById("wiz-game-dir").value = sys.game_dir || "";
    const pick = document.getElementById("wiz-game-dir-pick");
    if (sys.game_dirs && sys.game_dirs.length > 0) {
      pick.classList.remove("hidden");
      pick.innerHTML = sys.game_dirs.map(d => `<option value="${esc(d)}" ${d === sys.game_dir ? "selected" : ""}>Detectado: ${esc(d)}</option>`).join("");
    } else {
      pick.classList.add("hidden");
    }

    const grid = document.getElementById("careers-grid");
    if (!car.careers.length) {
      grid.innerHTML = `<div class="muted" style="padding:18px 4px;">Todavía no has creado ninguna partida. Haz clic en <strong>+ Nueva Carrera / Liga</strong> para leer tus ligas y equipos desde <code>EDIT.bin</code>.</div>`;
    } else {
      grid.innerHTML = car.careers.map(c => `
        <div class="career-card">
          <div class="career-card-top">
            ${c.user_team_id ? crestImg(c.user_team_id, "crest crest-md", c.id) : '<div class="brand-badge" style="width:36px;height:36px;font-size:0.7rem;">LIGA</div>'}
            <div>
              <div style="font-weight:800;font-size:1rem;">${esc(c.name)}</div>
              <div class="muted">${esc(c.user_team_name)} · ${esc(c.main_division)}</div>
            </div>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
            <span class="badge ${c.mode === "master_league" ? "badge-gold" : "badge-green"}">${c.mode === "master_league" ? "Liga Máster" : "Liga Normal"}</span>
            <span class="pill">${esc(c.season_label)} · Fecha ${c.current_round}/${c.total_rounds}</span>
          </div>
          <div class="career-card-actions">
            <button class="btn btn-primary full-w" onclick="openCareer('${c.id}')">Continuar</button>
            <button class="btn btn-danger btn-sm" onclick="deleteCareer('${c.id}')">Eliminar</button>
          </div>
        </div>
      `).join("");
    }
  } catch (e) {
    toast(e.message, true);
  }
}

function openNewCareerWizard() {
  document.getElementById("wizard-panel").classList.remove("hidden");
  document.getElementById("wizard-panel").scrollIntoView({ behavior: "smooth" });
  if (state.sysInfo?.edit_exists && !state.inspectData) {
    inspectEditBin();
  }
}

function closeNewCareerWizard() {
  document.getElementById("wizard-panel").classList.add("hidden");
}

function selectWizardMode(mode) {
  state.wizardMode = mode;
  document.getElementById("mode-card-league").classList.toggle("active", mode === "league");
  document.getElementById("mode-card-ml").classList.toggle("active", mode === "master_league");
  const isML = mode === "master_league";
  document.getElementById("feat-finances").checked = isML;
  document.getElementById("feat-transfers").checked = isML;
  document.getElementById("feat-fatigue").checked = isML;
  document.getElementById("feat-injuries").checked = isML;
  document.getElementById("feat-development").checked = isML;
  document.getElementById("wiz-all-teams-wrap").classList.toggle("hidden", isML);
  if (isML) {
    document.getElementById("wiz-all-teams").checked = false;
    onToggleAllTeams();
  }
}

function onPickGameDir(val) {
  if (!val) return;
  document.getElementById("wiz-game-dir").value = val;
  state.wizardGameDir = val;
  if (state.inspectData) inspectEditBin();
}

async function inspectEditBin() {
  const editPath = document.getElementById("wiz-edit-path").value.trim();
  const gameDir = document.getElementById("wiz-game-dir").value.trim();
  const statusEl = document.getElementById("wiz-inspect-status");
  statusEl.textContent = "Leyendo EDIT.bin...";
  try {
    const qs = new URLSearchParams({ edit_path: editPath, game_dir: gameDir });
    const data = await api(`/api/editbin/inspect?${qs.toString()}`);
    state.inspectData = data;
    state.wizardGameDir = data.game_dir || gameDir;
    state.emblemSig = data.emblem_sig || String(Date.now());
    statusEl.textContent = `✓ ${data.total_players.toLocaleString("es-CL")} jugadores y ${data.leagues.length} ligas cargadas.`;

    const mainSel = document.getElementById("wiz-main-league");
    const secSel = document.getElementById("wiz-second-league");
    mainSel.innerHTML = data.leagues.map(l => `<option value="${l.id}">${esc(l.name)} (${l.team_count} equipos)</option>`).join("");
    secSel.innerHTML = `<option value="">— Ninguna (solo 1 división) —</option>` +
      data.leagues.map(l => `<option value="${l.id}">${esc(l.name)} (${l.team_count} equipos)</option>`).join("");

    // Smart default: if Liga de Primera (Chile) exists, pre-select it + Ascenso
    const chile1 = data.leagues.find(l => l.name.toLowerCase().includes("primera"));
    const chile2 = data.leagues.find(l => l.id !== chile1?.id && l.teams.some(t => t.name.toLowerCase().includes("cobreloa") || t.name.toLowerCase().includes("curic")));
    if (chile1) {
      mainSel.value = chile1.id;
      document.getElementById("wiz-name").value = `${chile1.name} 2026`;
      document.getElementById("wiz-cup-name").value = "Copa Chile";
      if (chile2) secSel.value = chile2.id;
    }

    document.getElementById("wiz-step-leagues").classList.remove("hidden");
    onWizardLeagueChange();
  } catch (e) {
    statusEl.textContent = "";
    toast(e.message, true);
  }
}

function onWizardLeagueChange() {
  if (!state.inspectData) return;
  const mainId = document.getElementById("wiz-main-league").value;
  const secId = document.getElementById("wiz-second-league").value;
  const mainLg = state.inspectData.leagues.find(l => l.id === mainId);
  const secLg = state.inspectData.leagues.find(l => l.id === secId);
  if (!mainLg) return;

  const teams = [...mainLg.teams.map(t => ({ ...t, divLbl: mainLg.name }))];
  if (secLg && secLg.id !== mainLg.id) {
    secLg.teams.forEach(t => {
      if (!teams.some(x => x.team_id === t.team_id)) teams.push({ ...t, divLbl: secLg.name });
    });
  }

  state.wizardSelectedTeamId = teams[0]?.team_id || 0;
  renderWizardTeams(teams);
}

function onWizardSecondLeagueChange() {
  const hasSec = Boolean(document.getElementById("wiz-second-league").value);
  document.getElementById("feat-playoff").checked = hasSec;
  document.getElementById("wiz-rel-count").value = hasSec ? 2 : 0;
  onWizardLeagueChange();
}

function renderWizardTeams(teams) {
  const grid = document.getElementById("wiz-teams-grid");
  grid.innerHTML = teams.map(t => `
    <div class="team-pick ${t.team_id === state.wizardSelectedTeamId ? "selected" : ""}" onclick="pickWizardTeam(${t.team_id}, this)">
      ${crestImg(t.team_id, "crest crest-md")}
      <div>
        <div class="team-pick-name">${esc(t.name)}</div>
        <div class="team-pick-ovr">OVR ${t.avg_ovr} · ${t.squad_size} jug.</div>
      </div>
    </div>
  `).join("");
}

function pickWizardTeam(tid, el) {
  state.wizardSelectedTeamId = tid;
  document.getElementById("wiz-all-teams").checked = false;
  document.querySelectorAll(".team-pick").forEach(n => n.classList.remove("selected"));
  el.classList.add("selected");
}

function onToggleAllTeams() {
  const all = document.getElementById("wiz-all-teams").checked;
  if (all) {
    state.wizardSelectedTeamId = 0;
    document.querySelectorAll(".team-pick").forEach(n => n.classList.remove("selected"));
  }
}

async function submitCreateCareer() {
  try {
    const allTeamsMode = document.getElementById("wiz-all-teams").checked;
    const payload = {
      edit_path: document.getElementById("wiz-edit-path").value.trim(),
      game_dir: document.getElementById("wiz-game-dir").value.trim(),
      name: document.getElementById("wiz-name").value.trim() || "Mi Liga PES 2013",
      mode: state.wizardMode,
      main_league_id: document.getElementById("wiz-main-league").value,
      second_league_id: document.getElementById("wiz-second-league").value,
      cup_name: document.getElementById("wiz-cup-name").value.trim() || "Copa Nacional",
      user_team_id: allTeamsMode ? 0 : state.wizardSelectedTeamId,
      features: {
        two_legs: document.getElementById("feat-two-legs").checked,
        cup: document.getElementById("feat-cup").checked,
        promotion_playoff: document.getElementById("feat-playoff").checked,
        suspensions: document.getElementById("feat-suspensions").checked,
        finances: document.getElementById("feat-finances").checked,
        transfers: document.getElementById("feat-transfers").checked,
        fatigue: document.getElementById("feat-fatigue").checked,
        injuries: document.getElementById("feat-injuries").checked,
        development: document.getElementById("feat-development").checked,
        relegation_count: Number(document.getElementById("wiz-rel-count").value || 0),
        yellow_limit: Number(document.getElementById("wiz-yellow-limit").value || 5),
        start_year: Number(document.getElementById("wiz-start-year").value || 2026),
      },
    };
    const res = await api("/api/careers", { method: "POST", body: JSON.stringify(payload) });
    toast(`¡Partida "${res.name}" creada con éxito!`);
    closeNewCareerWizard();
    openCareer(res.career_id);
  } catch (e) {
    toast(e.message, true);
  }
}

async function deleteCareer(cid) {
  if (!confirm("¿Seguro que quieres eliminar esta partida? Esto NO afecta a tu EDIT.bin.")) return;
  try {
    await api(`/api/careers/${cid}`, { method: "DELETE" });
    toast("Partida eliminada.");
    loadLauncher();
  } catch (e) {
    toast(e.message, true);
  }
}

// ------------------------------------------------------------------ Active Career Shell

async function openCareer(cid) {
  state.careerId = cid;
  state.currentView = "dashboard";
  state.squadTeamId = null;
  state.swapSelectedPlayerId = null;
  document.getElementById("launcher-screen").classList.add("hidden");
  document.getElementById("career-screen").classList.remove("hidden");
  await refreshDashboard();
  switchView("dashboard");
}

function exitToLauncher() {
  state.careerId = null;
  loadLauncher();
}

// When PES 2013 is closed (or leaves the match), open the result already filled in
let _autoPrompted = "";
let _autoBusy = false;
async function watchPesResult() {
  const fx = state.dashboard?.next_fixture;
  if (_autoBusy || !state.careerId || !fx) return;
  if (!document.getElementById("modal-backdrop").classList.contains("hidden")) return;
  _autoBusy = true;
  try {
    const res = await api(`/api/careers/${state.careerId}/pes/live_match`);
    if (!res.available || (res.live && res.pes_running)) return;
    const mine = [fx.home_team_id, fx.away_team_id];
    if (!mine.includes(res.home_team_id) || !mine.includes(res.away_team_id)) return;
    const key = `${fx.id}:${res.captured_at}`;
    if (key === _autoPrompted) return;
    _autoPrompted = key;
    await openRecordMatchModal(fx.id, true);
    toast("Datos del partido cargados desde PES 2013: revisa y guarda.");
  } catch (e) {
    /* PES closed or no data yet */
  } finally {
    _autoBusy = false;
  }
}
setInterval(watchPesResult, 4000);

async function refreshDashboard() {
  const data = await api(`/api/careers/${state.careerId}/dashboard`);
  state.dashboard = data;
  const m = data.meta;
  const f = data.features;
  state.emblemSig = m.emblem_sig || String(Date.now());

  const sbEmb = document.getElementById("sb-emblem");
  if (m.user_team_id) {
    sbEmb.src = crestUrl(m.user_team_id, state.careerId);
    sbEmb.style.visibility = "visible";
  } else {
    sbEmb.style.visibility = "hidden";
  }
  document.getElementById("sb-club-name").textContent = data.user_team ? data.user_team.name : "Liga Libre";
  document.getElementById("sb-career-meta").textContent = `${m.name} · ${m.season_label}`;
  const modeBadge = document.getElementById("sb-mode-badge");
  modeBadge.textContent = m.mode === "master_league" ? "LIGA MÁSTER" : "LIGA NORMAL";
  modeBadge.className = "badge " + (m.mode === "master_league" ? "badge-gold" : "badge-green");

  document.getElementById("tb-round-pill").textContent = m.season_finished
    ? "Temporada Finalizada"
    : `Fecha ${m.current_round} / ${m.total_rounds}`;

  const winPill = document.getElementById("tb-window-pill");
  winPill.classList.toggle("hidden", !(f.transfers && m.transfer_window_open));

  const pesPill = document.getElementById("tb-pes-pill");
  pesPill.textContent = m.pes2013_running ? "● PES 2013 abierto" : "PES 2013 cerrado";
  pesPill.className = "pill " + (m.pes2013_running ? "pill-green" : "pill-muted");

  // Show/hide Master League tabs based on feature toggles
  document.getElementById("nav-transfers").classList.toggle("hidden", !f.transfers);
  document.getElementById("nav-finances").classList.toggle("hidden", !f.finances);
  const bBox = document.getElementById("sb-budget-box");
  bBox.classList.toggle("hidden", !(f.finances && data.user_team));
  if (data.user_team) {
    document.getElementById("sb-budget-val").textContent = fmtMoney(data.user_team.budget);
  }
  if (!state.standingsDivId) state.standingsDivId = data.user_division_id || 1;
}

async function switchView(view) {
  state.currentView = view;
  document.querySelectorAll(".nav-item").forEach(b => b.classList.toggle("active", b.dataset.view === view));
  const titles = {
    dashboard: "Inicio",
    standings: "Tabla de Posiciones y Copas",
    fixtures: "Calendario de Partidos",
    squad: "Plantel y Táctica",
    transfers: "Mercado de Pases",
    finances: "Finanzas y Contratos",
    bridge: "Puente PES 2013 y Ajustes",
  };
  document.getElementById("view-title").textContent = titles[view] || view;

  try {
    if (view === "dashboard") await renderDashboard();
    else if (view === "standings") await renderStandings();
    else if (view === "fixtures") await renderFixtures();
    else if (view === "squad") await renderSquad();
    else if (view === "transfers") await renderTransfers();
    else if (view === "finances") await renderFinances();
    else if (view === "bridge") await renderBridge();
  } catch (e) {
    toast(e.message, true);
  }
}

// ------------------------------------------------------------------ VIEW: DASHBOARD

async function renderDashboard() {
  await refreshDashboard();
  const d = state.dashboard;
  const m = d.meta;
  const el = document.getElementById("view-content");

  let topBanner = "";
  if (m.season_finished) {
    topBanner = `
      <div class="season-banner">
        <div>
          <h2 style="color:#fcd34d;margin-bottom:4px;">🏆 ¡Temporada ${esc(m.season_label)} completada!</h2>
          <p class="muted">Revisa la tabla final, goleadores y ascensos/descensos. Cuando quieras, inicia la siguiente temporada.</p>
        </div>
        <button class="btn btn-gold btn-lg" onclick="nextSeasonAction()">Iniciar Nueva Temporada →</button>
      </div>`;
  } else if (d.next_fixture) {
    const nf = d.next_fixture;
    topBanner = `
      <div class="match-hero">
        <div class="match-hero-meta">
          <span class="badge ${nf.comp_type === "cup" ? "badge-cyan" : (nf.comp_type === "playoff" ? "badge-gold" : "badge-green")}">${esc(nf.comp_name)}</span>
          <span class="pill">${esc(nf.round_label)} (Semana ${nf.round_num})</span>
        </div>
        <div class="match-versus">
          <div class="match-side">
            ${crestImg(nf.home_team_id, "crest crest-xl")}
            <div class="match-side-name">${esc(nf.home_name)}</div>
            <span class="muted">LOCAL</span>
          </div>
          <div class="vs-chip">VS</div>
          <div class="match-side">
            ${crestImg(nf.away_team_id, "crest crest-xl")}
            <div class="match-side-name">${esc(nf.away_name)}</div>
            <span class="muted">VISITA</span>
          </div>
        </div>
        <div class="match-hero-actions">
          <button class="btn btn-primary btn-lg" onclick="syncAndLaunchMatch(${nf.id})">🎮 Preparar EDIT.bin y Jugar en PES 2013</button>
          <button class="btn btn-secondary btn-lg" onclick="openRecordMatchModal(${nf.id})">📝 Registrar Resultado</button>
          ${m.live_match && m.live_match.in_match ? `<button class="btn btn-gold btn-lg" onclick="openRecordMatchModal(${nf.id}, true)">📡 Importar de PES 2013 (${m.live_match.home_goals}-${m.live_match.away_goals})</button>` : ""}
          <button class="btn btn-ghost" onclick="simulateMatchAction(${nf.id})">⚡ Simular Partido</button>
        </div>
      </div>`;
  }

  // Mini standings (top 6 or around user)
  let miniRows = d.standings.slice(0, 8);
  const uIdx = d.standings.findIndex(r => r.is_user);
  if (uIdx >= 6) miniRows = d.standings.slice(Math.max(0, uIdx - 3), uIdx + 5);

  const alertsHtml = d.alerts.length
    ? d.alerts.map(a => {
        const tags = [];
        if (a.injured_rounds > 0) tags.push(`<span class="badge badge-red">Lesionado (${a.injured_rounds}f)</span>`);
        if (a.suspended_rounds > 0) tags.push(`<span class="badge badge-gold">Suspendido (${a.suspended_rounds}f)</span>`);
        if (a.stamina < 72) tags.push(`<span class="badge badge-cyan">Fatiga ${a.stamina}%</span>`);
        return `<div style="display:flex;justify-content:space-between;align-items:center;padding:7px 0;border-bottom:1px solid rgba(38,54,84,0.5);">
          <span><strong>${esc(a.name)}</strong> <span class="muted">(${a.reg_pos}, ${a.ovr})</span></span>
          <span style="display:flex;gap:5px;">${tags.join("")}</span>
        </div>`;
      }).join("")
    : `<div class="muted">Todo el plantel disponible y en óptimas condiciones.</div>`;

  el.innerHTML = `
    ${topBanner}
    <div class="dash-grid">
      <div>
        <div class="panel">
          <div class="panel-head">
            <h2>Partidos de la Fecha ${m.current_round}</h2>
            <button class="btn btn-ghost btn-sm" onclick="switchView('fixtures')">Ver calendario completo</button>
          </div>
          ${d.current_fixtures.map(f => renderFixtureRow(f, m.user_team_id)).join("") || '<div class="muted">Sin partidos en esta fecha.</div>'}
        </div>

        <div class="panel">
          <div class="panel-head"><h2>Prensa y Novedades del Club</h2></div>
          ${d.news.map(n => `
            <div class="news-item cat-${esc(n.category)}">
              <div class="news-title">${esc(n.title)} <span class="muted" style="font-weight:400;font-size:0.75rem;">· F${n.round_num}</span></div>
              <div class="news-body">${esc(n.body)}</div>
            </div>
          `).join("") || '<div class="muted">Sin noticias todavía.</div>'}
        </div>
      </div>

      <div>
        <div class="panel">
          <div class="panel-head">
            <h2>Tabla de Posiciones</h2>
            <button class="btn btn-ghost btn-sm" onclick="switchView('standings')">Tabla completa</button>
          </div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>#</th><th>Equipo</th><th class="num">PJ</th><th class="num">DG</th><th class="num">Pts</th></tr></thead>
              <tbody>
                ${miniRows.map(r => `
                  <tr class="${r.is_user ? "row-user" : ""}">
                    <td class="num">${r.pos}</td>
                    <td><div class="team-cell">${crestImg(r.team_id)} <span>${esc(r.name)}</span></div></td>
                    <td class="num">${r.pj}</td>
                    <td class="num">${r.dg > 0 ? "+" + r.dg : r.dg}</td>
                    <td class="num"><strong>${r.pts}</strong></td>
                  </tr>
                `).join("")}
              </tbody>
            </table>
          </div>
        </div>

        <div class="panel">
          <div class="panel-head"><h2>Parte Médico y Disciplina</h2></div>
          ${alertsHtml}
        </div>

        <div class="panel">
          <div class="panel-head"><h2>Goleadores</h2></div>
          ${d.top_scorers.length ? `
            <table>
              <thead><tr><th>Jugador</th><th>Club</th><th class="num">G</th><th class="num">A</th></tr></thead>
              <tbody>
                ${d.top_scorers.map(p => `
                  <tr>
                    <td><strong>${esc(p.name)}</strong></td>
                    <td class="muted">${esc(p.team_abbr)}</td>
                    <td class="num"><strong>${p.goals}</strong></td>
                    <td class="num">${p.assists}</td>
                  </tr>`).join("")}
              </tbody>
            </table>` : '<div class="muted">Aún no se han marcado goles esta temporada.</div>'}
        </div>
      </div>
    </div>
  `;
}

function renderFixtureRow(f, userTid) {
  const isUser = userTid && (f.home_team_id === userTid || f.away_team_id === userTid);
  const pen = f.home_pen != null ? ` <small class="muted">(${f.home_pen}-${f.away_pen}p)</small>` : "";
  const scoreTxt = f.played ? `${f.home_goals} - ${f.away_goals}${pen}` : "vs";
  const actionBtn = f.played
    ? `<button class="btn btn-ghost btn-sm" onclick="openMatchReportModal(${f.id})">${f.played_in_pes ? "🎮" : "📄"} Detalle</button>`
    : `<div style="display:flex;gap:5px;">
         <button class="btn btn-secondary btn-sm" onclick="openRecordMatchModal(${f.id})">Registrar</button>
         <button class="btn btn-ghost btn-sm" onclick="simulateMatchAction(${f.id})">Sim</button>
       </div>`;
  return `
    <div class="fixture-row ${isUser ? "user-fix" : ""}">
      <div class="fix-home"><span>${esc(f.home_name)}</span> ${crestImg(f.home_team_id)}</div>
      <div class="fix-score">${scoreTxt}</div>
      <div class="fix-away">${crestImg(f.away_team_id)} <span>${esc(f.away_name)}</span></div>
      <div>${actionBtn}</div>
    </div>`;
}

// ------------------------------------------------------------------ VIEW: STANDINGS & CUP

async function renderStandings() {
  const data = await api(`/api/careers/${state.careerId}/standings?division_id=${state.standingsDivId}`);
  const el = document.getElementById("view-content");
  const div = data.division || { relegation_spots: 0, promotion_spots: 0, playoff_spots: 0 };
  const n = data.standings.length;

  const divTabs = data.divisions.map(d => `
    <button class="tab-btn ${state.standingsSubTab === "table" && state.standingsDivId === d.id ? "active" : ""}"
      onclick="state.standingsDivId=${d.id};state.standingsSubTab='table';renderStandings()">${esc(d.name)}</button>
  `).join("");

  let bodyHtml = "";
  if (state.standingsSubTab === "table") {
    bodyHtml = `
      <div class="panel">
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th class="num">#</th><th>Equipo</th><th class="num">PJ</th><th class="num">PG</th>
                <th class="num">PE</th><th class="num">PP</th><th class="num">GF</th><th class="num">GC</th>
                <th class="num">DG</th><th class="num">Pts</th><th class="num">Últimos 5</th>
              </tr>
            </thead>
            <tbody>
              ${data.standings.map(r => {
                let zc = "";
                if (r.pos === 1) zc = "zone-champ";
                else if (div.promotion_spots > 0 && r.pos <= div.promotion_spots) zc = "zone-promo";
                else if (div.promotion_spots > 0 && div.playoff_spots > 0 && r.pos === div.promotion_spots + 1) zc = "zone-playoff";
                else if (div.relegation_spots > 0 && r.pos > n - div.relegation_spots) zc = "zone-rel";
                else if (div.relegation_spots > 0 && div.playoff_spots > 0 && r.pos === n - div.relegation_spots) zc = "zone-playoff";
                return `
                  <tr class="${zc} ${r.is_user ? "row-user" : ""}">
                    <td class="num"><strong>${r.pos}</strong></td>
                    <td><div class="team-cell">${crestImg(r.team_id)} <span>${esc(r.name)}</span></div></td>
                    <td class="num">${r.pj}</td><td class="num">${r.pg}</td><td class="num">${r.pe}</td><td class="num">${r.pp}</td>
                    <td class="num">${r.gf}</td><td class="num">${r.gc}</td>
                    <td class="num">${r.dg > 0 ? "+" + r.dg : r.dg}</td>
                    <td class="num"><strong style="font-size:0.98rem;">${r.pts}</strong></td>
                    <td class="num"><div class="form-pills">${r.form.map(x => `<span class="fp fp-${x}">${x}</span>`).join("")}</div></td>
                  </tr>`;
              }).join("")}
            </tbody>
          </table>
        </div>
        <div style="display:flex;gap:14px;flex-wrap:wrap;margin-top:14px;font-size:0.8rem;" class="muted">
          <span>🟡 Líder / Campeón</span>
          ${div.promotion_spots > 0 ? "<span>🔵 Ascenso directo</span>" : ""}
          ${div.playoff_spots > 0 ? "<span>🟠 Liguilla de Promoción</span>" : ""}
          ${div.relegation_spots > 0 ? "<span>🔴 Descenso directo</span>" : ""}
        </div>
      </div>`;
  } else if (state.standingsSubTab === "cup") {
    const byRound = {};
    data.cup_fixtures.forEach(f => {
      const k = `${f.comp_name} — ${f.round_label} (Semana ${f.round_num})`;
      (byRound[k] = byRound[k] || []).push(f);
    });
    const keys = Object.keys(byRound);
    bodyHtml = keys.length
      ? keys.map(k => `<div class="panel"><div class="panel-head"><h2>${esc(k)}</h2></div>${byRound[k].map(f => renderFixtureRow(f, state.dashboard.meta.user_team_id)).join("")}</div>`).join("")
      : `<div class="panel"><div class="muted">No hay partidos de copa o liguilla generados en esta temporada.</div></div>`;
  } else if (state.standingsSubTab === "leaders") {
    bodyHtml = `
      <div class="wizard-grid">
        <div class="panel">
          <div class="panel-head"><h2>Goleadores</h2></div>
          <table><thead><tr><th>#</th><th>Jugador</th><th>Club</th><th class="num">PJ</th><th class="num">Goles</th></tr></thead>
          <tbody>${data.scorers.map((p, i) => `<tr><td>${i + 1}</td><td><strong>${esc(p.name)}</strong> <span class="muted">${p.reg_pos}</span></td><td>${esc(p.team_name)}</td><td class="num">${p.matches_played}</td><td class="num"><strong>${p.goals}</strong></td></tr>`).join("") || '<tr><td colspan="5" class="muted">Sin datos aún.</td></tr>'}</tbody></table>
        </div>
        <div class="panel">
          <div class="panel-head"><h2>Asistentes</h2></div>
          <table><thead><tr><th>#</th><th>Jugador</th><th>Club</th><th class="num">PJ</th><th class="num">Asist.</th></tr></thead>
          <tbody>${data.assisters.map((p, i) => `<tr><td>${i + 1}</td><td><strong>${esc(p.name)}</strong> <span class="muted">${p.reg_pos}</span></td><td>${esc(p.team_name)}</td><td class="num">${p.matches_played}</td><td class="num"><strong>${p.assists}</strong></td></tr>`).join("") || '<tr><td colspan="5" class="muted">Sin datos aún.</td></tr>'}</tbody></table>
        </div>
      </div>
      <div class="panel">
        <div class="panel-head"><h2>Tarjetas y Suspendidos</h2></div>
        <table><thead><tr><th>Jugador</th><th>Club</th><th class="num">🟨 Amarillas</th><th class="num">🟥 Rojas</th><th class="num">Suspensión</th></tr></thead>
        <tbody>${data.cards.map(p => `<tr><td><strong>${esc(p.name)}</strong></td><td>${esc(p.team_name)}</td><td class="num">${p.yellow_cards}</td><td class="num">${p.red_cards}</td><td class="num">${p.suspended_rounds > 0 ? `<span class="badge badge-red">${p.suspended_rounds} fecha(s)</span>` : "—"}</td></tr>`).join("") || '<tr><td colspan="5" class="muted">Sin amonestaciones todavía.</td></tr>'}</tbody></table>
      </div>`;
  } else {
    bodyHtml = `
      <div class="panel">
        <div class="panel-head"><h2>Palmarés e Historial de Temporadas</h2></div>
        ${data.history.length ? `
          <table>
            <thead><tr><th>Temporada</th><th>División</th><th>🏆 Campeón</th><th>Subcampeón</th><th>Goleador</th><th>Copa</th></tr></thead>
            <tbody>${data.history.map(h => `
              <tr>
                <td><strong>${esc(h.season_label)}</strong></td>
                <td>${esc(h.division_name)}</td>
                <td><strong>${esc(h.champion_name)}</strong></td>
                <td>${esc(h.runner_up_name)}</td>
                <td>${esc(h.top_scorer_name)} (${h.top_scorer_goals})</td>
                <td>${esc(h.cup_winner_name || "—")}</td>
              </tr>`).join("")}
            </tbody>
          </table>` : '<div class="muted">Completa tu primera temporada para inaugurar el palmarés.</div>'}
      </div>`;
  }

  el.innerHTML = `
    <div class="tabs">
      ${divTabs}
      <button class="tab-btn ${state.standingsSubTab === "cup" ? "active" : ""}" onclick="state.standingsSubTab='cup';renderStandings()">🏆 Copa y Liguilla</button>
      <button class="tab-btn ${state.standingsSubTab === "leaders" ? "active" : ""}" onclick="state.standingsSubTab='leaders';renderStandings()">⚽ Goleadores y Tarjetas</button>
      <button class="tab-btn ${state.standingsSubTab === "history" ? "active" : ""}" onclick="state.standingsSubTab='history';renderStandings()">📜 Palmarés</button>
    </div>
    ${bodyHtml}
  `;
}

// ------------------------------------------------------------------ VIEW: FIXTURES

async function renderFixtures() {
  const qs = new URLSearchParams();
  if (state.fixturesRound === "current") {
    qs.set("round", state.dashboard.meta.current_round);
  } else if (state.fixturesRound !== "all") {
    qs.set("round", state.fixturesRound);
  }
  if (state.fixturesOnlyMine && state.dashboard.meta.user_team_id) {
    qs.set("team_id", state.dashboard.meta.user_team_id);
  }
  const data = await api(`/api/careers/${state.careerId}/fixtures?${qs.toString()}`);
  const el = document.getElementById("view-content");
  const selVal = state.fixturesRound === "current" ? String(data.current_round) : String(state.fixturesRound);

  // Group by round_num + comp_name
  const groups = {};
  data.fixtures.forEach(f => {
    const k = `Semana ${f.round_num} · ${f.comp_name} (${f.round_label})`;
    (groups[k] = groups[k] || []).push(f);
  });

  el.innerHTML = `
    <div class="panel">
      <div class="panel-head">
        <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;">
          <select style="width:200px;" onchange="state.fixturesRound=this.value;renderFixtures()">
            <option value="all" ${selVal === "all" ? "selected" : ""}>Todas las fechas</option>
            ${data.rounds.map(r => `<option value="${r}" ${selVal === String(r) ? "selected" : ""}>Semana ${r}${r === data.current_round ? " (Actual)" : ""}</option>`).join("")}
          </select>
          ${state.dashboard.meta.user_team_id ? `
            <label class="toggle">
              <input type="checkbox" ${state.fixturesOnlyMine ? "checked" : ""} onchange="state.fixturesOnlyMine=this.checked;if(this.checked) state.fixturesRound='all';renderFixtures()" />
              <span>Solo partidos de mi club</span>
            </label>` : ""}
        </div>
        <button class="btn btn-primary btn-sm" onclick="advanceRoundAction()">Simular resto de Fecha ${data.current_round} →</button>
      </div>
      ${Object.keys(groups).map(k => `
        <h3 style="margin:14px 0 8px;font-size:0.95rem;color:#93c5fd;">${esc(k)}</h3>
        ${groups[k].map(f => renderFixtureRow(f, state.dashboard.meta.user_team_id)).join("")}
      `).join("") || '<div class="muted">No hay partidos para este filtro.</div>'}
    </div>
  `;
}

// ------------------------------------------------------------------ VIEW: SQUAD & 2D TACTICS (PES-13-EDITOR GRADE)

const SET_PIECE_LABELS_ES = [
  "Tiro libre largo",
  "Tiro libre corto",
  "Córner izquierdo",
  "Córner derecho",
  "Penales",
  "2.º tiro libre",
  "Capitán (©)",
];

const STRATEGY_LABELS_ES = [
  "Apoyo de jugadores",
  "Rango de apoyo",
  "Cambio de posición",
  "Presión",
  "Línea defensiva",
  "Compacidad",
  "Estrategia defensiva",
];

// Bit 0=Down, 1=Down-Right, 2=Right, 3=Up-Right, 4=Up, 5=Up-Left, 6=Left, 7=Down-Left
const ARROW_VECTORS = [
  [0, 1], [0.7, 0.7], [1, 0], [0.7, -0.7], [0, -1], [-0.7, -0.7], [-1, 0], [-0.7, 0.7]
];
const ARROW_SYMBOLS = ["↓", "↘", "→", "↗", "↑", "↖", "←", "↙"];
const ARROW_NAMES_ES = ["Atrás", "Atrás-Der.", "Derecha", "Adelante-Der.", "Adelante", "Adelante-Izq.", "Izquierda", "Atrás-Izq."];

function renderNodeArrowsSvg(mask) {
  if (!mask) return "";
  let lines = "";
  for (let bit = 0; bit < 8; bit++) {
    if (!((mask >> bit) & 1)) continue;
    const [dx, dy] = ARROW_VECTORS[bit];
    const x1 = 33 + dx * 20;
    const y1 = 33 + dy * 20;
    const x2 = 33 + dx * 30;
    const y2 = 33 + dy * 30;
    // Arrowhead
    const px = -dy * 4;
    const py = dx * 4;
    const bx = 33 + dx * 24;
    const by = 33 + dy * 24;
    lines += `<line x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="#fbbf24" stroke-width="2.4" stroke-linecap="round"/>`;
    lines += `<polygon points="${x2.toFixed(1)},${y2.toFixed(1)} ${(bx + px).toFixed(1)},${(by + py).toFixed(1)} ${(bx - px).toFixed(1)},${(by - py).toFixed(1)}" fill="#fbbf24"/>`;
  }
  return `<svg class="node-arrows-svg" viewBox="0 0 66 66">${lines}</svg>`;
}

function depthToTopPct(idx, depth) {
  return idx === 0 ? 90 : Math.max(10, Math.min(84, 92 - (depth / 48) * 78));
}
function widthToLeftPct(idx, width) {
  return idx === 0 ? 50 : Math.max(8, Math.min(92, 6 + (width / 100) * 88));
}

async function renderSquad() {
  const tid = state.squadTeamId || state.dashboard.meta.user_team_id || "";
  const data = await api(`/api/careers/${state.careerId}/squad${tid ? "?team_id=" + tid : ""}`);
  state.squadTeamId = data.team.team_id;
  state._lastSquadData = data;
  const el = document.getElementById("view-content");
  const starters = data.squad.slice(0, 11);
  const bench = data.squad.slice(11);
  const canEdit = data.is_editable;
  const capSlot = (data.takers && data.takers.length >= 7) ? data.takers[6] : 0;

  if (state.selectedPitchSlot < 0 || state.selectedPitchSlot >= starters.length) {
    state.selectedPitchSlot = 0;
  }

  // Build 2D pitch nodes with 8-way run arrows, emphasis border, captain badge, and drag-and-drop!
  const pitchNodes = starters.map((p, idx) => {
    const slot = data.formation[idx] || { pos: p.reg_pos, depth: 25, width: 50, arrows: 0, emphasis: 1, marking: 255 };
    const topPct = depthToTopPct(idx, slot.depth);
    const leftPct = widthToLeftPct(idx, slot.width);
    const unavail = p.injured_rounds > 0 || p.suspended_rounds > 0;
    const isSel = state.selectedPitchSlot === idx || state.swapSelectedPlayerId === p.player_id;
    const stamColor = p.stamina >= 80 ? "#22c55e" : (p.stamina >= 65 ? "#f59e0b" : "#ef4444");
    const emphCls = idx === 0 ? "gk" : `emph-${slot.emphasis ?? 1}`;
    const tired = p.stamina < 100 ? `<span class="fatigue-chip ${fatigueClass(p.stamina)}">-${100 - p.stamina}</span>` : "";
    return `
      <div class="pitch-node ${isSel ? "selected" : ""}" data-slot="${idx}" data-pid="${p.player_id}"
           style="top:${topPct}%;left:${leftPct}%;"
           onpointerdown="onPitchNodePointerDown(event, ${idx}, ${p.player_id})"
           oncontextmenu="onPitchContextMenu(event, ${idx})"
           ondragover="onSquadDragOver(event)" ondragleave="onSquadDragLeave(event)" ondrop="onSquadDrop(event, ${p.player_id})"
           title="${esc(p.name)} (${slot.pos}, OVR ${p.ovr}, Resistencia ${p.stamina}%) — Arrastra para mover; suéltalo sobre otro para intercambiar; clic derecho para la posición">
        ${tired}
        ${renderNodeArrowsSvg(slot.arrows || 0)}
        <div class="node-circle ${emphCls} ${unavail ? "unavail" : ""}" style="z-index:2;">
          ${p.ovr}
          ${idx === capSlot ? '<span class="cap-badge" title="Capitán">C</span>' : ""}
        </div>
        <div class="node-pos">${esc(slot.pos)}</div>
        <div class="node-name">${esc(p.name.split(" ").slice(-1)[0])}</div>
        <div class="stamina-bar"><div class="stamina-fill" style="width:${p.stamina}%;background:${stamColor};"></div></div>
      </div>`;
  }).join("");

  // Selected starter inspector + Set pieces + Team Strategy tabs (mirrors PES-13-EDITOR TacticsDialog)
  const selSlotIdx = state.selectedPitchSlot;
  const selPlayer = starters[selSlotIdx];
  const selForm = data.formation[selSlotIdx] || { pos: "GK", depth: 4, width: 50, arrows: 0, emphasis: 1, marking: 255 };
  const arrowGrid = [5, 4, 3, 6, -1, 2, 7, 0, 1];
  const dis = canEdit ? "" : "disabled";

  let tacticsBody = "";
  if (state.tacticsTab === "player" && selPlayer) {
    tacticsBody = `
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
        <div>
          <strong>#${selPlayer.shirt_number} ${esc(selPlayer.name)}</strong>
          <span class="muted">(${selSlotIdx === 0 ? "Arquero" : `Titular #${selSlotIdx + 1}`} · Nat: ${selPlayer.reg_pos})</span>
        </div>
        ${canEdit ? `<button class="btn btn-secondary btn-sm" onclick="startSwapFromStarter(${selPlayer.player_id})">⇄ Intercambiar</button>` : ""}
      </div>
      <div style="display:grid;grid-template-columns:1fr auto;gap:14px;align-items:start;">
        <div>
          <div class="form-row">
            <label>Posición táctica en cancha</label>
            <select ${selSlotIdx === 0 || !canEdit ? "disabled" : ""} onchange="updatePitchSlotField(${selSlotIdx}, {pos_name: this.value})">
              ${(data.positions_list || []).map(pos => `<option value="${pos}" ${pos === selForm.pos ? "selected" : ""}>${pos}</option>`).join("")}
            </select>
          </div>
          <div class="form-row">
            <label>Énfasis (actitud)</label>
            <select ${dis} onchange="updatePitchSlotField(${selSlotIdx}, {emphasis: Number(this.value)})">
              <option value="0" ${selForm.emphasis === 0 ? "selected" : ""}>🛡️ Defensivo (borde azul)</option>
              <option value="1" ${selForm.emphasis === 1 ? "selected" : ""}>⚖️ Equilibrado (borde verde)</option>
              <option value="2" ${selForm.emphasis === 2 ? "selected" : ""}>⚔️ Ofensivo (borde naranja)</option>
            </select>
          </div>
          <div class="form-row" style="margin-bottom:0;">
            <label>Marca personal</label>
            <select ${dis} onchange="updatePitchSlotField(${selSlotIdx}, {marking: Number(this.value)})">
              <option value="255" ${(selForm.marking === 255 || selForm.marking > 10) ? "selected" : ""}>(Ninguna)</option>
              ${Array.from({ length: 11 }, (_, i) => `<option value="${i}" ${selForm.marking === i ? "selected" : ""}>Jugador rival #${i + 1}</option>`).join("")}
            </select>
          </div>
        </div>
        <div style="text-align:center;">
          <label class="muted" style="font-size:0.78rem;font-weight:700;">Flechas de desmarque</label>
          <div class="arrow-compass">
            ${arrowGrid.map(bit => {
              if (bit < 0) return `<div class="arrow-center">RUN</div>`;
              const on = ((selForm.arrows || 0) >> bit) & 1;
              return `<button class="arrow-btn ${on ? "on" : ""}" ${dis} title="${ARROW_NAMES_ES[bit]}"
                onclick="togglePitchArrow(${selSlotIdx}, ${bit})">${ARROW_SYMBOLS[bit]}</button>`;
            }).join("")}
          </div>
        </div>
      </div>`;
  } else if (state.tacticsTab === "pieces") {
    const takers = data.takers || [0, 0, 0, 0, 0, 0, 0];
    tacticsBody = SET_PIECE_LABELS_ES.map((lbl, k) => `
      <div class="taker-row">
        <span class="muted">${lbl}</span>
        <select ${dis} onchange="updateTaker(${k}, Number(this.value))">
          ${data.squad.map((p, sIdx) => `<option value="${sIdx}" ${takers[k] === sIdx ? "selected" : ""}>#${p.shirt_number} ${esc(p.name)} (${p.reg_pos}, ${p.ovr})</option>`).join("")}
        </select>
      </div>`).join("");
  } else {
    const strat = data.strategy || [60, 55, 50, 55, 55, 50, 50];
    tacticsBody = STRATEGY_LABELS_ES.map((lbl, k) => `
      <div class="slider-row">
        <span class="muted">${lbl}</span>
        <input type="range" min="0" max="100" step="5" value="${strat[k] ?? 50}" ${dis}
          oninput="document.getElementById('strat-val-${k}').textContent=this.value"
          onchange="updateStrategySlider(${k}, Number(this.value))" />
        <strong id="strat-val-${k}" style="text-align:right;">${strat[k] ?? 50}</strong>
      </div>`).join("");
  }

  const swapPlayerObj = state.swapSelectedPlayerId ? data.squad.find(x => x.player_id === state.swapSelectedPlayerId) : null;

  const renderPlayerRow = (p, idx, isStarter) => {
    const sel = state.swapSelectedPlayerId === p.player_id || (isStarter && state.selectedPitchSlot === idx && !state.swapSelectedPlayerId);
    const statusBadges = [];
    if (idx === capSlot) statusBadges.push(`<span class="badge badge-gold">©</span>`);
    if (p.injured_rounds > 0) statusBadges.push(`<span class="badge badge-red">LES ${p.injured_rounds}f</span>`);
    if (p.suspended_rounds > 0) statusBadges.push(`<span class="badge badge-gold">SUSP ${p.suspended_rounds}f</span>`);
    if (p.loan_from_team_id > 0) statusBadges.push(`<span class="badge badge-cyan">CED</span>`);
    const diff = (p.ovr || 0) - (p.base_ovr || p.ovr || 0);
    const diffBadge = diff > 0
      ? ` <span title="Subió +${diff} OVR desde el inicio" style="color:#34d399;font-size:0.74rem;font-weight:800;">▲+${diff}</span>`
      : (diff < 0 ? ` <span title="Bajó ${diff} OVR desde el inicio" style="color:#f87171;font-size:0.74rem;font-weight:800;">▼${diff}</span>` : "");
    const posShown = isStarter && data.formation[idx] ? data.formation[idx].pos : p.reg_pos;
    return `
      <tr class="squad-row ${isStarter ? "row-starter" : "row-bench"} ${sel ? "row-swap-selected" : ""}" data-pid="${p.player_id}"
          ${canEdit ? `draggable="true" ondragstart="onSquadDragStart(event, ${p.player_id})" ondragover="onSquadDragOver(event)" ondragleave="onSquadDragLeave(event)" ondrop="onSquadDrop(event, ${p.player_id})"` : ""}
          onclick="${canEdit ? `onPlayerSwapClick(${p.player_id}, ${isStarter ? idx : -1})` : ""}">
        <td class="num">${isStarter ? `<span class="badge badge-green">${idx + 1}</span>` : `<span class="muted">S${idx - 10}</span>`}</td>
        <td class="num">${p.shirt_number || "-"}</td>
        <td><span class="pos-tag pos-${posGroup(posShown)}">${esc(posShown)}</span></td>
        <td>
          <strong>${esc(p.name)}</strong> ${statusBadges.join(" ")}
        </td>
        <td class="num"><span class="ovr-pill ${ovrClass(p.ovr)}">${p.ovr}</span>${diffBadge}</td>
        <td class="num">${p.age}</td>
        <td class="num">${formArrow(p.form)}</td>
        <td class="num">${p.stamina < 100 ? `<span class="fatigue-chip static ${fatigueClass(p.stamina)}" title="Resistencia ${p.stamina}%">Fatiga ${100 - p.stamina}%</span>` : `<span class="muted">—</span>`}</td>
        <td class="num">${p.goals}/${p.assists}</td>
        <td onclick="event.stopPropagation()">
          <button class="btn btn-ghost btn-sm" onclick="openPlayerModal(${p.player_id})">Ficha</button>
        </td>
      </tr>`;
  };

  el.innerHTML = `
    <div class="panel" style="padding:14px 18px;">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
          ${crestImg(data.team.team_id, "crest crest-md")}
          <select style="width:220px;" onchange="state.squadTeamId=Number(this.value);state.swapSelectedPlayerId=null;state.selectedPitchSlot=0;renderSquad()">
            ${data.teams_list.map(t => `<option value="${t.team_id}" ${t.team_id === data.team.team_id ? "selected" : ""}>${esc(t.name)}${t.is_user ? " ★" : ""}</option>`).join("")}
          </select>
          <span class="pill pill-cyan">Esquema: ${esc(data.shape || data.team.formation_name)}</span>
        </div>
        ${canEdit ? `
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
            <select style="width:150px;" onchange="if(this.value) applyFormationPreset(this.value)">
              <option value="">Preset formación...</option>
              ${data.presets.map(pr => `<option value="${pr}">${pr}</option>`).join("")}
            </select>
            <select style="width:175px;" onchange="if(this.value) copyTacticsFrom(Number(this.value))">
              <option value="">Copiar táctica de...</option>
              ${data.teams_list.filter(t => t.team_id !== data.team.team_id).map(t => `<option value="${t.team_id}">${esc(t.name)}</option>`).join("")}
            </select>
            <button class="btn btn-secondary btn-sm" onclick="autoPickXI()">✨ Mejor XI</button>
            <button class="btn btn-primary btn-sm" onclick="syncEditBin(false)">Guardar en EDIT.bin</button>
          </div>` : `<span class="muted">Vista de solo lectura (equipo rival)</span>`}
      </div>
      ${swapPlayerObj ? `
        <div style="margin-top:10px;padding:8px 12px;border-radius:8px;background:rgba(245,158,11,0.16);border:1px solid #f59e0b;display:flex;justify-content:space-between;align-items:center;">
          <span>⇄ Haz clic en otro jugador (de la lista o cancha) para intercambiarlo con <strong>${esc(swapPlayerObj.name)}</strong></span>
          <button class="btn btn-ghost btn-sm" onclick="state.swapSelectedPlayerId=null;renderSquad()">Cancelar</button>
        </div>` : (canEdit ? `<div class="muted" style="margin-top:8px;font-size:0.8rem;">💡 <strong>Arrastra</strong> en la cancha para mover · <strong>suelta un jugador sobre otro</strong> (cancha o listas) para intercambiarlos · <strong>clic derecho</strong> en la cancha para elegir la posición.</div>` : "")}
    </div>

    <div class="squad-layout">
      <div>
        <div class="panel" style="padding:14px;margin-bottom:14px;">
          <div id="tactics-pitch" class="pitch">
            <div class="pitch-line-mid"></div>
            <div class="pitch-circle"></div>
            <div class="pitch-box-top"></div>
            <div class="pitch-box-bot"></div>
            ${pitchNodes}
          </div>
        </div>

        <div class="panel" style="padding:14px;">
          <div class="tabs" style="margin-bottom:12px;">
            <button class="tab-btn ${state.tacticsTab === "player" ? "active" : ""}" onclick="state.tacticsTab='player';renderSquad()">🎯 Jugador</button>
            <button class="tab-btn ${state.tacticsTab === "pieces" ? "active" : ""}" onclick="state.tacticsTab='pieces';renderSquad()">🚩 Balón Parado y ©</button>
            <button class="tab-btn ${state.tacticsTab === "strategy" ? "active" : ""}" onclick="state.tacticsTab='strategy';renderSquad()">⚙️ Estrategia</button>
          </div>
          ${tacticsBody}
        </div>
      </div>

      <div>
        <div class="panel squad-block starters" style="padding:14px;margin-bottom:14px;">
          <h3 class="squad-title">11 inicial</h3>
          ${squadTable(starters.map((p, i) => renderPlayerRow(p, i, true)).join(""))}
        </div>
        <div class="panel squad-block subs" style="padding:14px;">
          <h3 class="squad-title">Suplentes (${bench.length})</h3>
          ${squadTable(bench.map((p, i) => renderPlayerRow(p, i + 11, false)).join(""))}
        </div>
      </div>
    </div>
  `;
}

function squadTable(rows) {
  return `<div class="table-wrap"><table>
    <thead><tr><th class="num">Nº</th><th class="num">#</th><th>Pos</th><th>Jugador</th><th class="num">OVR</th><th class="num">Edad</th><th class="num">For</th><th class="num">Fatiga</th><th class="num">G/A</th><th></th></tr></thead>
    <tbody>${rows}</tbody></table></div>`;
}

function fatigueClass(stamina) {
  return stamina >= 80 ? "low" : (stamina >= 65 ? "mid" : "high");
}

// ---- Drag & drop between squad rows and pitch nodes
async function swapPlayers(a, b) {
  if (!a || !b || a === b) return;
  state.swapSelectedPlayerId = null;
  try {
    await api(`/api/careers/${state.careerId}/squad/swap`, {
      method: "POST",
      body: JSON.stringify({ team_id: state.squadTeamId, player_a: a, player_b: b }),
    });
    renderSquad();
  } catch (e) {
    toast(e.message, true);
  }
}
function onSquadDragStart(ev, pid) {
  ev.dataTransfer.effectAllowed = "move";
  ev.dataTransfer.setData("text/plain", String(pid));
}
function onSquadDragOver(ev) {
  if (!state._lastSquadData?.is_editable) return;
  ev.preventDefault();
  ev.currentTarget.classList.add("drop-target");
}
function onSquadDragLeave(ev) {
  ev.currentTarget.classList.remove("drop-target");
}
function onSquadDrop(ev, pid) {
  ev.preventDefault();
  ev.currentTarget.classList.remove("drop-target");
  swapPlayers(Number(ev.dataTransfer.getData("text/plain")), pid);
}

// ---- Right click on the board: pick the tactical position
const POS_SPOT = {
  CWP: [6, 50], CB: [10, 50], LB: [13, 12], RB: [13, 88], DMF: [18, 50], CMF: [24, 50],
  LMF: [26, 12], RMF: [26, 88], AMF: [31, 50], LWF: [40, 14], RWF: [40, 86], SS: [38, 50], CF: [43, 50],
};
function closePosMenu() {
  document.getElementById("pos-menu")?.remove();
}
function onPitchContextMenu(ev, slotIdx) {
  ev.preventDefault();
  closePosMenu();
  const data = state._lastSquadData;
  if (!data?.is_editable || slotIdx === 0) return;
  state.selectedPitchSlot = slotIdx;
  const cur = data.formation[slotIdx] || {};
  const menu = document.createElement("div");
  menu.id = "pos-menu";
  menu.className = "pos-menu";
  for (const pos of (data.positions_list || []).filter(x => x !== "GK")) {
    const b = document.createElement("button");
    b.textContent = pos;
    b.className = `pos-tag pos-${posGroup(pos)}${pos === cur.pos ? " current" : ""}`;
    b.onclick = () => {
      closePosMenu();
      const [depth, spotW] = POS_SPOT[pos] || [cur.depth, cur.width];
      // central roles keep the player's side so two CBs do not stack on top of each other
      const width = spotW === 50 ? Math.max(28, Math.min(72, cur.width ?? 50)) : spotW;
      updatePitchSlotField(slotIdx, { pos_name: pos, depth, width });
    };
    menu.appendChild(b);
  }
  document.body.appendChild(menu);
  menu.style.left = Math.min(ev.clientX, window.innerWidth - menu.offsetWidth - 8) + "px";
  menu.style.top = Math.min(ev.clientY, window.innerHeight - menu.offsetHeight - 8) + "px";
}
document.addEventListener("pointerdown", (e) => { if (!e.target.closest("#pos-menu")) closePosMenu(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closePosMenu(); });

// Drag & drop on 2D pitch (with click fallback to select starter or complete swap)
function onPitchNodePointerDown(ev, slotIdx, pid) {
  if (ev.button !== 0) return;
  ev.preventDefault();
  const data = state._lastSquadData;
  const canEdit = data?.is_editable;
  if (state.swapSelectedPlayerId && canEdit) {
    onPlayerSwapClick(pid, slotIdx);
    return;
  }
  const pitchEl = document.getElementById("tactics-pitch");
  const nodeEl = ev.currentTarget;
  if (!pitchEl || !nodeEl) return;

  const startX = ev.clientX;
  const startY = ev.clientY;
  let moved = false;
  let curDepth = data.formation[slotIdx]?.depth ?? 25;
  let curWidth = data.formation[slotIdx]?.width ?? 50;

  const onMove = (e) => {
    if (!canEdit) return;
    const dx = e.clientX - startX;
    const dy = e.clientY - startY;
    if (!moved && Math.hypot(dx, dy) < 5) return;
    moved = true;
    nodeEl.classList.add("dragging");
    const rect = pitchEl.getBoundingClientRect();
    const xPct = Math.max(6, Math.min(94, ((e.clientX - rect.left) / rect.width) * 100));
    const yPct = Math.max(10, Math.min(84, ((e.clientY - rect.top) / rect.height) * 100));
    nodeEl.style.left = xPct + "%";
    nodeEl.style.top = yPct + "%";
    curWidth = Math.max(4, Math.min(96, Math.round(((xPct - 6) / 88) * 100)));
    curDepth = Math.max(3, Math.min(48, Math.round(((92 - yPct) / 78) * 48)));
  };

  const onUp = async (e) => {
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", onUp);
    nodeEl.classList.remove("dragging");
    if (moved && canEdit) {
      const target = document.elementsFromPoint(e.clientX, e.clientY)
        .map(x => x.closest(".pitch-node, .squad-row"))
        .find(x => x && x !== nodeEl && Number(x.dataset.pid) !== pid);
      if (target) return swapPlayers(pid, Number(target.dataset.pid));
      if (slotIdx === 0) return renderSquad(); // the keeper keeps his spot
    }
    state.selectedPitchSlot = slotIdx;
    if (moved && canEdit && slotIdx > 0) {
      await updatePitchSlotField(slotIdx, { depth: curDepth, width: curWidth });
    } else {
      state.tacticsTab = "player";
      renderSquad();
    }
  };

  window.addEventListener("pointermove", onMove);
  window.addEventListener("pointerup", onUp);
}

function startSwapFromStarter(pid) {
  state.swapSelectedPlayerId = pid;
  renderSquad();
}

async function updatePitchSlotField(slotIdx, fields) {
  try {
    await api(`/api/careers/${state.careerId}/squad/formation`, {
      method: "POST",
      body: JSON.stringify({ team_id: state.squadTeamId, slot: slotIdx, ...fields }),
    });
    renderSquad();
  } catch (e) {
    toast(e.message, true);
  }
}

async function togglePitchArrow(slotIdx, bit) {
  const cur = state._lastSquadData?.formation?.[slotIdx]?.arrows || 0;
  const next = cur ^ (1 << bit);
  await updatePitchSlotField(slotIdx, { arrows: next });
}

async function updateTaker(idx, squadSlot) {
  const takers = [...(state._lastSquadData?.takers || [0, 0, 0, 0, 0, 0, 0])];
  takers[idx] = squadSlot;
  try {
    await api(`/api/careers/${state.careerId}/squad/takers`, {
      method: "POST",
      body: JSON.stringify({ team_id: state.squadTeamId, takers }),
    });
    state._lastSquadData.takers = takers;
    if (idx === 6) renderSquad(); // Refresh captain © badge
    else toast("Lanzador actualizado.");
  } catch (e) {
    toast(e.message, true);
  }
}

async function updateStrategySlider(idx, val) {
  const sliders = [...(state._lastSquadData?.strategy || [60, 55, 50, 55, 55, 50, 50])];
  sliders[idx] = val;
  try {
    await api(`/api/careers/${state.careerId}/squad/strategy`, {
      method: "POST",
      body: JSON.stringify({ team_id: state.squadTeamId, sliders }),
    });
    state._lastSquadData.strategy = sliders;
  } catch (e) {
    toast(e.message, true);
  }
}

async function copyTacticsFrom(srcTeamId) {
  try {
    await api(`/api/careers/${state.careerId}/squad/copy_tactics`, {
      method: "POST",
      body: JSON.stringify({ team_id: state.squadTeamId, source_team_id: srcTeamId }),
    });
    toast("Formación y estrategia copiadas correctamente.");
    renderSquad();
  } catch (e) {
    toast(e.message, true);
  }
}

async function onPlayerSwapClick(pid, starterIdx = -1) {
  if (!state.swapSelectedPlayerId) {
    state.swapSelectedPlayerId = pid;
    if (starterIdx >= 0) state.selectedPitchSlot = starterIdx;
    renderSquad();
    return;
  }
  if (state.swapSelectedPlayerId === pid) {
    state.swapSelectedPlayerId = null;
    renderSquad();
    return;
  }
  const a = state.swapSelectedPlayerId;
  state.swapSelectedPlayerId = null;
  try {
    await api(`/api/careers/${state.careerId}/squad/swap`, {
      method: "POST",
      body: JSON.stringify({ team_id: state.squadTeamId, player_a: a, player_b: pid }),
    });
    renderSquad();
  } catch (e) {
    toast(e.message, true);
  }
}

async function autoPickXI() {
  try {
    await api(`/api/careers/${state.careerId}/squad/autopick`, {
      method: "POST",
      body: JSON.stringify({ team_id: state.squadTeamId }),
    });
    toast("Mejor XI disponible seleccionado (excluyendo lesionados y suspendidos).");
    renderSquad();
  } catch (e) {
    toast(e.message, true);
  }
}

async function applyFormationPreset(preset) {
  try {
    await api(`/api/careers/${state.careerId}/squad/formation`, {
      method: "POST",
      body: JSON.stringify({ team_id: state.squadTeamId, preset }),
    });
    toast(`Formación cambiada a ${preset}.`);
    renderSquad();
  } catch (e) {
    toast(e.message, true);
  }
}

function openPlayerModal(pid) {
  const data = state._lastSquadData;
  if (!data) return;
  const p = data.squad.find(x => x.player_id === pid);
  if (!p) return;
  const ab = JSON.parse(p.abilities_json || "[]");
  const abNames = data.abilities_es || [];
  const isMine = p.team_id === state.dashboard.meta.user_team_id;
  const canSell = isMine && state.dashboard.features.transfers && state.dashboard.meta.transfer_window_open && !p.loan_from_team_id;

  const statColor = v => v >= 95 ? "#f87171" : (v >= 90 ? "#fb923c" : (v >= 80 ? "#facc15" : (v >= 75 ? "#4ade80" : "#cbd5e1")));

  openModal(`
    <div class="modal-head">
      <div>
        <h3>${esc(p.name)} <span class="ovr-pill ${ovrClass(p.ovr)}">${p.ovr}</span></h3>
        <div class="muted">${p.reg_pos} · ${p.age} años · ${p.height} cm · ${p.weight} kg · Pie ${p.foot ? "Izquierdo" : "Derecho"}</div>
      </div>
      <button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button>
    </div>

    <div class="stat-cards">
      <div class="stat-card"><div class="lbl">Valor de Mercado</div><div class="val">${fmtMoney(p.market_value)}</div></div>
      <div class="stat-card"><div class="lbl">Salario / Contrato</div><div class="val">${fmtMoney(p.wage)} <small class="muted">(${p.contract_years}a)</small></div></div>
      <div class="stat-card"><div class="lbl">Temporada</div><div class="val">${p.matches_played} PJ · ${p.goals}G ${p.assists}A</div></div>
    </div>

    ${isMine ? `
      <div style="display:flex;gap:10px;align-items:center;margin-bottom:16px;flex-wrap:wrap;">
        <label class="muted">Dorsal:</label>
        <input id="mod-shirt-num" type="number" min="1" max="99" value="${p.shirt_number}" style="width:80px;" />
        <button class="btn btn-secondary btn-sm" onclick="saveShirtNumber(${p.player_id})">Guardar Dorsal</button>
        ${canSell ? `<button class="btn btn-danger btn-sm" style="margin-left:auto;" onclick="sellPlayerAction(${p.player_id})">Vender Jugador</button>` : ""}
      </div>` : ""}

    <h4 style="margin-bottom:10px;color:#93c5fd;">Habilidades PES 2013</h4>
    <div class="abil-grid">
      ${abNames.map((nm, i) => `
        <div class="abil-row">
          <span class="muted">${esc(nm)}</span>
          <strong style="color:${statColor(ab[i] || 50)};">${ab[i] ?? "-"}</strong>
        </div>`).join("")}
    </div>
  `);
}

async function saveShirtNumber(pid) {
  const num = Number(document.getElementById("mod-shirt-num").value);
  try {
    await api(`/api/careers/${state.careerId}/squad/number`, {
      method: "POST",
      body: JSON.stringify({ player_id: pid, shirt_number: num }),
    });
    toast(`Dorsal actualizado a #${num}.`);
    closeModal();
    renderSquad();
  } catch (e) {
    toast(e.message, true);
  }
}

async function sellPlayerAction(pid) {
  const p = state._lastSquadData?.squad.find(x => x.player_id === pid);
  if (!confirm(`¿Vender a ${p ? p.name : "este jugador"} en el mercado actual?`)) return;
  try {
    const res = await api(`/api/careers/${state.careerId}/transfers/sell`, {
      method: "POST",
      body: JSON.stringify({ player_id: pid }),
    });
    toast(res.message);
    closeModal();
    await refreshDashboard();
    renderSquad();
  } catch (e) {
    toast(e.message, true);
  }
}

// ------------------------------------------------------------------ VIEW: TRANSFERS (MASTER LEAGUE)

async function renderTransfers(q = "", pos = "", minOvr = 68, maxAge = 35, freeOnly = false) {
  const qs = new URLSearchParams({ q, pos, min_ovr: minOvr, max_age: maxAge, free_only: freeOnly ? "1" : "0" });
  const data = await api(`/api/careers/${state.careerId}/transfers?${qs.toString()}`);
  state._transferPlayers = data.players;
  const el = document.getElementById("view-content");

  el.innerHTML = `
    <div class="panel">
      <div class="panel-head">
        <h2>Buscador Global (+8.800 jugadores de tu EDIT.bin)</h2>
        <div style="display:flex;gap:10px;align-items:center;">
          <span class="pill ${data.window_open ? "pill-green" : "pill-red"}">${data.window_open ? "Ventana de Fichajes ABIERTA" : "Ventana CERRADA"}</span>
          <span class="pill pill-gold">Presupuesto: ${fmtMoney(data.budget)}</span>
        </div>
      </div>

      <div style="display:grid;grid-template-columns:2fr 1fr 1fr 1fr auto auto;gap:10px;align-items:end;margin-bottom:14px;">
        <div><label class="muted">Nombre o club</label><input id="tr-q" type="text" value="${esc(q)}" placeholder="Ej: Vidal, Colo-Colo, Messi..." onkeydown="if(event.key==='Enter') searchTransfers()" /></div>
        <div><label class="muted">Posición</label>
          <select id="tr-pos">
            <option value="">Todas</option>
            ${["GK","CB","LB","RB","DMF","CMF","LMF","RMF","AMF","LWF","RWF","SS","CF"].map(p => `<option value="${p}" ${pos === p ? "selected" : ""}>${p}</option>`).join("")}
          </select>
        </div>
        <div><label class="muted">OVR Mín.</label><input id="tr-ovr" type="number" min="40" max="99" value="${minOvr}" /></div>
        <div><label class="muted">Edad Máx.</label><input id="tr-age" type="number" min="16" max="45" value="${maxAge}" /></div>
        <label class="toggle" style="padding-bottom:9px;"><input id="tr-free" type="checkbox" ${freeOnly ? "checked" : ""} /> <span>Libres</span></label>
        <button class="btn btn-primary" onclick="searchTransfers()">Buscar</button>
      </div>

      <div class="table-wrap">
        <table>
          <thead><tr><th>Pos</th><th>Jugador</th><th>Club Actual</th><th class="num">Edad</th><th class="num">OVR</th><th class="num">Valor</th><th class="num">Salario</th><th></th></tr></thead>
          <tbody>
            ${data.players.map(p => `
              <tr>
                <td><span class="pos-tag pos-${posGroup(p.reg_pos)}">${p.reg_pos}</span></td>
                <td><strong>${esc(p.name)}</strong></td>
                <td class="muted">${esc(p.team_name)}</td>
                <td class="num">${p.age}</td>
                <td class="num"><span class="ovr-pill ${ovrClass(p.ovr)}">${p.ovr}</span></td>
                <td class="num">${p.team_id === 0 ? '<span class="badge badge-green">LIBRE</span>' : fmtMoney(p.market_value)}</td>
                <td class="num">${fmtMoney(p.wage)}</td>
                <td>
                  <button class="btn btn-secondary btn-sm" ${data.window_open ? "" : "disabled"}
                    onclick="openTransferOfferModal(${p.player_id})">Negociar</button>
                </td>
              </tr>`).join("") || '<tr><td colspan="8" class="muted">No se encontraron jugadores con esos filtros.</td></tr>'}
          </tbody>
        </table>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head"><h2>Últimos Movimientos del Mercado</h2></div>
      ${data.recent_transfers.length ? `
        <table>
          <thead><tr><th>Fecha</th><th>Jugador</th><th>Desde</th><th>Hacia</th><th>Tipo</th><th class="num">Monto</th></tr></thead>
          <tbody>${data.recent_transfers.map(t => `
            <tr>
              <td class="muted">T${t.season} · F${t.round_num}</td>
              <td><strong>${esc(t.player_name)}</strong></td>
              <td>${esc(t.from_team_name)}</td>
              <td><strong>${esc(t.to_team_name)}</strong></td>
              <td><span class="badge badge-cyan">${esc(t.kind)}</span></td>
              <td class="num">${t.fee ? fmtMoney(t.fee) : "Gratis"}</td>
            </tr>`).join("")}
          </tbody>
        </table>` : '<div class="muted">Aún no se han concretado fichajes en esta carrera.</div>'}
    </div>
  `;
}

function searchTransfers() {
  renderTransfers(
    document.getElementById("tr-q").value.trim(),
    document.getElementById("tr-pos").value,
    Number(document.getElementById("tr-ovr").value || 60),
    Number(document.getElementById("tr-age").value || 45),
    document.getElementById("tr-free").checked
  );
}

function openTransferOfferModal(pid) {
  const p = (state._transferPlayers || []).find(x => x.player_id === pid);
  if (!p) return;
  const isFree = p.team_id === 0;
  openModal(`
    <div class="modal-head">
      <h3>Negociar por ${esc(p.name)} (${p.ovr} OVR)</h3>
      <button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button>
    </div>
    <p class="muted" style="margin-bottom:14px;">Club actual: <strong>${esc(p.team_name)}</strong> · Valor estimado: <strong>${fmtMoney(p.market_value)}</strong> · Salario actual: <strong>${fmtMoney(p.wage)}/año</strong></p>

    <div class="form-row">
      <label>Tipo de operación</label>
      <select id="off-kind" onchange="onOfferKindChange(${p.market_value}, ${isFree})">
        <option value="transfer">${isFree ? "Fichaje Libre (€0)" : "Compra Definitiva"}</option>
        ${isFree ? "" : '<option value="loan">Préstamo (1 temporada)</option>'}
      </select>
    </div>
    <div class="form-row">
      <label>Oferta al club (€)</label>
      <input id="off-fee" type="number" step="50000" value="${isFree ? 0 : p.market_value}" ${isFree ? "readonly" : ""} />
    </div>
    <div class="form-row">
      <label>Salario anual ofrecido al jugador (€)</label>
      <input id="off-wage" type="number" step="5000" value="${Math.round(p.wage * 1.05)}" />
    </div>
    <div id="off-response" style="margin:12px 0;"></div>
    <div style="display:flex;justify-content:flex-end;gap:10px;margin-top:14px;">
      <button class="btn btn-ghost" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" onclick="submitTransferOffer(${p.player_id})">Enviar Oferta</button>
    </div>
  `);
}

function onOfferKindChange(val, isFree) {
  const kind = document.getElementById("off-kind").value;
  document.getElementById("off-fee").value = kind === "loan" ? Math.round(val * 0.14) : (isFree ? 0 : val);
}

async function submitTransferOffer(pid) {
  try {
    const res = await api(`/api/careers/${state.careerId}/transfers/offer`, {
      method: "POST",
      body: JSON.stringify({
        player_id: pid,
        kind: document.getElementById("off-kind").value,
        fee: Number(document.getElementById("off-fee").value || 0),
        wage: Number(document.getElementById("off-wage").value || 50000),
      }),
    });
    if (res.accepted) {
      toast(res.message);
      closeModal();
      await refreshDashboard();
      renderTransfers();
    } else {
      document.getElementById("off-response").innerHTML = `<div class="news-item cat-injury">${esc(res.message)}</div>`;
      if (res.counter_fee != null) document.getElementById("off-fee").value = res.counter_fee;
      if (res.counter_wage != null) document.getElementById("off-wage").value = res.counter_wage;
    }
  } catch (e) {
    toast(e.message, true);
  }
}

// ------------------------------------------------------------------ VIEW: FINANCES & CONTRACTS

async function renderFinances() {
  const data = await api(`/api/careers/${state.careerId}/finances`);
  state._financeContracts = data.squad_contracts || [];
  const el = document.getElementById("view-content");
  if (!data.team) {
    el.innerHTML = `<div class="panel"><div class="muted">No hay club seleccionado en esta partida.</div></div>`;
    return;
  }

  el.innerHTML = `
    <div class="stat-cards">
      <div class="stat-card"><div class="lbl">Presupuesto Disponible</div><div class="val" style="color:#34d399;">${fmtMoney(data.team.budget)}</div></div>
      <div class="stat-card"><div class="lbl">Masa Salarial Anual</div><div class="val">${fmtMoney(data.wage_total)}</div></div>
      <div class="stat-card"><div class="lbl">Prestigio del Club</div><div class="val">${data.team.prestige} / 99</div></div>
    </div>

    <div class="wizard-grid">
      <div class="panel">
        <div class="panel-head"><h2>Contratos del Plantel</h2></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Jugador</th><th class="num">OVR</th><th class="num">Salario</th><th class="num">Resta</th><th></th></tr></thead>
            <tbody>
              ${data.squad_contracts.map(p => `
                <tr>
                  <td><strong>${esc(p.name)}</strong> <span class="muted">${p.reg_pos}</span></td>
                  <td class="num">${p.ovr}</td>
                  <td class="num">${fmtMoney(p.wage)}</td>
                  <td class="num">${p.loan_from_team_id ? '<span class="badge badge-cyan">Préstamo</span>' : `<span class="badge ${p.contract_years <= 1 ? "badge-red" : "badge-green"}">${p.contract_years} año(s)</span>`}</td>
                  <td>${p.loan_from_team_id ? "" : `<button class="btn btn-ghost btn-sm" onclick="renewContractPrompt(${p.player_id})">Renovar</button>`}</td>
                </tr>`).join("")}
            </tbody>
          </table>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head"><h2>Libro Contable (Últimos movimientos)</h2></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Fecha</th><th>Detalle</th><th class="num">Monto</th></tr></thead>
            <tbody>
              ${data.ledger.map(l => `
                <tr>
                  <td class="muted">T${l.season}·F${l.round_num}</td>
                  <td>${esc(l.description)}</td>
                  <td class="num" style="color:${l.amount >= 0 ? "#34d399" : "#f87171"};font-weight:700;">${l.amount >= 0 ? "+" : ""}${fmtMoney(l.amount)}</td>
                </tr>`).join("") || '<tr><td colspan="3" class="muted">Sin movimientos registrados aún.</td></tr>'}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  `;
}

async function renewContractPrompt(pid) {
  const p = (state._financeContracts || []).find(x => x.player_id === pid);
  if (!p) return;
  const years = prompt(`¿Por cuántos años quieres renovar a ${p.name}? (1-5)`, "3");
  if (!years) return;
  const wage = prompt(`Salario anual ofrecido a ${p.name} (€):`, String(Math.round(p.wage * 1.05)));
  if (!wage) return;
  try {
    const res = await api(`/api/careers/${state.careerId}/contracts/renew`, {
      method: "POST",
      body: JSON.stringify({ player_id: pid, years: Number(years), wage: Number(wage) }),
    });
    toast(res.message, !res.accepted);
    if (res.accepted) renderFinances();
  } catch (e) {
    toast(e.message, true);
  }
}

// ------------------------------------------------------------------ VIEW: PES 2013 BRIDGE & SETTINGS

async function renderBridge() {
  await refreshDashboard();
  const m = state.dashboard.meta;
  const f = state.dashboard.features;
  const ks = m.kitserver_mlplus || {};
  const el = document.getElementById("view-content");

  el.innerHTML = `
    <div class="wizard-grid">
      <div class="panel">
        <div class="panel-head"><h2>Estado del Puente PES 2013</h2></div>
        <div style="display:flex;flex-direction:column;gap:10px;margin-bottom:16px;">
          <div class="form-row">
            <label>Archivo EDIT.bin</label>
            <input id="br-edit-path" type="text" value="${esc(m.edit_path)}" />
          </div>
          <div class="form-row">
            <label>Carpeta de instalación de PES 2013 (de donde se leen escudos y pes2013.exe)</label>
            ${m.game_dirs && m.game_dirs.length ? `
              <select style="margin-bottom:6px;" onchange="document.getElementById('br-game-dir').value=this.value">
                ${m.game_dirs.map(d => `<option value="${esc(d)}" ${d === m.game_dir ? "selected" : ""}>Detectado: ${esc(d)}</option>`).join("")}
              </select>` : ""}
            <input id="br-game-dir" type="text" value="${esc(m.game_dir || "")}" />
          </div>
          <div>
            <button class="btn btn-secondary btn-sm" onclick="saveBridgePaths()">💾 Guardar Rutas y Recargar Escudos</button>
          </div>
          <div><span class="muted">Proceso pes2013.exe:</span> <span class="pill ${m.pes2013_running ? "pill-green" : "pill-muted"}">${m.pes2013_running ? "● En ejecución" : "Cerrado"}</span></div>
          <div><span class="muted">Última sincronización:</span> <strong>${esc(m.last_sync_at || "Nunca")}</strong></div>
          <div><span class="muted">Sesión temporal (EDIT.bin + OPTION.bin):</span> <span class="pill ${m.session_active ? "pill-gold" : "pill-green"}">${m.session_active ? "● Activa (se restaurarán automáticamente al cerrar PES 2013 o Master League+)" : "✓ Originales intactos en disco"}</span></div>
          <div><span class="muted">Respaldo permanente:</span> <span class="pill ${m.backup_exists ? "pill-green" : "pill-gold"}">${m.backup_exists ? "✓ EDIT.bin.pes13manager-original protegido" : "Se creará automáticamente en el primer sync"}</span></div>
        </div>

        <div style="display:flex;flex-wrap:wrap;gap:10px;">
          <button class="btn btn-primary" onclick="syncEditBin(false)">Sincronizar Planteles y Tácticas a EDIT.bin</button>
          <button class="btn btn-secondary" onclick="launchPesOnly()">🚀 Lanzar PES 2013</button>
          <button class="btn btn-danger" onclick="restoreOriginalEditBin()">↩ Restaurar EDIT.bin Original</button>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head"><h2>⚡ Salto Directo al Partido (Opción B + Opción A)</h2></div>
        <div style="display:flex;flex-direction:column;gap:10px;margin-bottom:14px;">
          <div>
            <span class="muted">Estado de Kitserver 13:</span>
            ${ks.has_kitserver
              ? `<span class="pill ${ks.dll_installed && ks.config_enabled && !ks.dll_outdated ? "pill-green" : "pill-cyan"}">${ks.dll_installed && ks.config_enabled ? (ks.dll_outdated ? "↻ mlplus.dll desactualizado (se actualizará automáticamente al lanzar)" : "✓ mlplus.dll v4 instalado y activo (Opción B + XInput)") : "Kitserver detectado (mlplus.dll se instalará al lanzar)"}</span>`
              : `<span class="pill pill-gold">Sin Kitserver — usará Opción A (inyector externo Win32)</span>`}
          </div>
          <div class="form-row">
            <label>Método de preselección / salto directo</label>
            <select id="br-direct-mode">
              <option value="auto" ${m.direct_mode === "auto" ? "selected" : ""}>Automático (Opción B Kitserver si existe; sino Opción A externa)</option>
              <option value="kitserver" ${m.direct_mode === "kitserver" ? "selected" : ""}>Opción B — Módulo nativo Kitserver (mlplus.dll + hook XInput)</option>
              <option value="external" ${m.direct_mode === "external" ? "selected" : ""}>Opción A — Sin Kitserver (OPTION.bin + inyector externo Win32)</option>
              <option value="off" ${m.direct_mode === "off" ? "selected" : ""}>Desactivado (solo sincronizar EDIT.bin)</option>
            </select>
          </div>
          <label class="toggle">
            <input id="br-direct-autonav" type="checkbox" ${m.direct_auto_nav ? "checked" : ""} />
            <span>Saltar menús automáticamente hasta el Pre-Partido (compatible con mando Xbox/XInput vía mlplus.dll y con teclado)</span>
          </label>
          <div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:4px;">
            <button class="btn btn-primary btn-sm" onclick="saveDirectSettings()">Guardar Modo Directo</button>
            ${ks.has_kitserver ? `
              <button class="btn btn-secondary btn-sm" onclick="installKitserverDll()">Instalar / Actualizar mlplus.dll</button>
              ${ks.dll_installed ? `<button class="btn btn-danger btn-sm" onclick="uninstallKitserverDll()">Desinstalar mlplus.dll</button>` : ""}
            ` : ""}
          </div>
          <p class="muted" style="font-size:0.8rem;margin-top:4px;">
            Al lanzar un partido, Master League+ preselecciona tus clubes en <code>OPTION.bin</code> y en RAM, y <code>mlplus.dll</code> navega automáticamente Título → Menú Principal → Exhibición → Selección de bandos (tu mando en Local/Visita) → Selección de equipos hasta dejarte en el <strong>Menú Pre-Partido</strong>. Si abres PES 2013 manualmente fuera de la app, <code>mlplus.dll</code> queda completamente inactivo.
          </p>
        </div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head"><h2>Módulos de la Carrera (Estilo CalcioM)</h2></div>
      <p class="muted" style="margin-bottom:14px;">Puedes activar o desactivar sistemas en cualquier momento:</p>
      <div class="toggles-grid" style="gap:10px;">
        <label class="toggle"><input id="set-finances" type="checkbox" ${f.finances ? "checked" : ""} /> <span>Finanzas, presupuesto y premios económicos</span></label>
        <label class="toggle"><input id="set-transfers" type="checkbox" ${f.transfers ? "checked" : ""} /> <span>Mercado de fichajes, préstamos y contratos</span></label>
        <label class="toggle"><input id="set-fatigue" type="checkbox" ${f.fatigue ? "checked" : ""} /> <span>Fatiga / resistencia entre partidos</span></label>
        <label class="toggle"><input id="set-injuries" type="checkbox" ${f.injuries ? "checked" : ""} /> <span>Lesiones de partido</span></label>
        <label class="toggle"><input id="set-development" type="checkbox" ${f.development ? "checked" : ""} /> <span>Desarrollo y evolución de jugadores (OVR)</span></label>
        <label class="toggle"><input id="set-suspensions" type="checkbox" ${f.suspensions ? "checked" : ""} /> <span>Suspensiones por tarjetas amarillas / rojas</span></label>
      </div>
      <div style="margin-top:16px;">
        <button class="btn btn-primary" onclick="saveFeatureToggles()">Guardar Preferencias</button>
      </div>
    </div>
  `;
}

async function saveDirectSettings() {
  try {
    await api(`/api/careers/${state.careerId}/settings/direct`, {
      method: "POST",
      body: JSON.stringify({
        direct_mode: document.getElementById("br-direct-mode").value,
        direct_auto_nav: document.getElementById("br-direct-autonav").checked,
      }),
    });
    toast("Configuración de Salto Directo guardada.");
    await refreshDashboard();
  } catch (e) {
    toast(e.message, true);
  }
}

async function installKitserverDll() {
  try {
    const res = await api(`/api/careers/${state.careerId}/pes/kitserver_install`, { method: "POST", body: "{}" });
    toast(res.message);
    await refreshDashboard();
    renderBridge();
  } catch (e) {
    toast(e.message, true);
  }
}

async function uninstallKitserverDll() {
  if (!confirm("¿Quitar mlplus.dll de Kitserver? Podrás seguir usando la Opción A (sin Kitserver).")) return;
  try {
    const res = await api(`/api/careers/${state.careerId}/pes/kitserver_uninstall`, { method: "POST", body: "{}" });
    toast(res.message);
    await refreshDashboard();
    renderBridge();
  } catch (e) {
    toast(e.message, true);
  }
}

async function saveBridgePaths() {
  try {
    const res = await api(`/api/careers/${state.careerId}/settings/paths`, {
      method: "POST",
      body: JSON.stringify({
        edit_path: document.getElementById("br-edit-path").value.trim(),
        game_dir: document.getElementById("br-game-dir").value.trim(),
      }),
    });
    state.emblemSig = res.emblem_sig || String(Date.now());
    toast("Rutas actualizadas y escudos recargados desde el juego.");
    await refreshDashboard();
    renderBridge();
  } catch (e) {
    toast(e.message, true);
  }
}

async function saveFeatureToggles() {
  try {
    await api(`/api/careers/${state.careerId}/settings/features`, {
      method: "POST",
      body: JSON.stringify({
        finances: document.getElementById("set-finances").checked,
        transfers: document.getElementById("set-transfers").checked,
        fatigue: document.getElementById("set-fatigue").checked,
        injuries: document.getElementById("set-injuries").checked,
        development: document.getElementById("set-development").checked,
        suspensions: document.getElementById("set-suspensions").checked,
      }),
    });
    toast("Módulos de la carrera actualizados.");
    await refreshDashboard();
  } catch (e) {
    toast(e.message, true);
  }
}

// ------------------------------------------------------------------ MATCH ACTIONS & MODALS

async function syncEditBin(launchGame = false, fixtureId = null) {
  try {
    const res = await api(`/api/careers/${state.careerId}/pes/sync`, {
      method: "POST",
      body: JSON.stringify({ fixture_id: fixtureId, launch_game: launchGame }),
    });
    let msg = `EDIT.bin sincronizado (${res.teams_written} clubes`;
    if (res.players_updated) msg += `, ${res.players_updated} jugadores con progresión`;
    msg += ").";
    if (res.option_patched) msg += " Equipos preseleccionados en OPTION.bin.";
    if (res.direct_used === "kitserver") msg += " Salto Directo: mlplus.dll (Kitserver).";
    else if (res.direct_used === "external") msg += " Salto Directo: inyector externo (sin Kitserver).";
    if (res.launch_message) msg += " " + res.launch_message;
    toast(msg);
    if (res.warnings?.length) {
      toast("Ajuste de XI: " + res.warnings[0]);
    }
    await refreshDashboard();
    if (state.currentView === "bridge") renderBridge();
  } catch (e) {
    toast(e.message, true);
  }
}

function syncAndLaunchMatch(fixtureId) {
  syncEditBin(true, fixtureId);
}

async function launchPesOnly() {
  try {
    const res = await api("/api/system/launch_pes", {
      method: "POST",
      body: JSON.stringify({ game_dir: state.dashboard.meta.game_dir }),
    });
    toast(res.message);
    await refreshDashboard();
    if (state.currentView === "bridge") renderBridge();
  } catch (e) {
    toast(e.message, true);
  }
}

async function restoreOriginalEditBin() {
  if (!confirm("¿Restaurar EDIT.bin a la copia original previa a Master League+?")) return;
  try {
    const res = await api("/api/system/restore_editbin", {
      method: "POST",
      body: JSON.stringify({ edit_path: state.dashboard.meta.edit_path }),
    });
    toast(res.message);
  } catch (e) {
    toast(e.message, true);
  }
}

async function simulateMatchAction(fixtureId) {
  try {
    const res = await api(`/api/careers/${state.careerId}/match/simulate`, {
      method: "POST",
      body: JSON.stringify({ fixture_id: fixtureId, advance_round: true }),
    });
    const f = res.fixture;
    toast(`Resultado simulado: ${f.home_goals} - ${f.away_goals}`);
    await switchView(state.currentView);
  } catch (e) {
    toast(e.message, true);
  }
}

async function advanceRoundAction() {
  try {
    const res = await api(`/api/careers/${state.careerId}/round/advance`, { method: "POST", body: "{}" });
    toast(`Fecha completada (${res.simulated_matches} partidos simulados).`);
    await switchView(state.currentView);
  } catch (e) {
    toast(e.message, true);
  }
}

async function nextSeasonAction() {
  if (!confirm("¿Cerrar la temporada actual (aplicar ascensos/descensos, premios y envejecimiento) e iniciar la siguiente temporada?")) return;
  try {
    const res = await api(`/api/careers/${state.careerId}/season/next`, { method: "POST", body: "{}" });
    toast(`¡Temporada ${res.season_label} iniciada con éxito!`);
    await switchView("dashboard");
  } catch (e) {
    toast(e.message, true);
  }
}

// Record Match Modal
let _recModalData = null;

async function openRecordMatchModal(fixtureId, autoImportPes = false) {
  try {
    const data = await api(`/api/careers/${state.careerId}/fixture/${fixtureId}`);
    _recModalData = data;
    const f = data.fixture;
    const isKnockout = f.comp_type === "cup" || f.comp_type === "playoff";

    openModal(`
      <div class="modal-head">
        <h3>Registrar Resultado · ${esc(f.comp_name)} (${esc(f.round_label)})</h3>
        <div style="display:flex;gap:8px;align-items:center;">
          <button class="btn btn-gold btn-sm" onclick="importLivePesMatch(${f.id})">📡 Leer de PES 2013</button>
          <button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button>
        </div>
      </div>

      <div class="score-inputs">
        <div style="text-align:center;">
          ${crestImg(f.home_team_id, "crest crest-lg")}
          <div style="font-weight:700;margin-top:4px;">${esc(f.home_name)}</div>
        </div>
        <input id="rec-hg" type="number" min="0" max="20" value="0" onchange="onRecScoreChange()" />
        <span style="font-size:1.4rem;font-weight:900;color:var(--muted);">-</span>
        <input id="rec-ag" type="number" min="0" max="20" value="0" onchange="onRecScoreChange()" />
        <div style="text-align:center;">
          ${crestImg(f.away_team_id, "crest crest-lg")}
          <div style="font-weight:700;margin-top:4px;">${esc(f.away_name)}</div>
        </div>
      </div>

      ${isKnockout ? `
        <div id="rec-pen-box" class="card-sub hidden" style="margin-bottom:14px;">
          <div style="display:flex;gap:12px;align-items:center;justify-content:center;">
            <span class="muted">Definición por penales:</span>
            <input id="rec-hpen" type="number" min="0" max="20" placeholder="Local" style="width:80px;" />
            <span>-</span>
            <input id="rec-apen" type="number" min="0" max="20" placeholder="Visita" style="width:80px;" />
          </div>
        </div>` : ""}

      <div class="card-sub" style="margin-bottom:14px;">
        <div class="panel-head" style="margin-bottom:8px;">
          <h3 style="margin:0;">Goles, Tarjetas y Lesiones</h3>
          <div style="display:flex;gap:6px;">
            <button class="btn btn-secondary btn-sm" onclick="addRecEventRow('goal')">+ Gol</button>
            <button class="btn btn-ghost btn-sm" onclick="addRecEventRow('yellow')">+ 🟨 Amarilla</button>
            <button class="btn btn-ghost btn-sm" onclick="addRecEventRow('red')">+ 🟥 Roja</button>
            <button class="btn btn-ghost btn-sm" onclick="addRecEventRow('injury')">+ 🏥 Lesión</button>
          </div>
        </div>
        <div id="rec-events-list"></div>
      </div>

      <div class="form-row-inline" style="margin-bottom:14px;">
        <div><label>Tiros Local</label><input id="rec-hshots" type="number" min="0" placeholder="Opcional" /></div>
        <div><label>Tiros Visita</label><input id="rec-ashots" type="number" min="0" placeholder="Opcional" /></div>
        <div><label>Posesión Local (%)</label><input id="rec-hposs" type="number" min="10" max="90" placeholder="50" /></div>
      </div>

      <label class="toggle" style="margin-bottom:16px;">
        <input id="rec-advance" type="checkbox" checked />
        <span>Simular automáticamente el resto de la fecha y avanzar al guardar</span>
      </label>

      <div style="display:flex;justify-content:flex-end;gap:10px;">
        <button class="btn btn-ghost" onclick="closeModal()">Cancelar</button>
        <button class="btn btn-primary" onclick="submitMatchResult(${f.id})">Guardar Resultado</button>
      </div>
    `);
    onRecScoreChange();
    if (autoImportPes) {
      await importLivePesMatch(f.id);
    }
  } catch (e) {
    toast(e.message, true);
  }
}

async function importLivePesMatch(fixtureId) {
  try {
    const res = await api(`/api/careers/${state.careerId}/pes/live_match`);
    if (!res.available) {
      toast(res.message || "No se detectó un partido activo en PES 2013.", true);
      return;
    }
    const f = _recModalData.fixture;
    const swapped = (res.home_team_id === f.away_team_id && res.away_team_id === f.home_team_id);
    const hg = swapped ? res.away_goals : res.home_goals;
    const ag = swapped ? res.home_goals : res.away_goals;
    const hs = swapped ? res.away_shots : res.home_shots;
    const as_ = swapped ? res.home_shots : res.away_shots;
    const hp = swapped ? (100 - res.home_possession) : res.home_possession;

    document.getElementById("rec-hg").value = hg;
    document.getElementById("rec-ag").value = ag;
    document.getElementById("rec-hshots").value = hs;
    document.getElementById("rec-ashots").value = as_;
    document.getElementById("rec-hposs").value = hp;
    onRecScoreChange();

    const list = document.getElementById("rec-events-list");
    list.innerHTML = "";
    (res.events || []).forEach(ev => {
      addRecEventRow(ev.event_type || "goal");
      const row = list.lastElementChild;
      row.querySelector(".ev-min").value = ev.minute || 45;
      row.querySelector(".ev-team").value = String(ev.team_id);
      populateEventPlayers(row.querySelector(".ev-team"));
      row.querySelector(".ev-player").value = String(ev.player_id);
      if (ev.assist_player_id) row.querySelector(".ev-assist").value = String(ev.assist_player_id);
    });

    const warn = (res.home_team_id !== f.home_team_id && !swapped)
      ? ` (Aviso: en PES 2013 jugaban ${res.home_name} vs ${res.away_name})`
      : "";
    toast(`📡 Leído desde PES 2013: ${hg}-${ag}, tiros ${hs}-${as_}, posesión ${hp}%, ${(res.events || []).length} evento(s)${warn}`);
  } catch (e) {
    toast(e.message, true);
  }
}

function onRecScoreChange() {
  const pb = document.getElementById("rec-pen-box");
  if (!pb) return;
  const hg = Number(document.getElementById("rec-hg").value || 0);
  const ag = Number(document.getElementById("rec-ag").value || 0);
  pb.classList.toggle("hidden", hg !== ag);
}

function addRecEventRow(defaultType = "goal") {
  const f = _recModalData.fixture;
  const list = document.getElementById("rec-events-list");
  const idx = list.children.length;
  const row = document.createElement("div");
  row.className = "event-row";
  row.innerHTML = `
    <input type="number" class="ev-min" min="1" max="120" value="${Math.min(90, 15 + idx * 14)}" title="Minuto" />
    <select class="ev-type">
      <option value="goal" ${defaultType === "goal" ? "selected" : ""}>⚽ Gol</option>
      <option value="penalty_goal">⚽ Penal</option>
      <option value="yellow" ${defaultType === "yellow" ? "selected" : ""}>🟨 Amarilla</option>
      <option value="red" ${defaultType === "red" ? "selected" : ""}>🟥 Roja</option>
      <option value="injury" ${defaultType === "injury" ? "selected" : ""}>🏥 Lesión</option>
    </select>
    <select class="ev-team" onchange="populateEventPlayers(this)">
      <option value="${f.home_team_id}">${esc(f.home_name)}</option>
      <option value="${f.away_team_id}">${esc(f.away_name)}</option>
    </select>
    <div style="display:flex;gap:5px;">
      <select class="ev-player"></select>
      <select class="ev-assist" title="Asistencia (opcional)"></select>
    </div>
    <button class="btn btn-danger btn-sm" onclick="this.parentElement.remove()">✕</button>
  `;
  list.appendChild(row);
  populateEventPlayers(row.querySelector(".ev-team"));
}

function populateEventPlayers(teamSel) {
  const row = teamSel.closest(".event-row");
  const tid = Number(teamSel.value);
  const sq = tid === _recModalData.fixture.home_team_id ? _recModalData.home_squad : _recModalData.away_squad;
  const opts = sq.map(p => `<option value="${p.player_id}">#${p.shirt_number} ${esc(p.name)} (${p.reg_pos})</option>`).join("");
  row.querySelector(".ev-player").innerHTML = opts;
  row.querySelector(".ev-assist").innerHTML = `<option value="0">— Asist.</option>` + opts;
}

async function submitMatchResult(fixtureId) {
  const rows = [...document.querySelectorAll("#rec-events-list .event-row")];
  const events = rows.map(r => ({
    minute: Number(r.querySelector(".ev-min").value || 45),
    event_type: r.querySelector(".ev-type").value,
    team_id: Number(r.querySelector(".ev-team").value),
    player_id: Number(r.querySelector(".ev-player").value),
    assist_player_id: Number(r.querySelector(".ev-assist").value || 0),
    detail: r.querySelector(".ev-type").value === "injury" ? "2" : "",
  }));

  try {
    await api(`/api/careers/${state.careerId}/match/record`, {
      method: "POST",
      body: JSON.stringify({
        fixture_id: fixtureId,
        home_goals: Number(document.getElementById("rec-hg").value || 0),
        away_goals: Number(document.getElementById("rec-ag").value || 0),
        home_pen: document.getElementById("rec-hpen")?.value || null,
        away_pen: document.getElementById("rec-apen")?.value || null,
        home_shots: document.getElementById("rec-hshots").value || null,
        away_shots: document.getElementById("rec-ashots").value || null,
        home_possession: document.getElementById("rec-hposs").value || null,
        events,
        played_in_pes: true,
        advance_round: document.getElementById("rec-advance").checked,
      }),
    });
    toast("¡Resultado guardado correctamente!");
    closeModal();
    await switchView(state.currentView);
  } catch (e) {
    toast(e.message, true);
  }
}

async function openMatchReportModal(fixtureId) {
  try {
    const data = await api(`/api/careers/${state.careerId}/fixture/${fixtureId}`);
    const f = data.fixture;
    const evIcon = t => ({ goal: "⚽", penalty_goal: "⚽ (P)", yellow: "🟨", red: "🟥", injury: "🏥" }[t] || "•");
    openModal(`
      <div class="modal-head">
        <h3>${esc(f.comp_name)} · ${esc(f.round_label)}</h3>
        <button class="btn btn-ghost btn-sm" onclick="closeModal()">✕</button>
      </div>
      <div class="match-versus" style="margin-bottom:16px;">
        <div class="match-side">${crestImg(f.home_team_id, "crest crest-lg")}<strong>${esc(f.home_name)}</strong></div>
        <div class="vs-chip" style="font-size:1.6rem;color:#fff;">${f.home_goals} - ${f.away_goals}</div>
        <div class="match-side">${crestImg(f.away_team_id, "crest crest-lg")}<strong>${esc(f.away_name)}</strong></div>
      </div>
      ${f.home_possession != null ? `
        <div class="stat-cards">
          <div class="stat-card"><div class="lbl">Posesión</div><div class="val">${f.home_possession}% — ${100 - f.home_possession}%</div></div>
          <div class="stat-card"><div class="lbl">Tiros</div><div class="val">${f.home_shots ?? "-"} — ${f.away_shots ?? "-"}</div></div>
          <div class="stat-card"><div class="lbl">Origen</div><div class="val">${f.played_in_pes ? "🎮 PES 2013" : "⚡ Simulado"}</div></div>
        </div>` : ""}
      <h4 style="margin-bottom:8px;color:#93c5fd;">Eventos del Partido</h4>
      ${data.events.length ? data.events.map(e => `
        <div style="display:flex;justify-content:space-between;padding:6px 0;border-bottom:1px solid rgba(38,54,84,0.45);font-size:0.88rem;">
          <span><strong>${e.minute}'</strong> ${evIcon(e.event_type)} ${esc(e.player_name || "Jugador")} ${e.assist_name ? `<span class="muted">(asist. ${esc(e.assist_name)})</span>` : ""}</span>
          <span class="muted">${e.team_id === f.home_team_id ? esc(f.home_abbr) : esc(f.away_abbr)}</span>
        </div>`).join("") : '<div class="muted">Sin eventos registrados.</div>'}
    `);
  } catch (e) {
    toast(e.message, true);
  }
}

// ------------------------------------------------------------------ Boot
loadLauncher();
