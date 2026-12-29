/* NineToFive Fantasy Golf Hub — UI for Pick'em Slip Builder (Props), DFS Leverage & Weather-Wave
 * Stacks (DFS) and Creator Export (Best Bets, Props, Slip, Upcoming Event Preview).
 * Loaded lazily together with assets/hub-extras-core.js. */
(function () {
  "use strict";
  if (window.__hubExtrasLoaded) return;
  window.__hubExtrasLoaded = true;
  const C = window.HubExtrasCore;
  if (!C) return;

  const BRAND = "NineToFive Fantasy Golf Hub";
  const LOGO = "assets/ninetofive-logo.png";
  const COLORS = { ivory: "#F6F4EE", ivory2: "#FDFBF7", brass: "#C5A059", brassLt: "#D9BD7A", teal: "#237374", deep: "#174D4D", ink: "#1f2a2a" };
  const LS_SLIP = "ntf_props_slip_v1";

  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const pct = (p, d) => (p == null || !Number.isFinite(p) ? "—" : (p * 100).toFixed(d == null ? 1 : d) + "%");
  const pp = (v, d) => (v == null || !Number.isFinite(v) ? "—" : (v > 0 ? "+" : "") + v.toFixed(d == null ? 1 : d));
  const money = (v) => (v == null ? "—" : "$" + Math.round(v).toLocaleString());
  const lineFmt = (v) => (v == null ? "—" : Number(v).toFixed(Math.abs(Number(v) % 1) > 0.001 ? 1 : 0));

  // ───────────────────────────── Data loading (lazy, cached) ─────────────────────────────
  const cache = {};
  function dataUrls(file) {
    const urls = ["data/" + file];
    try { if (typeof DATA_BASE !== "undefined" && DATA_BASE) urls.push(DATA_BASE + "/" + file); } catch (e) {}
    urls.push("https://raw.githubusercontent.com/925Sports/pga-tour-data/main/data/" + file);
    return urls;
  }
  async function fetchText(file) {
    if (cache[file]) return cache[file];
    cache[file] = (async () => {
      for (const u of dataUrls(file)) {
        try {
          const ctl = typeof AbortController !== "undefined" ? new AbortController() : null;
          const timer = ctl ? setTimeout(() => ctl.abort(), 12000) : null;
          let r;
          try { r = await fetch(u + (u.includes("?") ? "&" : "?") + "v=" + Date.now().toString().slice(0, -5), { cache: "no-cache", signal: ctl ? ctl.signal : undefined }); }
          finally { if (timer) clearTimeout(timer); }
          if (r.ok) return await r.text();
        } catch (e) {}
      }
      return "";
    })();
    return cache[file];
  }
  function parseCsv(text) {
    if (!text) return [];
    if (window.Papa) return window.Papa.parse(text.trim(), { header: true, skipEmptyLines: true }).data;
    return [];
  }
  async function loadCsv(file) { return parseCsv(await fetchText(file)); }

  // ───────────────────────────── Styles ─────────────────────────────
  function injectStyles() {
    if (document.getElementById("hx-styles")) return;
    const st = document.createElement("style");
    st.id = "hx-styles";
    st.textContent = [
      ".hx-panel{background:" + COLORS.ivory2 + ";border:1px solid rgba(197,160,89,.45);border-radius:18px;margin:14px 0;box-shadow:0 6px 18px rgba(23,77,77,.06);overflow:hidden;font-family:Inter,system-ui,sans-serif;color:" + COLORS.ink + "}",
      ".hx-head{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px;padding:14px 18px;background:linear-gradient(135deg,#123f3f 0%," + COLORS.deep + " 55%,#1f5f5a 100%);color:#f8f5ec}",
      ".hx-kicker{font-size:10px;letter-spacing:.14em;text-transform:uppercase;color:" + COLORS.brassLt + ";font-weight:700}",
      ".hx-title{font-family:Fraunces,Georgia,serif;font-size:20px;font-weight:600;line-height:1.2}",
      ".hx-sub{font-size:12px;color:#d6e2df;margin-top:2px}",
      ".hx-body{padding:14px 18px}",
      ".hx-btn{display:inline-flex;align-items:center;gap:6px;border-radius:10px;padding:7px 12px;font-size:12px;font-weight:600;border:1px solid rgba(197,160,89,.7);background:" + COLORS.brass + ";color:#1d2b2b;cursor:pointer;line-height:1.2}",
      ".hx-btn:hover{filter:brightness(1.05)}",
      ".hx-btn.ghost{background:#fff;color:" + COLORS.deep + ";border-color:rgba(35,115,116,.35)}",
      ".hx-btn.light{background:rgba(255,255,255,.1);color:#f8f5ec;border-color:rgba(217,189,122,.55)}",
      ".hx-btn.small{padding:4px 8px;font-size:11px;border-radius:8px}",
      ".hx-btn[disabled]{opacity:.5;cursor:not-allowed}",
      ".hx-seg{display:inline-flex;border:1px solid rgba(35,115,116,.3);border-radius:10px;overflow:hidden;background:#fff}",
      ".hx-seg button{padding:6px 10px;font-size:12px;font-weight:600;color:" + COLORS.deep + ";background:#fff;border:0;cursor:pointer}",
      ".hx-seg button.on{background:" + COLORS.teal + ";color:#fff}",
      ".hx-grid{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(0,1fr);gap:14px}",
      ".hx-card{background:#fff;border:1px solid #e7e1d3;border-radius:14px;padding:12px}",
      ".hx-card h4{font-family:Fraunces,Georgia,serif;font-size:15px;margin:0 0 8px;color:" + COLORS.deep + "}",
      ".hx-legs{display:flex;flex-direction:column;gap:6px}",
      ".hx-leg{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:8px 10px;border:1px solid #ece6d8;border-radius:10px;background:" + COLORS.ivory + "}",
      ".hx-leg .nm{font-weight:600;font-size:13px}",
      ".hx-leg .mt{font-size:11px;color:#5f6b6b}",
      ".hx-metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;margin-top:10px}",
      ".hx-metric{background:" + COLORS.ivory + ";border:1px solid #ece6d8;border-radius:10px;padding:8px;text-align:center}",
      ".hx-metric .l{font-size:10px;text-transform:uppercase;letter-spacing:.06em;color:#6b7676;font-weight:700}",
      ".hx-metric .v{font-family:Fraunces,Georgia,serif;font-size:19px;font-weight:600;color:" + COLORS.deep + ";margin-top:2px}",
      ".hx-pos{color:#157a4b!important}.hx-neg{color:#b3392f!important}",
      ".hx-flag{font-size:11.5px;padding:6px 9px;border-radius:8px;background:#fbf3df;border:1px solid #ecd9a8;color:#6b4e12;margin-top:6px}",
      ".hx-ok{font-size:11.5px;padding:6px 9px;border-radius:8px;background:#e8f4ee;border:1px solid #bfe0cf;color:#1d5e40;margin-top:6px}",
      ".hx-muted{font-size:11px;color:#6b7676}",
      ".hx-table{width:100%;border-collapse:collapse;font-size:12px}",
      ".hx-table th{font-size:10px;text-transform:uppercase;letter-spacing:.05em;color:#6b7676;text-align:right;padding:6px;border-bottom:1px solid #e7e1d3;white-space:nowrap}",
      ".hx-table td{padding:6px;border-bottom:1px solid #f0ebdf;text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}",
      ".hx-table th.l,.hx-table td.l{text-align:left}",
      ".hx-scroll{overflow:auto;max-height:520px}",
      ".hx-sugg{border:1px solid #ece6d8;border-radius:12px;padding:10px;background:#fff;margin-bottom:8px}",
      ".hx-sugg .top{display:flex;justify-content:space-between;gap:8px;align-items:center;flex-wrap:wrap}",
      ".hx-pill{display:inline-block;font-size:10px;font-weight:700;padding:2px 7px;border-radius:999px;background:#e6f1f1;color:" + COLORS.deep + "}",
      ".hx-pill.brass{background:#f6ecd6;color:#6b4e12}",
      ".hx-pill.red{background:#fbe6e3;color:#9a2f26}",
      ".hx-pill.green{background:#e1f3e9;color:#17663f}",
      ".hx-add{margin-left:6px}",
      ".hx-add.on{background:" + COLORS.teal + ";border-color:" + COLORS.teal + ";color:#fff}",
      ".hx-three{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}",
      ".hx-toolbar{display:flex;flex-wrap:wrap;gap:8px;align-items:center}",
      ".hx-modal{position:fixed;inset:0;background:rgba(10,25,25,.62);z-index:99990;display:flex;align-items:center;justify-content:center;padding:16px}",
      ".hx-dialog{background:" + COLORS.ivory + ";border-radius:18px;max-width:1100px;width:100%;max-height:94vh;overflow:auto;border:1px solid " + COLORS.brass + ";box-shadow:0 20px 60px rgba(0,0,0,.35)}",
      ".hx-dialog .bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;justify-content:space-between;padding:12px 16px;border-bottom:1px solid #e7e1d3}",
      ".hx-preview{padding:14px;display:flex;justify-content:center}",
      ".hx-preview img{max-width:100%;height:auto;border-radius:8px;box-shadow:0 6px 20px rgba(0,0,0,.18)}",
      ".hx-toast{position:fixed;bottom:22px;left:50%;transform:translateX(-50%);background:" + COLORS.deep + ";color:#f8f5ec;padding:9px 14px;border-radius:10px;font-size:12px;z-index:99999;border:1px solid " + COLORS.brass + "}",
      ".hx-export-btn{margin-left:4px}",
      "@media (max-width:640px){.hx-avail .hx-proj{display:none}.hx-avail table{min-width:0!important;width:100%}.hx-avail td.l{white-space:normal}.hx-avail .hx-scroll{overflow-x:hidden}.hx-leg .hx-pill{white-space:nowrap}.hx-table td,.hx-table th{padding:6px 4px}}",
      "@media (max-width:900px){.hx-grid,.hx-three{grid-template-columns:minmax(0,1fr)}.hx-metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.hx-body{padding:12px}.hx-head{padding:12px}.hx-title{font-size:18px}}",
    ].join("\n");
    document.head.appendChild(st);
  }

  function toast(msg) {
    const t = document.createElement("div");
    t.className = "hx-toast";
    t.textContent = msg;
    document.body.appendChild(t);
    setTimeout(() => t.remove(), 2400);
  }

  // ═════════════════════════════ PROPS: leg candidates ═════════════════════════════
  let waveIndex = null; // nameKey -> {wave, teeMin, tee}
  async function loadWaves() {
    if (waveIndex) return waveIndex;
    waveIndex = {};
    const put = (name, wave, tee) => {
      const k = C.nameKey(name);
      if (!k || waveIndex[k]) return;
      let w = String(wave || "").toLowerCase();
      const mins = tee ? C.parseHour(String(tee).replace(/^\d{4}-\d{2}-\d{2}\s+/, "")) : null;
      if (w === "early") w = "AM"; else if (w === "late") w = "PM"; else w = w.toUpperCase();
      if (w !== "AM" && w !== "PM" && mins != null) w = mins < 12 * 60 ? "AM" : "PM";
      if (w !== "AM" && w !== "PM") return;
      waveIndex[k] = { wave: w, teeMin: mins, tee: tee || "" };
    };
    try {
      const dfs = await loadCsv("dg_dfs_projections.csv");
      dfs.forEach((r) => put(r.player_name, r.early_late_wave === "1" ? "early" : r.early_late_wave === "0" ? "late" : "", r.r1_teetime));
    } catch (e) {}
    try {
      const up = await loadCsv("upcoming_field.csv");
      up.forEach((r) => put(r.player_name, r.r1_wave, r.r1_teetime));
    } catch (e) {}
    try {
      const f = await loadCsv("dg_field.csv");
      f.forEach((r) => {
        try {
          const t = JSON.parse(r.teetimes || "[]");
          const r1 = t.find((x) => Number(x.round_num) === 1) || t[0];
          if (r1) put(r.player_name, r1.wave, r1.teetime);
        } catch (e) {}
      });
    } catch (e) {}
    try {
      const spec = (window.propsSpecialistBoard || []);
      spec.forEach((r) => { if (r.tee_wave) put(r.player_name, r.tee_wave, r.tee_time); });
    } catch (e) {}
    return waveIndex;
  }

  function propsRows() {
    try { if (typeof propsCombined !== "undefined" && propsCombined && propsCombined.length) return propsCombined; } catch (e) {}
    if (window.propsBoard && window.propsBoard.length) return window.propsBoard;
    return [];
  }

  function americanImplied(p) {
    const x = C.num(p);
    if (x == null || x === 0) return null;
    return x > 0 ? 100 / (x + 100) : -x / (-x + 100);
  }

  /** Build candidate legs (best side per player/stat/platform) with 925 hit probability. */
  function buildLegCandidates() {
    const rows = propsRows();
    const out = [];
    rows.forEach((r) => {
      const player = r.player_name || r["Player Name"] || "";
      const stat = r.stat_type || r["Stat Type"] || "";
      if (!player || !stat) return;
      if (/matchup/i.test(stat)) return;
      const ppL = C.num(r.prizepicks_line ?? r["PrizePicks Line"]);
      const udL = C.num(r.underdog_line ?? r["Underdog Line"]);
      const hi = americanImplied(r.higher_price_ud), lo = americanImplied(r.lower_price_ud);
      let nvOver = null;
      if (hi != null && lo != null && hi + lo > 0) nvOver = hi / (hi + lo);
      const boardProj = C.num(r.proj);
      const platforms = [];
      if (ppL != null) platforms.push(["PrizePicks", ppL]);
      if (udL != null) platforms.push(["Underdog", udL]);
      platforms.forEach(([platform, line]) => {
        const marketLine = udL != null ? udL : ppL;
        let projVal = null, hitOver = null, push = 0, wave = "", source = "";
        if (typeof propProjectLine === "function") {
          try {
            const marketP = platform === "Underdog" && nvOver != null ? nvOver : 0.5;
            const pr = propProjectLine(player, stat, line, "higher", { bookLine: marketLine, bookProb: marketP });
            if (pr) {
              projVal = pr.expected;
              hitOver = pr.modelProb;
              push = pr.pushProb || 0;
              wave = pr.teeWave || "";
              source = "props";
            }
          } catch (e) {}
        }
        if (hitOver == null) {
          projVal = boardProj;
          const op = C.overProb(boardProj, line, stat);
          if (op) { hitOver = op.over / (1 - (op.push || 0) || 1); push = op.push; source = "board"; }
        }
        if (hitOver == null || !Number.isFinite(hitOver)) return;
        const hitUnder = Math.max(0.01, Math.min(0.99, 1 - hitOver - (push || 0)));
        const side = hitOver >= hitUnder ? "OVER" : "UNDER";
        const hit = side === "OVER" ? hitOver : hitUnder;
        const wk = waveIndex ? waveIndex[C.nameKey(player)] : null;
        const leg = {
          player, stat, platform, line, side, hit, proj: projVal, push,
          wave: (wave && /^(AM|PM)$/i.test(wave) ? wave.toUpperCase() : (wk ? wk.wave : "")),
          teeMin: wk ? wk.teeMin : null, tee: wk ? wk.tee : "",
          source,
        };
        leg.id = C.legId(leg);
        out.push(leg);
      });
    });
    return out;
  }

  // ═════════════════════════════ PROPS: slip builder ═════════════════════════════
  const slip = { legs: [], platform: "PrizePicks", mode: "power" };
  let candidates = [];
  let suggestions = null;

  function saveSlip() {
    try { localStorage.setItem(LS_SLIP, JSON.stringify(slip)); } catch (e) {}
  }
  function loadSlip() {
    try {
      const s = JSON.parse(localStorage.getItem(LS_SLIP) || "null");
      if (s && Array.isArray(s.legs)) {
        slip.legs = s.legs.slice(0, 6);
        slip.platform = s.platform === "Underdog" ? "Underdog" : "PrizePicks";
        slip.mode = s.mode === "flex" ? "flex" : "power";
      }
    } catch (e) {}
  }

  function slipPlatforms() {
    return [...new Set(slip.legs.map((l) => l.platform))];
  }

  function addLeg(leg) {
    if (slip.legs.some((l) => l.id === leg.id)) { removeLeg(leg.id); return; }
    // replace same player+stat+platform opposite side
    slip.legs = slip.legs.filter((l) => !(C.nameKey(l.player) === C.nameKey(leg.player) && l.stat === leg.stat && l.platform === leg.platform));
    if (slip.legs.length >= 6) { toast("A slip holds up to 6 legs."); return; }
    if (!slip.legs.length) slip.platform = leg.platform;
    slip.legs.push(leg);
    if (slip.legs.length < 3 && slip.mode === "flex" && slip.platform === "Underdog") slip.mode = "power";
    saveSlip();
    renderSlip();
    decoratePropsRows();
  }
  function removeLeg(id) {
    slip.legs = slip.legs.filter((l) => l.id !== id);
    saveSlip();
    renderSlip();
    decoratePropsRows();
  }

  function ensureSlipPanel() {
    const sec = document.getElementById("betting-sub-0");
    if (!sec || document.getElementById("hx-slip-panel")) return;
    injectStyles();
    const panel = document.createElement("div");
    panel.id = "hx-slip-panel";
    panel.className = "hx-panel";
    panel.innerHTML =
      '<div class="hx-head"><div><div class="hx-kicker">Props · Pick\'em</div><div class="hx-title">Slip Builder</div>' +
      '<div class="hx-sub">Add 2–6 PrizePicks / Underdog legs. 925 hit % comes from the specialist + weather-adjusted props projections.</div></div>' +
      '<div class="hx-toolbar">' +
      '<button type="button" class="hx-btn" id="hx-auto-build">Auto-build best slips</button>' +
      '<button type="button" class="hx-btn light hx-export-btn" data-hx-export="slip">Export</button>' +
      "</div></div>" +
      '<div class="hx-body"><div class="hx-grid">' +
      '<div class="hx-card" id="hx-slip-card"></div>' +
      '<div class="hx-card" id="hx-slip-legs"><h4>Available legs</h4><div class="hx-muted">Loading props…</div></div>' +
      '</div><div id="hx-slip-suggest"></div>' +
      '<details class="hx-muted" style="margin-top:10px"><summary style="cursor:pointer;font-weight:600;color:#174D4D">Payout tables used</summary><div id="hx-payout-doc" style="margin-top:6px"></div></details>' +
      "</div>";
    const table = sec.querySelector("#props-table");
    const scroller = table ? table.closest(".overflow-auto") : null;
    const card = sec.firstElementChild;
    if (scroller && scroller.parentNode) scroller.parentNode.insertBefore(panel, scroller);
    else if (card && card.parentNode === sec) card.insertAdjacentElement("afterend", panel);
    else sec.appendChild(panel);
    panel.querySelector("#hx-auto-build").addEventListener("click", () => runAutoBuild());
    renderPayoutDoc();
  }

  function renderPayoutDoc() {
    const el = document.getElementById("hx-payout-doc");
    if (!el) return;
    const P = C.PAYOUTS;
    const flexStr = (t) => Object.keys(t).sort((a, b) => b - a).map((n) => n + "-pick: " + Object.keys(t[n]).sort().map((m) => (n - m) + "/" + n + " = " + t[n][m] + "x").join(", ")).join(" · ");
    const powStr = (t) => Object.keys(t).map((n) => n + "-pick " + t[n] + "x").join(" · ");
    el.innerHTML =
      "<p><b>PrizePicks Power Play</b> (all must hit): " + powStr(P.PrizePicks.power) + "</p>" +
      "<p><b>PrizePicks Flex Play</b>: " + flexStr(P.PrizePicks.flex) + "</p>" +
      "<p><b>Underdog Standard</b> (all must hit): " + powStr(P.Underdog.power) + "</p>" +
      "<p><b>Underdog Flex</b>: " + flexStr(P.Underdog.flex) + "</p>" +
      "<p>Standard multipliers without boosts, discounts or promos. EV % = expected payout multiple − 1, assuming legs hit independently; correlated legs are flagged. Combined hit % = chance every leg hits.</p>";
  }

  function slipEval() {
    const plats = slipPlatforms();
    const platform = plats.length === 1 ? plats[0] : slip.platform;
    return { platform, mixed: plats.length > 1, ev: C.evaluateSlip(slip.legs, platform, slip.mode) };
  }

  function renderSlip() {
    const card = document.getElementById("hx-slip-card");
    if (!card) return;
    // refresh hit probabilities from latest candidates when available
    if (candidates.length) {
      slip.legs = slip.legs.map((l) => candidates.find((c) => c.id === l.id) || l);
    }
    const plats = slipPlatforms();
    if (plats.length === 1) slip.platform = plats[0];
    const platform = slip.platform;
    const labels = C.PAYOUTS[platform];
    const n = slip.legs.length;
    const flexAllowed = !(platform === "Underdog" && n < 3) && !(n < 2);
    const { ev, mixed } = slipEval();
    const flags = C.correlationFlags(slip.legs);
    let html = '<div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;align-items:center"><h4 style="margin:0">Your slip <span class="hx-muted">(' + n + "/6 legs)</span></h4>" +
      '<div class="hx-toolbar">' +
      '<div class="hx-seg" role="group" aria-label="Platform">' +
      ["PrizePicks", "Underdog"].map((p) => '<button type="button" data-hx-plat="' + p + '" class="' + (platform === p ? "on" : "") + '"' + (plats.length === 1 && plats[0] !== p ? " disabled" : "") + ">" + p + "</button>").join("") +
      "</div>" +
      '<div class="hx-seg" role="group" aria-label="Entry type">' +
      '<button type="button" data-hx-mode="power" class="' + (slip.mode === "power" ? "on" : "") + '">' + esc(labels.powerLabel) + "</button>" +
      '<button type="button" data-hx-mode="flex" class="' + (slip.mode === "flex" ? "on" : "") + '"' + (!flexAllowed && slip.mode !== "flex" ? " disabled" : "") + ">" + esc(labels.flexLabel) + "</button>" +
      "</div>" +
      (n ? '<button type="button" class="hx-btn ghost small" id="hx-slip-clear">Clear</button>' : "") +
      "</div></div>";
    html += '<div class="hx-legs" style="margin-top:10px">';
    if (!n) html += '<div class="hx-muted" style="padding:14px;text-align:center;border:1px dashed #d9d1bf;border-radius:10px">No legs yet. Tap <b>+ Slip</b> on any Props row, pick from Available legs, or use <b>Auto-build best slips</b>.</div>';
    slip.legs.forEach((l) => {
      html += '<div class="hx-leg"><div style="min-width:0"><div class="nm">' + esc(C.displayName(l.player)) + "</div>" +
        '<div class="mt"><b>' + esc(l.side) + " " + lineFmt(l.line) + "</b> " + esc(l.stat) + " · " + esc(l.platform) + (l.wave ? " · " + esc(l.wave) + " wave" : "") + (l.proj != null ? " · Proj " + Number(l.proj).toFixed(2) : "") + "</div></div>" +
        '<div style="display:flex;align-items:center;gap:8px"><span class="hx-pill">' + pct(l.hit) + " hit</span>" +
        '<button type="button" class="hx-btn ghost small" data-hx-remove="' + esc(l.id) + '" aria-label="Remove leg">&times;</button></div></div>';
    });
    html += "</div>";
    if (n >= 2) {
      const table = ev.table;
      const ladder = table ? Object.keys(table).sort().map((m) => (n - m) + "/" + n + " → " + table[m] + "x").join(" · ") : "—";
      html += '<div class="hx-metrics">' +
        '<div class="hx-metric"><div class="l">Combined hit</div><div class="v">' + pct(ev.combined) + "</div></div>" +
        '<div class="hx-metric"><div class="l">' + (slip.mode === "flex" ? "Top payout" : "Payout") + '</div><div class="v">' + (table ? table[0] + "x" : "—") + "</div></div>" +
        '<div class="hx-metric"><div class="l">Slip EV</div><div class="v ' + (ev.ev > 0 ? "hx-pos" : "hx-neg") + '">' + (ev.ev == null ? "—" : pp(ev.ev) + "%") + "</div></div>" +
        '<div class="hx-metric"><div class="l">Cashes</div><div class="v">' + pct(ev.cashProb) + "</div></div>" +
        "</div>";
      html += '<div class="hx-muted" style="margin-top:6px">' + esc(platform) + " " + esc(slip.mode === "flex" ? labels.flexLabel : labels.powerLabel) + " payouts: " + esc(ladder) + "</div>";
      if (ev.table == null) html += '<div class="hx-flag">This entry type is not offered for ' + n + " legs on " + esc(platform) + ".</div>";
      if (mixed) html += '<div class="hx-flag">Mixed platforms: PrizePicks and Underdog legs can\'t share one entry. Payouts shown use ' + esc(platform) + ".</div>";
    } else if (n === 1) {
      html += '<div class="hx-muted" style="margin-top:8px">Add at least one more leg to price the slip.</div>';
    }
    if (n >= 2) {
      if (flags.length) html += flags.map((f) => '<div class="hx-flag">⚠ ' + esc(f.text) + "</div>").join("");
      else html += '<div class="hx-ok">No correlated legs detected: all legs are different players' + (slip.legs.filter((l) => l.wave).length >= 2 ? ", and no two share a tee-time wave" : "") + ".</div>";
      if (!slip.legs.some((l) => l.wave)) html += '<div class="hx-muted" style="margin-top:4px">Tee-time waves are not posted for this slate yet, so wave correlation checks turn on once tee times publish.</div>';
    }
    card.innerHTML = html;
    card.querySelectorAll("[data-hx-remove]").forEach((b) => b.addEventListener("click", () => removeLeg(b.getAttribute("data-hx-remove"))));
    card.querySelectorAll("[data-hx-plat]").forEach((b) => b.addEventListener("click", () => { slip.platform = b.getAttribute("data-hx-plat"); saveSlip(); renderSlip(); }));
    card.querySelectorAll("[data-hx-mode]").forEach((b) => b.addEventListener("click", () => { slip.mode = b.getAttribute("data-hx-mode"); saveSlip(); renderSlip(); }));
    const clr = card.querySelector("#hx-slip-clear");
    if (clr) clr.addEventListener("click", () => { slip.legs = []; saveSlip(); renderSlip(); decoratePropsRows(); });
    renderAvailableLegs();
  }

  function renderAvailableLegs() {
    const el = document.getElementById("hx-slip-legs");
    if (!el) return;
    if (!candidates.length) {
      el.innerHTML = "<h4>Available legs</h4><div class=\"hx-muted\">Props are still loading or no PrizePicks / Underdog lines are posted for this slate.</div>";
      return;
    }
    const sorted = candidates.slice().sort((a, b) => b.hit - a.hit).slice(0, 14);
    let html = '<h4>Available legs <span class="hx-muted">top by 925 hit %</span></h4><div class="hx-scroll" style="max-height:330px"><table class="hx-table"><thead><tr><th class="l">Leg</th><th class="hx-proj">Proj</th><th>Hit %</th><th></th></tr></thead><tbody>';
    sorted.forEach((l) => {
      const on = slip.legs.some((x) => x.id === l.id);
      html += '<tr><td class="l"><b>' + esc(C.displayName(l.player)) + "</b><div class=\"hx-muted\">" + esc(l.side) + " " + lineFmt(l.line) + " " + esc(l.stat) + " · " + (l.platform === "PrizePicks" ? "PP" : "UD") + (l.wave ? " · " + l.wave : "") + "</div></td>" +
        "<td class=\"hx-proj\">" + (l.proj != null ? Number(l.proj).toFixed(2) : "—") + "</td><td>" + pct(l.hit, 0) + "</td>" +
        '<td><button type="button" class="hx-btn small ' + (on ? "" : "ghost") + '" data-hx-add="' + esc(l.id) + '">' + (on ? "Added" : "+ Slip") + "</button></td></tr>";
    });
    html += "</tbody></table></div>";
    el.innerHTML = html;
    el.classList.add("hx-avail");
    el.querySelectorAll("[data-hx-add]").forEach((b) => b.addEventListener("click", () => {
      const leg = candidates.find((c) => c.id === b.getAttribute("data-hx-add"));
      if (leg) addLeg(leg);
    }));
  }

  function runAutoBuild() {
    const box = document.getElementById("hx-slip-suggest");
    if (!box) return;
    if (!candidates.length) candidates = buildLegCandidates();
    const res = [];
    ["PrizePicks", "Underdog"].forEach((p) => {
      ["power", "flex"].forEach((m) => {
        C.autoBuildSlips(candidates, p, m, { topN: 3, poolSize: 16 }).forEach((s) => res.push(s));
      });
    });
    res.sort((a, b) => b.eval.ev - a.eval.ev);
    suggestions = res.slice(0, 6);
    if (!suggestions.length) {
      box.innerHTML = '<div class="hx-muted" style="margin-top:10px">Not enough priced legs to build slips yet.</div>';
      return;
    }
    let html = '<div style="margin-top:12px"><h4 style="font-family:Fraunces,Georgia,serif;color:#174D4D;margin:0 0 8px">Top suggested slips by EV</h4>';
    suggestions.forEach((s, i) => {
      const lab = C.PAYOUTS[s.platform];
      const flags = C.correlationFlags(s.legs);
      html += '<div class="hx-sugg"><div class="top"><div><span class="hx-pill brass">#' + (i + 1) + "</span> <b>" + esc(s.platform) + " " + esc(s.mode === "flex" ? lab.flexLabel : lab.powerLabel) + "</b> · " + s.legs.length + " legs</div>" +
        '<div style="display:flex;gap:8px;align-items:center"><span class="hx-pill ' + (s.eval.ev > 0 ? "green" : "red") + '">EV ' + pp(s.eval.ev) + '%</span><span class="hx-pill">All hit ' + pct(s.eval.combined) + "</span>" +
        '<button type="button" class="hx-btn small" data-hx-use="' + i + '">Use slip</button></div></div>' +
        '<div class="hx-muted" style="margin-top:6px">' + s.legs.map((l) => esc(C.displayName(l.player)) + " " + esc(l.side) + " " + lineFmt(l.line) + " " + esc(l.stat) + " (" + pct(l.hit, 0) + ")").join(" · ") + "</div>" +
        (flags.length ? '<div class="hx-flag">⚠ ' + esc(flags[0].text) + (flags.length > 1 ? " (+" + (flags.length - 1) + " more)" : "") + "</div>" : "") +
        "</div>";
    });
    html += "</div>";
    box.innerHTML = html;
    box.querySelectorAll("[data-hx-use]").forEach((b) => b.addEventListener("click", () => {
      const s = suggestions[Number(b.getAttribute("data-hx-use"))];
      slip.legs = s.legs.slice(0, 6);
      slip.platform = s.platform;
      slip.mode = s.mode;
      saveSlip();
      renderSlip();
      decoratePropsRows();
      document.getElementById("hx-slip-panel").scrollIntoView({ behavior: "smooth", block: "start" });
    }));
  }

  // Add "+ Slip" buttons to the Props board rows without changing how the board renders.
  function decoratePropsRows() {
    const tb = document.getElementById("props-table");
    if (!tb) return;
    if (!candidates.length) candidates = buildLegCandidates();
    if (!candidates.length) return;
    tb.querySelectorAll("tr").forEach((tr) => {
      const cell = tr.querySelector("td");
      if (!cell || cell.querySelector(".hx-add")) return;
      const txt = (cell.textContent || "").replace(/\s+/g, " ").trim().toLowerCase();
      if (!txt) return;
      const matches = candidates.filter((c) => {
        const nm = C.displayName(c.player).toLowerCase();
        return txt.includes(nm) && txt.includes(String(c.stat).toLowerCase());
      });
      if (!matches.length) return;
      // choose the side shown in the row if visible
      let pick = matches.find((c) => txt.includes(c.side.toLowerCase() + " " + lineFmt(c.line))) || matches[0];
      const shownSide = /\bover\b/.test(txt) ? "OVER" : /\bunder\b/.test(txt) ? "UNDER" : null;
      if (shownSide) {
        const same = matches.filter((c) => c.side === shownSide);
        if (same.length) pick = same.find((c) => txt.includes(lineFmt(c.line))) || same[0];
      }
      const wrap = document.createElement("span");
      wrap.className = "hx-add-wrap";
      matches.filter((c, i, arr) => arr.findIndex((x) => x.platform === c.platform) === i).forEach((c0) => {
        const c = (shownSide && c0.side !== shownSide) ? (matches.find((x) => x.platform === c0.platform && x.side === shownSide) || c0) : c0;
        const on = slip.legs.some((l) => l.id === c.id);
        const b = document.createElement("button");
        b.type = "button";
        b.className = "hx-btn small hx-add" + (on ? " on" : " ghost");
        b.textContent = (on ? "✓ " : "+ ") + (c.platform === "PrizePicks" ? "PP" : "UD") + " slip";
        b.title = "Add " + C.displayName(c.player) + " " + c.side + " " + lineFmt(c.line) + " " + c.stat + " (" + c.platform + ") to your slip";
        b.addEventListener("click", (e) => { e.stopPropagation(); addLeg(c); });
        wrap.appendChild(b);
      });
      void pick;
      cell.appendChild(wrap);
    });
  }

  let propsTimer = null;
  async function refreshProps() {
    ensureSlipPanel();
    ensurePropsExportButtons();
    await loadWaves();
    candidates = buildLegCandidates();
    renderSlip();
    decoratePropsRows();
  }
  function scheduleProps() {
    clearTimeout(propsTimer);
    propsTimer = setTimeout(() => { refreshProps().catch((e) => console.warn("slip builder", e)); }, 250);
  }

  // ═════════════════════════════ DFS leverage & waves ═════════════════════════════
  let levData = null;

  function ensureDfsTab() {
    if (document.getElementById("dfs-sub-5")) return;
    injectStyles();
    const lbBtn = document.querySelector('.dfs-sub-nav[data-dfs-sub="4"]');
    if (lbBtn) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "dfs-sub-nav px-4 py-1.5 rounded-lg text-sm text-slate-600 hover:bg-slate-100";
      b.setAttribute("data-dfs-sub", "5");
      b.textContent = "Leverage & Waves";
      b.title = "Projected ownership vs 925 Model optimal %, leverage plays, overowned chalk and AM/PM wave stacks";
      b.addEventListener("click", () => { if (typeof switchDfsSubTab === "function") switchDfsSubTab(5); renderLeverage(); });
      lbBtn.insertAdjacentElement("afterend", b);
    }
    const mob = document.getElementById("mobile-dfs-sub");
    if (mob && !mob.querySelector('option[value="5"]')) {
      const o = document.createElement("option");
      o.value = "5";
      o.textContent = "Leverage & Waves";
      mob.appendChild(o);
    }
    const lb = document.getElementById("dfs-sub-4");
    if (lb) {
      const sec = document.createElement("div");
      sec.id = "dfs-sub-5";
      sec.className = "hidden p-4 sm:p-6";
      sec.style.background = COLORS.ivory;
      sec.innerHTML = '<div id="hx-lev-root" style="max-width:1400px;margin:0 auto"><div class="hx-muted">Loading leverage…</div></div>';
      lb.insertAdjacentElement("afterend", sec);
    }
  }

  function parseFinishForm(v) { return C.num(v); }

  async function buildLeverageData() {
    const [dk, fp, dfs, cheat, rf, weatherTxt] = await Promise.all([
      loadCsv("dk_salaries.csv"), loadCsv("fantasy_points.csv"), loadCsv("dg_dfs_projections.csv"),
      loadCsv("cheat_sheet.csv"), loadCsv("recent_form.csv"), fetchText("weather.csv"),
    ]);
    const byKey = (rows, field) => { const m = {}; rows.forEach((r) => { const k = C.nameKey(r[field] || r.player_name || r.name_adjusted); if (k && !m[k]) m[k] = r; }); return m; };
    const fpM = byKey(fp, "player_name"), dfsM = byKey(dfs, "player_name"), csM = byKey(cheat, "player_name"), rfM = byKey(rf, "player_name");
    const dkEvent = dk.length ? (dk[0].tournament || "") + (dk[0].slate_type ? " · " + dk[0].slate_type : "") : "";
    const dfsEvent = dfs.length ? dfs[0].event_name || "" : "";
    const dkKeys = new Set(dk.map((r) => C.nameKey(r.player_name)));
    const overlap = dfs.filter((r) => dkKeys.has(C.nameKey(r.player_name))).length;
    // Use the DraftKings salary slate when it lines up with the projections field; otherwise use the
    // projections field (which carries salary + projected ownership) so ownership and salaries match.
    const useDk = dk.length >= 6 && (dfs.length === 0 || overlap >= Math.min(dk.length, dfs.length) * 0.5);
    let pool = [];
    let slateLabel = "";
    if (useDk) {
      slateLabel = "DraftKings slate: " + dkEvent;
      pool = dk.map((r) => ({ name: r.player_name, salary: C.num(r.salary) })).filter((p) => p.salary);
    } else if (dfs.length >= 6) {
      slateLabel = "DraftKings projections field: " + dfsEvent;
      pool = dfs.map((r) => ({ name: C.displayName(r.player_name), salary: C.num(r.salary) })).filter((p) => p.salary);
    } else {
      slateLabel = "DraftKings slate: " + dkEvent;
      pool = dk.map((r) => ({ name: r.player_name, salary: C.num(r.salary) })).filter((p) => p.salary);
    }
    const seen = new Set();
    pool = pool.filter((p) => { const k = C.nameKey(p.name); if (seen.has(k)) return false; seen.add(k); return true; });
    pool.forEach((p) => {
      const k = C.nameKey(p.name);
      const f = fpM[k], d = dfsM[k], c = csM[k], r = rfM[k];
      let own = null, ownSrc = "";
      if (useDk && f && C.num(f.Ownership) > 0) { own = C.num(f.Ownership); ownSrc = "slate ownership"; }
      if (own == null && d && C.num(d.proj_ownership) > 0 && (!useDk || Math.abs((C.num(d.salary) || p.salary) - p.salary) <= 1500)) { own = C.num(d.proj_ownership); ownSrc = "projected ownership feed"; }
      p.ownFeed = own;
      p.ownFeedSrc = ownSrc;
      p.rank925 = c ? C.num(c.value_rank) : null;
      p.form = r ? C.num(r.value_avg) : null;
      p.points = d && C.num(d.proj_points_total) != null && !useDk ? C.num(d.proj_points_total) : (f && C.num(f["Fantasy Points"]) > 0 && useDk ? C.num(f["Fantasy Points"]) : null);
      // wave
      let wave = "", tee = "";
      if (d && !useDk) { wave = d.early_late_wave === "1" ? "AM" : d.early_late_wave === "0" ? "PM" : ""; tee = d.r1_teetime || ""; }
      if (!wave && f && f.Teetime) { tee = f.Teetime; const m = C.parseHour(f.Teetime); if (m != null) wave = m < 720 ? "AM" : "PM"; }
      if (!wave && waveIndex && waveIndex[k]) { wave = waveIndex[k].wave; tee = waveIndex[k].tee; }
      p.wave = wave; p.tee = tee;
    });
    // 925 projected points fallback: scale from 925 rank within the pool
    const pts = pool.map((p) => p.points).filter((x) => x != null);
    if (pts.length < pool.length * 0.6) {
      const ranked = pool.filter((p) => p.rank925 != null);
      const hi = pts.length ? Math.max(...pts) : 90, lo = pts.length ? Math.min(...pts) : 55;
      pool.forEach((p) => {
        if (p.points != null) return;
        if (p.rank925 != null && ranked.length > 1) p.points = hi - ((p.rank925 - 1) / (ranked.length - 1)) * (hi - lo);
        else p.points = (lo + hi) / 2;
        p.pointsEst = true;
      });
    } else {
      const avg = pts.reduce((a, b) => a + b, 0) / pts.length;
      pool.forEach((p) => { if (p.points == null) { p.points = avg; p.pointsEst = true; } });
    }
    const rows = C.leverageRows(pool);
    // weather waves
    const wx = parseWeather(weatherTxt);
    return { rows, slateLabel, weather: wx.waves, weatherTitle: wx.title, useDk };
  }

  function parseWeather(txt) {
    const lines = String(txt || "").split(/\r?\n/);
    const title = (lines[0] || "").replace(/,/g, "").trim();
    const hi = lines.findIndex((l) => /^Date,Time/.test(l));
    if (hi < 0 || !window.Papa) return { waves: [], title };
    const rows = window.Papa.parse(lines.slice(hi).join("\n"), { header: true, skipEmptyLines: true }).data.map((r) => ({
      date: r["Date"], time: r["Time"], temp: C.num(r["Temp (°F)"]), rain: C.num(r["Precip (in)"]) || 0,
      wind: C.num(r["Wind (mph)"]), gust: C.num(r["Gusts (mph)"]),
    }));
    return { waves: C.waveWeather(rows), title };
  }

  function levTag(r) {
    if (r.leverage >= 8) return '<span class="hx-pill green">Top leverage</span>';
    if (r.own >= 20 && r.leverage <= -8) return '<span class="hx-pill red">Overowned chalk</span>';
    if (r.leverage <= -8) return '<span class="hx-pill red">Overowned</span>';
    if (r.leverage >= 3) return '<span class="hx-pill">Leverage</span>';
    return '<span class="hx-muted">Neutral</span>';
  }

  function lockInBuilder(name) {
    try {
      if (typeof switchDfsSubTab === "function") switchDfsSubTab(4);
      if (typeof window.pgaLbAdd === "function") {
        try { if (typeof window.renderPgaLineupBuilder === "function") window.renderPgaLineupBuilder(); } catch (e) {}
        window.pgaLbAdd(name);
        const pool = document.getElementById("pga-lb-pool");
        const found = pool && [...pool.querySelectorAll("td")].some((td) => C.nameKey(td.textContent) === C.nameKey(name));
        toast(found ? C.displayName(name) + " sent to the Lineup Builder." : "Lineup Builder opened — " + C.displayName(name) + " is not in the current builder pool.");
      }
    } catch (e) { console.warn(e); }
  }

  async function renderLeverage() {
    ensureDfsTab();
    const root = document.getElementById("hx-lev-root");
    if (!root) return;
    if (!levData) {
      root.innerHTML = '<div class="hx-muted">Loading leverage…</div>';
      await loadWaves();
      try { levData = await buildLeverageData(); } catch (e) { console.warn(e); root.innerHTML = '<div class="hx-muted">Leverage data unavailable.</div>'; return; }
    }
    const rows = levData.rows.slice();
    if (!rows.length) { root.innerHTML = '<div class="hx-muted">No DraftKings salaries loaded for leverage.</div>'; return; }
    const byLev = rows.slice().sort((a, b) => b.leverage - a.leverage);
    const topLev = byLev.filter((r) => r.leverage > 0).slice(0, 5);
    const chalk = rows.filter((r) => r.leverage < 0).sort((a, b) => (b.own - a.own) || (a.leverage - b.leverage)).slice(0, 5);
    const feedCount = rows.filter((r) => r.ownSource === "feed").length;

    const miniList = (list, kind) => list.length ? list.map((r, i) =>
      '<div class="hx-leg"><div style="min-width:0"><div class="nm">' + (i + 1) + ". " + esc(C.displayName(r.name)) + '</div><div class="mt">' + money(r.salary) + " · Own " + r.own.toFixed(1) + "% · Optimal " + r.optimal.toFixed(1) + "%" + (r.wave ? " · " + r.wave : "") + "</div></div>" +
      '<div style="display:flex;gap:6px;align-items:center"><span class="hx-pill ' + (kind === "lev" ? "green" : "red") + '">' + pp(r.leverage) + "</span>" +
      '<button type="button" class="hx-btn ghost small" data-hx-lock="' + esc(r.name) + '" title="Add to the Lineup Builder">Lock</button></div></div>').join("")
      : '<div class="hx-muted">None on this slate.</div>';

    // waves
    const waves = levData.weather || [];
    const withAdv = waves.filter((w) => w.advantage);
    const tally = { AM: 0, PM: 0 };
    withAdv.forEach((w) => tally[w.advantage]++);
    const bestWave = tally.AM === tally.PM ? "" : tally.AM > tally.PM ? "AM" : "PM";
    const waveGolfers = (w) => rows.filter((r) => r.wave === w).sort((a, b) => (b.points - 0.15 * b.own) - (a.points - 0.15 * a.own));
    const waveCard = (w) => {
      const list = waveGolfers(w).slice(0, 6);
      return '<div class="hx-card"><h4>' + w + " wave stack " + (bestWave === w ? '<span class="hx-pill green">Weather edge</span>' : "") + "</h4>" +
        (list.length ? '<div class="hx-legs">' + list.map((r) => '<div class="hx-leg"><div><div class="nm">' + esc(C.displayName(r.name)) + '</div><div class="mt">' + money(r.salary) + (r.tee ? " · " + esc(String(r.tee).replace(/:\d\d\s/, " ")) : "") + " · Proj " + Number(r.points).toFixed(1) + " · Own " + r.own.toFixed(1) + '%</div></div><button type="button" class="hx-btn ghost small" data-hx-lock="' + esc(r.name) + '">Lock</button></div>').join("") + "</div>"
          : '<div class="hx-muted">No ' + w + " wave tee times for this slate.</div>") + "</div>";
    };
    const wxTable = waves.length ? '<div class="hx-scroll"><table class="hx-table"><thead><tr><th class="l">Day</th><th>AM wind</th><th>AM rain</th><th>PM wind</th><th>PM rain</th><th>Edge</th></tr></thead><tbody>' +
      waves.map((w) => "<tr><td class=\"l\">" + esc(w.date) + "</td><td>" + (w.AM.wind != null ? w.AM.wind.toFixed(0) + " mph" : "—") + "</td><td>" + w.AM.rain.toFixed(2) + " in</td><td>" + (w.PM.wind != null ? w.PM.wind.toFixed(0) + " mph" : "—") + "</td><td>" + w.PM.rain.toFixed(2) + " in</td><td>" + (w.advantage ? '<span class="hx-pill green">' + w.advantage + " easier</span>" : '<span class="hx-muted">Neutral</span>') + "</td></tr>").join("") +
      "</tbody></table></div>" : '<div class="hx-muted">No hourly forecast loaded.</div>';

    let html = '<div class="hx-panel"><div class="hx-head"><div><div class="hx-kicker">DFS · DraftKings</div><div class="hx-title">Leverage &amp; Weather-Wave Stacks</div>' +
      '<div class="hx-sub">' + esc(levData.slateLabel) + " · " + rows.length + " golfers · ownership from " + (feedCount ? "projections feed for " + feedCount + " golfers" : "the 925 ownership model") + (feedCount && feedCount < rows.length ? ", 925 ownership model for the other " + (rows.length - feedCount) : "") + "</div></div>" +
      '<div class="hx-toolbar"><button type="button" class="hx-btn light hx-export-btn" data-hx-export="leverage">Export</button></div></div>' +
      '<div class="hx-body"><div class="hx-three">' +
      '<div class="hx-card"><h4>Top Leverage plays</h4><div class="hx-legs">' + miniList(topLev, "lev") + "</div></div>" +
      '<div class="hx-card"><h4>Overowned chalk</h4><div class="hx-legs">' + miniList(chalk, "chalk") + "</div></div>" +
      '<div class="hx-card"><h4>Wave weather edge</h4>' + wxTable + '<div class="hx-muted" style="margin-top:6px">' + (bestWave ? "Forecast favors the <b>" + bestWave + "</b> wave on " + tally[bestWave] + " of " + waves.length + " days." : "No clear AM/PM edge in the current forecast.") + "</div></div>" +
      "</div>" +
      '<div class="hx-grid" style="margin-top:12px">' + waveCard("AM") + waveCard("PM") + "</div>" +
      '<div class="hx-card" style="margin-top:12px"><h4>Full leverage board</h4><div class="hx-scroll"><table class="hx-table" id="hx-lev-table"><thead><tr><th class="l">Golfer</th><th>Salary</th><th>925 Proj</th><th>Wave</th><th>Proj Own</th><th>925 Optimal %</th><th>Leverage</th><th class="l">Tag</th><th></th></tr></thead><tbody>' +
      byLev.map((r) => '<tr><td class="l"><b>' + esc(C.displayName(r.name)) + "</b></td><td>" + money(r.salary) + "</td><td>" + Number(r.points).toFixed(1) + "</td><td>" + (r.wave || "—") + "</td><td>" + r.own.toFixed(1) + "%" + (r.ownSource === "model" ? '<span class="hx-muted" title="Estimated by the 925 ownership model"> *</span>' : "") + "</td><td>" + r.optimal.toFixed(1) + '%</td><td class="' + (r.leverage > 0 ? "hx-pos" : r.leverage < 0 ? "hx-neg" : "") + '"><b>' + pp(r.leverage) + '</b></td><td class="l">' + levTag(r) + '</td><td><button type="button" class="hx-btn ghost small" data-hx-lock="' + esc(r.name) + '">Lock</button></td></tr>').join("") +
      "</tbody></table></div>" +
      '<details class="hx-muted" style="margin-top:8px"><summary style="cursor:pointer;font-weight:600;color:#174D4D">How these numbers are built</summary>' +
      "<p><b>Proj Own</b>: projected ownership from the slate ownership feed when available; otherwise (*) the 925 ownership model — popularity = 0.40·salary percentile + 0.35·925 rank percentile + 0.25·recent-form percentile, weighted exponentially and scaled to 600% total.</p>" +
      "<p><b>925 Optimal %</b>: share of the top 1% of salary-cap-legal 6-golfer lineups (ranked by 925 projected points, $50,000 cap) that include the golfer.</p>" +
      "<p><b>Leverage</b> = 925 Optimal % − Proj Own. Positive = the 925 Model uses the golfer more than the field; negative chalk = owned more than optimal.</p>" +
      "<p><b>Wave edge</b>: AM (7–11 AM) vs PM (noon–6 PM) scoring conditions from wind, gusts, rain and cold; the easier wave is the stack side.</p></details>" +
      "</div></div></div>";
    root.innerHTML = html;
    root.querySelectorAll("[data-hx-lock]").forEach((b) => b.addEventListener("click", () => lockInBuilder(b.getAttribute("data-hx-lock"))));
    window.__hxLeverage = { rows: byLev, topLev, chalk, bestWave, slateLabel: levData.slateLabel };
  }

  // ═════════════════════════════ Creator export ═════════════════════════════
  let logoImg = null;
  function loadLogo() {
    if (logoImg) return Promise.resolve(logoImg);
    return new Promise((res) => {
      const im = new Image();
      im.onload = () => { logoImg = im; res(im); };
      im.onerror = () => res(null);
      im.src = LOGO;
    });
  }

  function tableFromElement(tbl) {
    if (!tbl) return null;
    const headers = [...tbl.querySelectorAll("thead th")].map((th) => th.textContent.replace(/\s+/g, " ").trim());
    const rows = [...tbl.querySelectorAll("tbody tr")].map((tr) => [...tr.querySelectorAll("td")].map((td) => td.textContent.replace(/\s+/g, " ").trim())).filter((r) => r.length > 1);
    return { headers, rows };
  }

  function previewRows(body, idx) {
    const trs = [...body.querySelectorAll("table.pv-table tbody tr")].filter((tr) => tr.querySelectorAll("td").length > 1).slice(0, 14);
    return trs.map((tr) => idx.map((i) => {
      const td = tr.querySelectorAll("td")[i];
      if (!td) return "";
      const c = td.cloneNode(true);
      c.querySelectorAll(".pv-ftag").forEach((x) => x.remove());
      return c.textContent.replace(/\s+/g, " ").trim();
    }));
  }

  function collectExport(kind) {
    if (kind === "bestbets") {
      const cards = [...document.querySelectorAll("#bb-spotlight .bb-spot-card")];
      const meta = (document.getElementById("bb-spot-meta") || {}).textContent || "";
      const rows = cards.map((c, i) => [
        String(i + 1),
        (c.querySelector(".bb-spot-player") || {}).textContent || "",
        (c.querySelector(".bb-spot-market") || {}).textContent || "",
        ((c.querySelector(".bb-price") || {}).textContent || "").trim(),
        ((c.querySelector(".bb-book") || {}).textContent || "").trim(),
        (((c.querySelector(".bb-spot-fair b") || {}).textContent) || "").trim(),
        ((c.querySelector(".bb-spot-ev") || {}).textContent || "").replace(/\s*EV\s*$/, "").trim(),
      ].map((x) => String(x).replace(/\s+/g, " ").trim()));
      if (!rows.length) {
        const t = tableFromElement(document.querySelector("#betting-sub-1 table"));
        if (t) return { title: "925 Best Bets", subtitle: "Betting Odds", headers: t.headers.slice(0, 8), rows: t.rows.slice(0, 12).map((r) => r.slice(0, 8)) };
      }
      return { title: "925 Best Bets", subtitle: meta.trim(), headers: ["#", "Golfer", "Market", "Best Price", "Book", "925 Fair Odds", "EV"], rows };
    }
    if (kind === "props") {
      if (!candidates.length) candidates = buildLegCandidates();
      const list = candidates.slice().sort((a, b) => b.hit - a.hit).slice(0, 12);
      const plats = new Set(list.map((l) => l.platform));
      const rows = list.map((l, i) => [String(i + 1), C.displayName(l.player), l.side + " " + lineFmt(l.line), l.stat].concat(plats.size > 1 ? [l.platform] : []).concat([l.proj != null ? Number(l.proj).toFixed(2) : "\u2014", pct(l.hit), l.wave ? l.wave : "\u2014"]));
      return { title: "Props Board", subtitle: "Top props by 925 hit % \u00b7 PrizePicks / Underdog vs specialist + weather-adjusted projections", headers: ["#", "Golfer", "Pick", "Stat"].concat(new Set(list.map((l) => l.platform)).size > 1 ? ["Platform"] : []).concat(["Proj", "925 Hit %", "Wave"]), rows };
    }
    if (kind === "slip") {
      const { platform, ev } = slipEval();
      const lab = C.PAYOUTS[platform];
      const rows = slip.legs.map((l, i) => [String(i + 1), C.displayName(l.player), l.side + " " + lineFmt(l.line), l.stat, pct(l.hit), l.proj != null ? Number(l.proj).toFixed(2) : "—"]);
      const sub = slip.legs.length >= 2
        ? platform + " " + (slip.mode === "flex" ? lab.flexLabel : lab.powerLabel) + " · Combined hit " + pct(ev.combined) + " · Payout " + (ev.table ? ev.table[0] + "x" : "—") + " · EV " + (ev.ev == null ? "—" : pp(ev.ev) + "%")
        : "Add 2–6 legs to price the slip";
      return { title: "Pick'em Slip", subtitle: sub, headers: ["#", "Golfer", "Pick", "Stat", "925 Hit %", "Proj"], rows };
    }
    if (kind === "leverage") {
      const L = window.__hxLeverage;
      const rows = L ? L.rows.slice(0, 14).map((r, i) => [String(i + 1), C.displayName(r.name), money(r.salary), r.own.toFixed(1) + "%", r.optimal.toFixed(1) + "%", pp(r.leverage), r.wave || "—"]) : [];
      return { title: "DFS Leverage", subtitle: L ? L.slateLabel : "", headers: ["#", "Golfer", "Salary", "Proj Own", "925 Optimal %", "Leverage", "Wave"], rows };
    }
    if (kind === "preview") {
      const body = document.getElementById("pv-upcoming-body");
      const ev = body ? (body.querySelector(".pv-evname") || {}).textContent || "" : "";
      const meta = body ? (body.querySelector(".pv-meta") || {}).textContent || "" : "";
      const t = tableFromElement(body && body.querySelector("table.pv-table"));
      if (!t) return { title: "Upcoming Event Preview", subtitle: ev, headers: [], rows: [] };
      const want = ["#", "Golfer", "Model Rank", "925 Fit", "Key Stat Fit", "Form Avg SG", "SG Tot", "Win %", "Top 10 %"];
      const idx = want.map((w) => t.headers.findIndex((h) => h.replace(/[▲▼]/g, "").trim() === w)).filter((i) => i >= 0);
      return { title: "Upcoming Event Preview", subtitle: [ev, meta].filter(Boolean).join(" · "), headers: idx.map((i) => t.headers[i].replace(/[▲▼]/g, "").trim()), rows: previewRows(body, idx) };
    }
    if (kind === "oad-week" && window.__hxOadExport && window.__hxOadExport.week) {
      return window.__hxOadExport.week;
    }
    if (kind === "oad-season" && window.__hxOadExport && window.__hxOadExport.season) {
      return window.__hxOadExport.season;
    }
    return { title: BRAND, subtitle: "", headers: [], rows: [] };
  }

  function fit(ctx, text, maxW) {
    let s = String(text == null ? "" : text);
    if (ctx.measureText(s).width <= maxW) return s;
    while (s.length > 1 && ctx.measureText(s + "…").width > maxW) s = s.slice(0, -1);
    return s + "…";
  }

  async function renderExportCanvas(data, size) {
    const W = size === "social" ? 1080 : 1920;
    const H = size === "social" ? 1350 : 1080;
    const cv = document.createElement("canvas");
    cv.width = W; cv.height = H;
    const ctx = cv.getContext("2d");
    try { await document.fonts.load("600 40px Fraunces"); await document.fonts.load("600 24px Inter"); } catch (e) {}
    const logo = await loadLogo();
    // background
    ctx.fillStyle = COLORS.ivory;
    ctx.fillRect(0, 0, W, H);
    const headH = size === "social" ? 230 : 190;
    const g = ctx.createLinearGradient(0, 0, W, headH);
    g.addColorStop(0, "#123f3f"); g.addColorStop(0.55, COLORS.deep); g.addColorStop(1, "#1f5f5a");
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, W, headH);
    ctx.fillStyle = COLORS.brass;
    ctx.fillRect(0, headH, W, 6);
    const pad = size === "social" ? 56 : 72;
    let tx = pad;
    if (logo) {
      const ls = size === "social" ? 120 : 118;
      ctx.save();
      ctx.beginPath(); ctx.arc(pad + ls / 2, headH / 2, ls / 2, 0, Math.PI * 2); ctx.closePath(); ctx.clip();
      ctx.drawImage(logo, pad, headH / 2 - ls / 2, ls, ls);
      ctx.restore();
      tx = pad + ls + 28;
    }
    ctx.fillStyle = COLORS.brassLt;
    ctx.font = "700 " + (size === "social" ? 22 : 22) + "px Inter, sans-serif";
    ctx.fillText(BRAND.toUpperCase(), tx, headH / 2 - (size === "social" ? 44 : 40));
    ctx.fillStyle = "#f8f5ec";
    ctx.font = "600 " + (size === "social" ? 60 : 64) + "px Fraunces, Georgia, serif";
    ctx.fillText(fit(ctx, data.title, W - tx - pad), tx, headH / 2 + (size === "social" ? 18 : 22));
    if (data.subtitle) {
      ctx.fillStyle = "#d6e2df";
      ctx.font = "500 " + (size === "social" ? 22 : 24) + "px Inter, sans-serif";
      ctx.fillText(fit(ctx, data.subtitle, W - tx - pad), tx, headH / 2 + (size === "social" ? 58 : 60));
    }
    // table
    const top = headH + (size === "social" ? 50 : 44);
    const bottom = H - 80;
    const cols = data.headers.length || 1;
    const rows = data.rows;
    const rowH = Math.min(size === "social" ? 74 : 62, Math.max(34, (bottom - top - 56) / Math.max(rows.length, 1)));
    const tableW = W - pad * 2;
    // column widths from content (header + cells), normalized to the table width
    ctx.font = "600 26px Inter, sans-serif";
    const weights = data.headers.map((h, i) => {
      if (/^#$/.test(h.trim())) return 60;
      let w = ctx.measureText(h.toUpperCase()).width * 0.78;
      rows.forEach((r) => { w = Math.max(w, ctx.measureText(String(r[i] == null ? "" : r[i])).width); });
      return w + 40;
    });
    const wsum = weights.reduce((a, b) => a + b, 0) || 1;
    const colW = weights.map((w) => (tableW * w) / wsum);
    const leftCols = data.headers.map((h, i) => i === 0 && /^#$/.test(h.trim()) ? false : /golfer|player|prop|pick|stat|market|book|wave|tag/i.test(h));
    ctx.fillStyle = COLORS.deep;
    ctx.fillRect(pad, top, tableW, 52);
    ctx.font = "700 " + (size === "social" ? 19 : 20) + "px Inter, sans-serif";
    ctx.fillStyle = COLORS.brassLt;
    let x = pad;
    data.headers.forEach((h, i) => {
      const label = h.toUpperCase();
      if (leftCols[i]) ctx.fillText(fit(ctx, label, colW[i] - 20), x + 12, top + 33);
      else { const t = fit(ctx, label, colW[i] - 20); ctx.fillText(t, x + colW[i] - 12 - ctx.measureText(t).width, top + 33); }
      x += colW[i];
    });
    let y = top + 52;
    const fs = Math.max(16, Math.min(size === "social" ? 25 : 26, rowH * 0.46));
    if (!rows.length) {
      ctx.fillStyle = "#5f6b6b";
      ctx.font = "500 26px Inter, sans-serif";
      ctx.fillText("No rows to export yet.", pad + 12, y + 50);
    }
    rows.forEach((r, ri) => {
      if (y + rowH > bottom) return;
      ctx.fillStyle = ri % 2 ? COLORS.ivory : COLORS.ivory2;
      ctx.fillRect(pad, y, tableW, rowH);
      ctx.strokeStyle = "#e7e1d3";
      ctx.beginPath(); ctx.moveTo(pad, y + rowH); ctx.lineTo(pad + tableW, y + rowH); ctx.stroke();
      let cx = pad;
      r.forEach((cell, i) => {
        if (i >= cols) return;
        ctx.fillStyle = leftCols[i] ? COLORS.ink : COLORS.deep;
        ctx.font = (leftCols[i] ? "600 " : "500 ") + fs + "px Inter, sans-serif";
        const txt = fit(ctx, cell, colW[i] - 22);
        if (leftCols[i]) ctx.fillText(txt, cx + 12, y + rowH / 2 + fs * 0.36);
        else ctx.fillText(txt, cx + colW[i] - 12 - ctx.measureText(txt).width, y + rowH / 2 + fs * 0.36);
        cx += colW[i];
      });
      y += rowH;
    });
    // footer
    ctx.fillStyle = COLORS.brass;
    ctx.fillRect(pad, H - 62, tableW, 2);
    ctx.fillStyle = "#5f6b6b";
    ctx.font = "600 20px Inter, sans-serif";
    ctx.fillText(BRAND, pad, H - 28);
    const d = new Date().toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
    ctx.fillText(d, W - pad - ctx.measureText(d).width, H - 28);
    return cv;
  }

  function toTsv(data) {
    return [data.headers.join("\t")].concat(data.rows.map((r) => r.join("\t"))).join("\n");
  }
  function toCsv(data) {
    const q = (v) => { const s = String(v == null ? "" : v); return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s; };
    return [data.headers.map(q).join(",")].concat(data.rows.map((r) => r.map(q).join(","))).join("\n");
  }
  async function copyText(text) {
    try { await navigator.clipboard.writeText(text); return true; } catch (e) {
      try { const ta = document.createElement("textarea"); ta.value = text; document.body.appendChild(ta); ta.select(); document.execCommand("copy"); ta.remove(); return true; } catch (e2) { return false; }
    }
  }

  async function openExport(kind) {
    injectStyles();
    const data = collectExport(kind);
    let size = "youtube";
    const modal = document.createElement("div");
    modal.className = "hx-modal";
    modal.id = "hx-export-modal";
    modal.innerHTML = '<div class="hx-dialog" role="dialog" aria-label="Creator export"><div class="bar"><div><div class="hx-kicker" style="color:#8a6a2a">Creator export</div><div style="font-family:Fraunces,Georgia,serif;font-size:18px;color:#174D4D">' + esc(data.title) + "</div></div>" +
      '<div class="hx-toolbar"><div class="hx-seg"><button type="button" data-hx-size="youtube" class="on">YouTube 1920×1080</button><button type="button" data-hx-size="social">Social 1080×1350</button></div>' +
      '<button type="button" class="hx-btn" data-hx-dl>Download PNG</button>' +
      '<button type="button" class="hx-btn ghost" data-hx-copy>Copy table</button>' +
      '<button type="button" class="hx-btn ghost" data-hx-csv>Download CSV</button>' +
      '<button type="button" class="hx-btn ghost" data-hx-close>Close</button></div></div>' +
      '<div class="hx-preview"><img alt="Export preview"></div>' +
      (data.rows.length ? "" : '<div class="hx-muted" style="padding:0 16px 14px">Nothing to export yet — open the section and let it load first.</div>') +
      "</div>";
    document.body.appendChild(modal);
    let canvas = null;
    const draw = async () => {
      canvas = await renderExportCanvas(data, size);
      modal.querySelector("img").src = canvas.toDataURL("image/png");
      window.__hxLastExport = { kind, size, w: canvas.width, h: canvas.height, rows: data.rows.length, title: data.title };
    };
    await draw();
    modal.querySelectorAll("[data-hx-size]").forEach((b) => b.addEventListener("click", () => {
      size = b.getAttribute("data-hx-size");
      modal.querySelectorAll("[data-hx-size]").forEach((x) => x.classList.toggle("on", x === b));
      draw();
    }));
    modal.querySelector("[data-hx-dl]").addEventListener("click", () => {
      if (!canvas) return;
      const a = document.createElement("a");
      a.href = canvas.toDataURL("image/png");
      a.download = "ninetofive-" + kind + "-" + (size === "social" ? "1080x1350" : "1920x1080") + ".png";
      document.body.appendChild(a); a.click(); a.remove();
    });
    modal.querySelector("[data-hx-copy]").addEventListener("click", async () => { toast((await copyText(toTsv(data))) ? "Table copied — paste into a sheet or doc." : "Copy failed"); });
    modal.querySelector("[data-hx-csv]").addEventListener("click", () => {
      const blob = new Blob([toCsv(data)], { type: "text/csv;charset=utf-8;" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = "ninetofive-" + kind + ".csv";
      document.body.appendChild(a); a.click(); a.remove();
    });
    const close = () => modal.remove();
    modal.querySelector("[data-hx-close]").addEventListener("click", close);
    modal.addEventListener("click", (e) => { if (e.target === modal) close(); });
  }
  window.hubOpenExport = openExport;
  window.hubCollectExport = collectExport;

  function mkExportBtn(kind, light) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "hx-btn small hx-export-btn " + (light ? "light" : "ghost");
    b.setAttribute("data-hx-export", kind);
    b.textContent = "Export";
    b.title = "Creator export: branded PNG (YouTube 1920×1080 or social 1080×1350), copy table or CSV";
    return b;
  }

  function ensurePropsExportButtons() {
    const sec = document.getElementById("betting-sub-0");
    if (!sec) return;
    const h2 = [...sec.querySelectorAll("h2")].find((h) => h.textContent.trim() === "Props");
    if (h2 && !sec.querySelector('[data-hx-export="props"]')) {
      const bar = h2.parentElement && h2.parentElement.nextElementSibling;
      if (bar) bar.appendChild(mkExportBtn("props"));
      else h2.insertAdjacentElement("afterend", mkExportBtn("props"));
    }
  }

  function ensureBestBetsExport() {
    const spot = document.getElementById("bb-spotlight");
    if (!spot || spot.querySelector('[data-hx-export="bestbets"]')) return;
    injectStyles();
    const head = spot.querySelector(".bb-spot-head") || spot;
    const meta = head.querySelector("#bb-spot-meta");
    const b = mkExportBtn("bestbets", true);
    if (meta) meta.insertAdjacentElement("afterend", b);
    else head.appendChild(b);
  }

  function ensurePreviewExport() {
    const body = document.getElementById("pv-upcoming-body");
    if (!body) return;
    const head = body.querySelector(".pv-head");
    if (!head || body.querySelector('[data-hx-export="preview"]')) return;
    injectStyles();
    const b = mkExportBtn("preview");
    b.classList.remove("ghost");
    (head.lastElementChild && head.lastElementChild !== head.firstElementChild ? head.lastElementChild : head).appendChild(b);
  }

  document.addEventListener("click", (e) => {
    const b = e.target.closest && e.target.closest("[data-hx-export]");
    if (!b) return;
    e.preventDefault();
    e.stopPropagation();
    openExport(b.getAttribute("data-hx-export")).catch((err) => { console.warn("export", err); toast("Export failed"); });
  }, true);

  // ───────────────────────────── Boot + observers ─────────────────────────────

  function hookDfsSwitch() {
    if (typeof switchDfsSubTab === "function" && !switchDfsSubTab.__hx) {
      const orig = switchDfsSubTab;
      const wrapped = function (sub) {
        const r = orig.apply(this, arguments);
        if (Number(sub) === 5) { try { renderLeverage(); } catch (e) { console.warn(e); } }
        return r;
      };
      wrapped.__hx = true;
      window.switchDfsSubTab = wrapped;
      try { switchDfsSubTab = wrapped; } catch (e) {}
    }
  }

  function hookPropsRender() {
    if (typeof renderPropsTab === "function" && !renderPropsTab.__hx) {
      const orig = renderPropsTab;
      const wrapped = function () {
        const r = orig.apply(this, arguments);
        scheduleProps();
        return r;
      };
      wrapped.__hx = true;
      window.renderPropsTab = wrapped;
      try { renderPropsTab = wrapped; } catch (e) {}
    }
  }

  let obsTimer = null;
  function scan() {
    try { hookPropsRender(); } catch (e) {}
    try { hookDfsSwitch(); } catch (e) {}
    try { ensureDfsTab(); } catch (e) {}
    try { if (document.getElementById("betting-sub-0")) { ensureSlipPanel(); ensurePropsExportButtons(); } } catch (e) {}
    try { ensureBestBetsExport(); } catch (e) {}
    try { ensurePreviewExport(); } catch (e) {}
  }
  function scheduleScan() {
    clearTimeout(obsTimer);
    obsTimer = setTimeout(scan, 200);
  }

  function boot() {
    injectStyles();
    loadSlip();
    scan();
    const mo = new MutationObserver(scheduleScan);
    mo.observe(document.body, { childList: true, subtree: true });
    const propsSec = document.getElementById("betting-sub-0");
    if (propsSec && !propsSec.classList.contains("hidden")) scheduleProps();
    // if props data arrives later
    let tries = 0;
    const iv = setInterval(() => {
      tries++;
      if (document.getElementById("hx-slip-panel") && !candidates.length && propsRows().length) scheduleProps();
      if (tries > 40) clearInterval(iv);
    }, 1500);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot); else boot();
})();
