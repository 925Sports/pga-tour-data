/* NineToFive Fantasy Golf Hub — Integrated PGA DFS Lineup Builder UI
 * Lazy-loaded together with assets/lineup-builder-core.js and assets/lineup-builder.css.
 * Zero impact on Cheat Sheet, Course History, Key Stats, Recent Form, or Custom Model.
 */
(function () {
  "use strict";
  if (window.__pgaLbLoaded) return;
  window.__pgaLbLoaded = true;

  const C = window.PgaLineupBuilderCore;
  if (!C) return;

  const REMOTE_SLATE_URL = "https://raw.githubusercontent.com/925Sports/golf/main/pga-slates-data.csv";

  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const money = (v) => (v == null || !Number.isFinite(Number(v)) ? "—" : "$" + Math.round(Number(v)).toLocaleString());
  const num = (v, d) => (v == null || !Number.isFinite(Number(v)) ? "—" : Number(v).toFixed(d == null ? 1 : d));
  const signed = (v, d) => (v == null || !Number.isFinite(Number(v)) ? "—" : (Number(v) > 0 ? "+" : "") + Number(v).toFixed(d == null ? 1 : d));

  // ───────────────────────────── State ─────────────────────────────
  const S = {
    initialized: false,
    loading: false,
    activeTab: 0, // 0=Optimizer, 1=Variations, 2=GPP Tiered
    dark: false,
    slates: {}, // slateName -> player[]
    slateNames: [],
    selectedSlate: "",
    projSource: "925", // "925" | "custom_model" | "csv"
    projSourceLabel: "925 Model",
    baseProjections: {}, // slate -> { displayName -> fp }
    weatherWaves: [],
    advantagedWave: "",
    weatherSummary: "",
    // Filters
    filterPlayers: new Set(),
    filterTeetimes: new Set(),
    filterCourses: new Set(),
    playerSearch: "",
    // Optimizer settings
    optMode: "balanced", // balanced | ceiling | floor
    globalMaxExposure: 100,
    minSalary: 40000,
    maxSalary: 50000,
    minTotalOwnership: 0,
    maxTotalOwnership: 500,
    numLineups: 20,
    minProjectedFP: 0,
    minUnique: 1,
    minLeveragePlayers: 0,
    waveRule: "none",
    waveCount: 4,
    weatherBoostPct: 0,
    // Groups
    groups: [],
    editingGroupIdx: -1,
    groupModalCond: "",
    groupModalPlayers: new Set(),
    // Sorting
    poolSort: { key: "projectedFP", dir: "desc" },
    luSort: { key: "totalPoints", dir: "desc" },
    // Results
    generatedLineups: [],
    genLog: [],
    genElapsedMs: 0,
    // Replace modal
    replaceCtx: null, // { target: "opt"|"gpp"|"var", luIdx, slotIdx }
    // Variations tab
    baseLineup: [],
    pivotMap: {}, // baseDisplayName -> Set(pivotDisplayName)
    selectedPivotBase: "",
    pivotOnly: true,
    varSearch: "",
    varSort: "salary",
    numVariations: 50,
    numSwaps: 1,
    salaryTolerance: 1500,
    variations: [],
    varLog: [],
    // GPP Tiered tab
    gppMode: "classic",
    gppTiers: C.CLASSIC_GPP_TIERS.map((t) => ({ ...t })),
    gppNumLineups: 20,
    gppLeaveMoney: 400,
    gppMinUnique: 2,
    gppOptMode: "ceiling",
    gppLineups: [],
    gppLog: [],
  };

  function toast(msg) {
    const prev = document.getElementById("plb-toast");
    if (prev) prev.remove();
    const el = document.createElement("div");
    el.id = "plb-toast";
    el.className = "plb-toast";
    el.textContent = msg;
    document.body.appendChild(el);
    setTimeout(() => { if (el.parentNode) el.remove(); }, 3400);
  }

  // ───────────────────────────── Data Fetching ─────────────────────────────
  const fileCache = {};
  function dataUrls(file) {
    const urls = ["data/" + file];
    try { if (typeof DATA_BASE !== "undefined" && DATA_BASE) urls.push(DATA_BASE + "/" + file); } catch (e) {}
    urls.push("https://raw.githubusercontent.com/925Sports/pga-tour-data/main/data/" + file);
    return urls;
  }

  async function fetchText(file) {
    if (fileCache[file]) return fileCache[file];
    fileCache[file] = (async () => {
      for (const u of dataUrls(file)) {
        try {
          const ctl = typeof AbortController !== "undefined" ? new AbortController() : null;
          const t = ctl ? setTimeout(() => ctl.abort(), 12000) : null;
          let r;
          try { r = await fetch(u + (u.includes("?") ? "&" : "?") + "v=" + Date.now().toString().slice(0, -5), { cache: "no-cache", signal: ctl ? ctl.signal : undefined }); }
          finally { if (t) clearTimeout(t); }
          if (r.ok) return await r.text();
        } catch (e) {}
      }
      return "";
    })();
    return fileCache[file];
  }

  function parseCsv(text) {
    if (!text) return [];
    if (window.Papa) return window.Papa.parse(text.trim(), { header: true, skipEmptyLines: true }).data || [];
    // Lightweight fallback CSV parser if PapaParse is absent
    const lines = text.trim().split(/\r?\n/);
    if (lines.length < 2) return [];
    const headers = lines[0].split(",").map((h) => h.replace(/^"|"$/g, "").trim());
    return lines.slice(1).map((line) => {
      const vals = line.split(",");
      const obj = {};
      headers.forEach((h, i) => { obj[h] = (vals[i] || "").replace(/^"|"$/g, "").trim(); });
      return obj;
    });
  }

  function parseWeatherAdvantage(txt) {
    if (!txt) return { waves: [], advantagedWave: "", summary: "" };
    const lines = txt.split(/\r?\n/);
    const hi = lines.findIndex((l) => /^Date,Time,/i.test(l.trim()));
    if (hi < 0) return { waves: [], advantagedWave: "", summary: "" };
    const rows = parseCsv(lines.slice(hi).join("\n"));
    if (window.HubExtrasCore && typeof window.HubExtrasCore.waveWeather === "function") {
      const waves = window.HubExtrasCore.waveWeather(rows) || [];
      const tally = { AM: 0, PM: 0 };
      waves.forEach((w) => { if (w.advantage === "AM" || w.advantage === "PM") tally[w.advantage]++; });
      const adv = tally.AM === tally.PM ? "" : (tally.AM > tally.PM ? "AM" : "PM");
      const summary = adv ? (adv + " wave forecast advantage (" + tally[adv] + " of " + waves.length + " days calmer)") : "Balanced AM/PM weather forecast";
      return { waves, advantagedWave: adv, summary };
    }
    // Lightweight wind comparison AM (6-11) vs PM (12-17)
    let amWind = 0, amN = 0, pmWind = 0, pmN = 0;
    rows.forEach((r) => {
      const mins = C.parseTeeTimeMinutes(r.Time || r.time);
      const w = parseFloat(r["Wind (mph)"] || r.wind || "");
      if (mins == null || !Number.isFinite(w)) return;
      if (mins >= 360 && mins < 720) { amWind += w; amN++; }
      else if (mins >= 720 && mins < 1080) { pmWind += w; pmN++; }
    });
    if (amN && pmN) {
      const amAvg = amWind / amN, pmAvg = pmWind / pmN;
      const diff = Math.abs(amAvg - pmAvg);
      const adv = diff >= 1.5 ? (amAvg < pmAvg ? "AM" : "PM") : "";
      const summary = adv
        ? (adv + " wave calmer (" + (adv === "AM" ? amAvg : pmAvg).toFixed(1) + " vs " + (adv === "AM" ? pmAvg : amAvg).toFixed(1) + " mph wind)")
        : ("Even AM/PM wind (" + amAvg.toFixed(1) + " vs " + pmAvg.toFixed(1) + " mph)");
      return { waves: [], advantagedWave: adv, summary };
    }
    return { waves: [], advantagedWave: "", summary: "" };
  }

  function buildOadVarianceMap(oadJson) {
    const map = {};
    if (!oadJson || !Array.isArray(oadJson.golfers)) return map;
    oadJson.golfers.forEach((g) => {
      const k = C.cmNameKey(g.name || "");
      if (!k) return;
      const now = g.now || {};
      const sdMult = now.sd_mult || g.sd_mult || now.var_mult || g.var_mult || null;
      const layoff = now.layoff_weeks != null ? now.layoff_weeks : (g.layoff_weeks != null ? g.layoff_weeks : null);
      const streak = now.streak_starts != null ? now.streak_starts : (g.streak_starts != null ? g.streak_starts : null);
      const cutPct = now.cut != null ? Number(now.cut) / 100 : null;
      map[k] = { sdMult, layoff, streak, cutPct };
    });
    return map;
  }

  function buildCheatMap(cheatRowsCsv) {
    const map = {};
    (cheatRowsCsv || []).forEach((r) => {
      const k = C.cmNameKey(r.player_name || r.name_adjusted || "");
      if (!k) return;
      // Compute finish volatility from rf1..rf7 if present
      const fins = [];
      for (let i = 1; i <= 7; i++) {
        const raw = String(r["rf" + i] || "").trim();
        if (!raw) continue;
        if (/^CUT/i.test(raw)) fins.push(80);
        else {
          const m = raw.match(/^(\d+)/);
          if (m) fins.push(parseInt(m[1], 10));
        }
      }
      let finVol = 1.0;
      if (fins.length >= 3) {
        const mean = fins.reduce((a, b) => a + b, 0) / fins.length;
        const sd = Math.sqrt(fins.reduce((s, x) => s + (x - mean) * (x - mean), 0) / fins.length);
        finVol = Math.max(0.90, Math.min(1.15, 0.88 + sd / 75));
      }
      map[k] = {
        rank925: parseFloat(r.value_rank || "") || null,
        course: r.course_name || "",
        eventName: r.event_name || "",
        finishVolatility: finVol,
      };
    });
    return map;
  }

  function enrichAndComputeLeverage(players, oadMap, cheatMap) {
    if (!players.length) return players;
    const sds = players.map((p) => Number(p.stdDev || 0)).filter((x) => x > 0);
    const avgSd = sds.length ? sds.reduce((a, b) => a + b, 0) / sds.length : 19.5;

    // Enrich variance + cheat metadata
    players.forEach((p) => {
      const k = C.cmNameKey(p.baseName);
      const ov = oadMap[k];
      const ch = cheatMap[k];
      if (ov) {
        if (ov.sdMult) p.precomputedSdMult = ov.sdMult;
        if (ov.layoff != null) p.layoffWeeks = ov.layoff;
        if (ov.streak != null) p.streakStarts = ov.streak;
        if ((!p.madeCut || p.madeCut <= 0) && ov.cutPct) p.madeCut = ov.cutPct;
      }
      if (ch) {
        if (!p.rank925 && ch.rank925) p.rank925 = ch.rank925;
        if (!p.course && ch.course) p.course = ch.course;
        p.finishVolatility = ch.finishVolatility;
      }
      Object.assign(p, C.computeVarianceProfile(p, avgSd));
    });

    // Compute optimal % and leverage using HubExtrasCore when available, else inline softmax optimal proxy
    if (window.HubExtrasCore && typeof window.HubExtrasCore.leverageRows === "function") {
      try {
        const levRows = window.HubExtrasCore.leverageRows(players.map((p) => ({
          name: p.baseName,
          salary: p.salary,
          points: p.projectedFP,
          own: p.ownership,
          wave: p.wave,
          tee: p.teetime,
        })));
        const lMap = new Map(levRows.map((r) => [C.cmNameKey(r.name), r]));
        players.forEach((p) => {
          const lr = lMap.get(C.cmNameKey(p.baseName));
          if (lr) {
            p.optimalPct = Math.round(Number(lr.optPct || 0) * 10) / 10;
            p.leverage = Math.round(Number(lr.leverage || 0) * 10) / 10;
          }
        });
        return players;
      } catch (e) {}
    }

    // Inline fallback optimal % & leverage (value-weighted softmax scaled to 600% total)
    const vals = players.map((p) => p.projectedFP - (p.salary / 1000) * 5.2);
    const maxV = Math.max(...vals);
    const exps = vals.map((v) => Math.exp((v - maxV) / 4.5));
    const sumE = exps.reduce((a, b) => a + b, 0) || 1;
    players.forEach((p, i) => {
      const optPct = Math.min(95, Math.round((exps[i] / sumE) * 600 * 10) / 10);
      p.optimalPct = optPct;
      p.leverage = Math.round((optPct - p.ownership) * 10) / 10;
    });
    return players;
  }

  async function loadAllHubData(includeRemoteFallback) {
    S.loading = true;
    render();
    try {
      const [dfsTxt, dkTxt, fpTxt, csTxt, wxTxt, oadTxt] = await Promise.all([
        fetchText("dg_dfs_projections.csv"),
        fetchText("dk_salaries.csv"),
        fetchText("fantasy_points.csv"),
        fetchText("cheat_sheet.csv"),
        fetchText("weather.csv"),
        fetchText("one_and_done.json"),
      ]);

      const dfsRows = parseCsv(dfsTxt);
      const dkRows = parseCsv(dkTxt);
      const fpRows = parseCsv(fpTxt);
      const csRows = parseCsv(csTxt);
      let oadJson = null;
      try { if (oadTxt) oadJson = JSON.parse(oadTxt); } catch (e) {}

      const wx = parseWeatherAdvantage(wxTxt);
      S.weatherWaves = wx.waves;
      S.advantagedWave = wx.advantagedWave;
      S.weatherSummary = wx.summary;

      const oadMap = buildOadVarianceMap(oadJson);
      const cheatMap = buildCheatMap(csRows);

      // Build DK ID lookup from dk_salaries.csv
      const dkByKey = {};
      dkRows.forEach((r) => {
        const k = C.cmNameKey(r.player_name || "");
        if (k) dkByKey[k] = r;
      });

      const slates = {};

      // 1) Main Hub Slate from dg_dfs_projections.csv
      if (dfsRows.length >= 6) {
        const evName = dfsRows[0].event_name || "PGA Main Slate";
        const slateName = "Classic: " + evName + " (925 Hub)";
        const seen = new Set();
        const list = [];
        dfsRows.forEach((r) => {
          const baseName = C.displayName(r.player_name || "");
          const sal = parseFloat(r.salary || 0);
          if (!baseName || !sal || seen.has(C.cmNameKey(baseName))) return;
          seen.add(C.cmNameKey(baseName));
          const dk = dkByKey[C.cmNameKey(baseName)] || {};
          const siteIdMatch = String(r.site_name_id || "").match(/\((\d+)\)$/);
          const draftableId = (siteIdMatch ? siteIdMatch[1] : "") || dk.draftable_id || "";
          const fp = parseFloat(r.proj_points_total || 0) || 60;
          const own = parseFloat(r.proj_ownership || 0) || 0;
          const wave = C.inferWave(r.early_late_wave, r.r1_teetime);
          list.push({
            key: C.cmNameKey(baseName),
            baseName,
            displayName: baseName + " ($" + Math.round(sal) + ")",
            salary: Math.round(sal),
            projectedFP: Math.round(fp * 100) / 100,
            ownership: Math.round(own * 100) / 100,
            madeCut: 0.72,
            stdDev: parseFloat(r.std_dev || 0) || 0,
            teetime: r.r1_teetime || "",
            wave,
            course: "",
            draftableId,
            playerId: dk.player_id || r.dg_id || "",
            siteNameId: r.site_name_id || "",
            minExposure: 0,
            maxExposure: 100,
            locked: false,
            boosted: false,
            excluded: false,
          });
        });
        if (list.length >= 6) {
          slates[slateName] = enrichAndComputeLeverage(list, oadMap, cheatMap);
        }
      }

      // 2) Additional slates from data/fantasy_points.csv (deduplicated per slate+player)
      if (fpRows.length) {
        const bySlate = {};
        fpRows.forEach((r) => {
          const sl = (r["Slate-Tournament"] || r.Tournament || "Default Slate").trim();
          const baseName = C.displayName(r["Player Name"] || r.player_name || "");
          const sal = parseFloat(r.Salary || 0);
          if (!baseName || !sal) return;
          if (!bySlate[sl]) bySlate[sl] = new Map();
          const k = C.cmNameKey(baseName);
          if (bySlate[sl].has(k)) return;
          const fp = parseFloat(r["Fantasy Points"] || 0) || 50;
          const own = parseFloat(r.Ownership || 0) || 0;
          const mc = parseFloat(r["Made Cut"] || r.MC || 0) || 0;
          const teetime = r.Teetime || "";
          bySlate[sl].set(k, {
            key: k,
            baseName,
            displayName: baseName + " ($" + Math.round(sal) + ")",
            salary: Math.round(sal),
            projectedFP: Math.round(fp * 100) / 100,
            ownership: Math.round(own * 100) / 100,
            madeCut: mc > 1 ? mc / 100 : mc,
            stdDev: 0,
            teetime,
            wave: C.inferWave("", teetime),
            course: r.Course || "",
            draftableId: r["Draftable ID"] || "",
            playerId: r["Player ID"] || "",
            siteNameId: r["Draftable ID"] ? (baseName + " (" + r["Draftable ID"] + ")") : "",
            minExposure: 0,
            maxExposure: 100,
            locked: false,
            boosted: false,
            excluded: false,
          });
        });
        Object.keys(bySlate).forEach((sl) => {
          const arr = Array.from(bySlate[sl].values());
          if (arr.length >= 6) {
            slates[sl] = enrichAndComputeLeverage(arr, oadMap, cheatMap);
          }
        });
      }

      // 3) Fallback to Eric's remote pga-slates-data.csv if no local slates or explicitly requested
      if (includeRemoteFallback || Object.keys(slates).length === 0) {
        try {
          const r = await fetch(REMOTE_SLATE_URL + "?v=" + Date.now().toString().slice(0, -5));
          if (r.ok) {
            const remRows = parseCsv(await r.text());
            const bySlate = {};
            remRows.forEach((row) => {
              const sl = "Remote: " + (row["Slate-Tournament"] || row["Slate Type"] || "PGA Slate");
              const baseName = C.displayName(row["Player Name"] || "");
              const sal = parseFloat(row.Salary || 0);
              if (!baseName || !sal) return;
              if (!bySlate[sl]) bySlate[sl] = new Map();
              const k = C.cmNameKey(baseName);
              if (bySlate[sl].has(k)) return;
              const teetime = row.Teetime || "";
              bySlate[sl].set(k, {
                key: k,
                baseName,
                displayName: baseName + " ($" + Math.round(sal) + ")",
                salary: Math.round(sal),
                projectedFP: parseFloat(row["Fantasy Points"] || 0) || 50,
                ownership: parseFloat(row.Ownership || 0) || 0,
                madeCut: parseFloat(row["Made Cut"] || 0) || 0.65,
                stdDev: 0,
                teetime,
                wave: C.inferWave("", teetime),
                course: row.Course || "",
                draftableId: row["Draftable ID"] || "",
                playerId: row["Player ID"] || "",
                siteNameId: row["Draftable ID"] ? (baseName + " (" + row["Draftable ID"] + ")") : "",
                minExposure: 0,
                maxExposure: 100,
                locked: false,
                boosted: false,
                excluded: false,
              });
            });
            Object.keys(bySlate).forEach((sl) => {
              const arr = Array.from(bySlate[sl].values());
              if (arr.length >= 6) slates[sl] = enrichAndComputeLeverage(arr, oadMap, cheatMap);
            });
          }
        } catch (e) {}
      }

      S.slates = slates;
      S.slateNames = Object.keys(slates);
      S.baseProjections = {};
      S.slateNames.forEach((sl) => {
        S.baseProjections[sl] = {};
        slates[sl].forEach((p) => { S.baseProjections[sl][p.displayName] = p.projectedFP; });
      });

      if (!S.selectedSlate || !S.slates[S.selectedSlate]) {
        S.selectedSlate = S.slateNames[0] || "";
      }
      S.initialized = true;
    } finally {
      S.loading = false;
      processPendingHooks();
      render();
    }
  }

  function currentPlayers() {
    return S.slates[S.selectedSlate] || [];
  }

  function filteredPlayers() {
    const all = currentPlayers();
    const q = S.playerSearch.trim().toLowerCase();
    return all.filter((p) => {
      if (S.filterPlayers.size > 0 && !S.filterPlayers.has(p.displayName)) return false;
      if (S.filterTeetimes.size > 0 && !S.filterTeetimes.has(p.teetime || "TBD")) return false;
      if (S.filterCourses.size > 0 && !S.filterCourses.has(p.course || "—")) return false;
      if (q && !p.baseName.toLowerCase().includes(q)) return false;
      return true;
    });
  }

  // ───────────────────────────── Custom Model Integration (Non-Invasive) ─────────────────────────────
  function getHubCustomModelRows() {
    try {
      if (typeof cmRows !== "undefined" && Array.isArray(cmRows) && cmRows.length) return cmRows;
      if (Array.isArray(window.cmRows) && window.cmRows.length) return window.cmRows;
    } catch (e) {}
    return [];
  }

  function applyHubCustomModel() {
    const rows = getHubCustomModelRows();
    if (!rows.length) {
      toast("Run your Custom Model first (Fantasy Golf → Custom Model), then click Use My Custom Model.");
      return false;
    }
    const list = currentPlayers();
    const idx = C.buildSlateNameIndex(list);
    let matched = 0;
    const fieldN = rows.length;
    rows.forEach((r) => {
      const nm = r.name || r.player_name || r.displayName || "";
      const target = C.matchImportNameToSlate(nm, idx);
      if (!target) return;
      const ext = C.extractProjectionFromRow({
        projFtps: r.projFtps,
        rank: r.rank,
        score: r.score,
      }, fieldN);
      if (ext && Number.isFinite(ext.fp)) {
        target.projectedFP = Math.round(ext.fp * 100) / 100;
        Object.assign(target, C.computeVarianceProfile(target, 19.5));
        matched++;
      }
    });
    if (matched > 0) {
      S.projSource = "custom_model";
      S.projSourceLabel = "My Custom Model (" + matched + "/" + list.length + " matched)";
      toast("Loaded Custom Model projections for " + matched + " golfers.");
      render();
      return true;
    }
    toast("No golfer names in Custom Model matched the current slate.");
    return false;
  }

  function resetProjectionsTo925() {
    const base = S.baseProjections[S.selectedSlate] || {};
    currentPlayers().forEach((p) => {
      if (base[p.displayName] != null) {
        p.projectedFP = base[p.displayName];
        Object.assign(p, C.computeVarianceProfile(p, 19.5));
      }
    });
    S.projSource = "925";
    S.projSourceLabel = "925 Model";
    toast("Reset projections to 925 Model.");
    render();
  }

  function handleCsvImport(file) {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      try {
        const text = String(reader.result || "");
        let rows = [];
        if (file.name.toLowerCase().endsWith(".json") || text.trim().startsWith("[") || text.trim().startsWith("{")) {
          const parsed = JSON.parse(text);
          rows = Array.isArray(parsed) ? parsed : (parsed.rows || parsed.players || []);
        } else {
          rows = parseCsv(C.stripCmMetaLines(text));
        }
        const list = currentPlayers();
        const idx = C.buildSlateNameIndex(list);
        let matched = 0;
        rows.forEach((r) => {
          const nm = C.pickRowField(r, ["Player Name", "Player", "Name", "Golfer", "player_name", "name"]);
          const target = C.matchImportNameToSlate(nm, idx);
          if (!target) return;
          const ext = C.extractProjectionFromRow(r, rows.length);
          if (ext && Number.isFinite(ext.fp)) {
            target.projectedFP = Math.round(ext.fp * 100) / 100;
            Object.assign(target, C.computeVarianceProfile(target, 19.5));
            matched++;
          }
        });
        if (matched > 0) {
          S.projSource = "csv";
          S.projSourceLabel = "Imported: " + file.name + " (" + matched + " matched)";
          toast("Imported projections for " + matched + " golfers from " + file.name);
        } else {
          toast("No golfer projections matched from " + file.name);
        }
        render();
      } catch (err) {
        toast("Could not parse file: " + err.message);
      }
    };
    reader.readAsText(file);
  }

  function downloadCsvFile(filename, content) {
    const blob = new Blob([content], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(url); a.remove(); }, 500);
  }

  function downloadCurrentProjections() {
    const lines = ["Player Name,Salary,Projected FP,Floor,Ceiling,Ownership,Leverage,Wave,Draftable ID"];
    currentPlayers().forEach((p) => {
      lines.push([
        '"' + p.baseName.replace(/"/g, '""') + '"',
        p.salary,
        p.projectedFP,
        p.projFloor,
        p.projCeiling,
        p.ownership,
        p.leverage,
        p.wave,
        p.draftableId || "",
      ].join(","));
    });
    downloadCsvFile("925-pga-projections.csv", lines.join("\n"));
  }

  // ───────────────────────────── Optimizer Actions ─────────────────────────────
  function runOptimizer() {
    const pool = filteredPlayers();
    if (pool.filter((p) => !p.excluded).length < 6) {
      toast("Need at least 6 active golfers to generate lineups.");
      return;
    }
    const t0 = performance.now();
    const res = C.generateLineups(pool, {
      numLineups: S.numLineups,
      minSalary: S.minSalary,
      maxSalary: S.maxSalary,
      minTotalOwnership: S.minTotalOwnership,
      maxTotalOwnership: S.maxTotalOwnership,
      globalMaxExposure: S.globalMaxExposure,
      minProjectedFP: S.minProjectedFP,
      minUnique: S.minUnique,
      optMode: S.optMode,
      waveRule: S.waveRule,
      waveCount: S.waveCount,
      weatherBoostPct: S.weatherBoostPct,
      advantagedWave: S.advantagedWave,
      minLeveragePlayers: S.minLeveragePlayers,
      groups: S.groups,
    });
    S.genElapsedMs = Math.round(performance.now() - t0);
    S.generatedLineups = res.lineups;
    S.genLog = res.log;
    toast("Generated " + res.lineups.length + " lineups in " + S.genElapsedMs + " ms.");
    render();
  }

  function runGppTiered() {
    const pool = filteredPlayers();
    const t0 = performance.now();
    const res = C.generateGPPTieredLineups(pool, {
      numLineups: S.gppNumLineups,
      tiers: S.gppTiers,
      leaveMoney: S.gppLeaveMoney,
      minUnique: S.gppMinUnique,
      optMode: S.gppOptMode,
      globalMaxExposure: S.globalMaxExposure,
      maxTotalOwnership: S.maxTotalOwnership,
      waveRule: S.waveRule,
      waveCount: S.waveCount,
      weatherBoostPct: S.weatherBoostPct,
      advantagedWave: S.advantagedWave,
      minLeveragePlayers: S.minLeveragePlayers,
    });
    const ms = Math.round(performance.now() - t0);
    S.gppLineups = res.lineups;
    S.gppLog = res.log;
    toast("Generated " + res.lineups.length + " tiered GPP lineups in " + ms + " ms.");
    render();
  }

  function runVariations() {
    const res = C.generateVariations(S.baseLineup, currentPlayers(), {
      numVariations: S.numVariations,
      numSwaps: S.numSwaps,
      salaryTolerance: S.salaryTolerance,
      maxSalary: S.maxSalary,
      pivotMap: S.pivotMap,
      pivotOnly: S.pivotOnly,
    });
    S.variations = res.variations;
    S.varLog = res.log;
    toast("Generated " + res.variations.length + " lineup variations.");
    render();
  }

  // ───────────────────────────── Leverage & Waves Hooks ─────────────────────────────
  function findPlayerByName(name) {
    const idx = C.buildSlateNameIndex(currentPlayers());
    return C.matchImportNameToSlate(name, idx);
  }

  function lockPlayerByName(name) {
    const p = findPlayerByName(name);
    if (!p) {
      toast(C.displayName(name) + " is not in the currently selected slate.");
      return false;
    }
    p.excluded = false;
    p.locked = true;
    p.minExposure = 100;
    toast("Locked " + p.baseName + " (100% exposure) in Lineup Builder.");
    render();
    return true;
  }

  function boostPlayerByName(name) {
    const p = findPlayerByName(name);
    if (!p) {
      toast(C.displayName(name) + " is not in the currently selected slate.");
      return false;
    }
    p.excluded = false;
    p.boosted = true;
    toast("Boosted " + p.baseName + " (+10% projection weight) in Lineup Builder.");
    render();
    return true;
  }

  function processPendingHooks() {
    const q = window.__pgaLbPendingActions;
    if (!Array.isArray(q) || !q.length) return;
    while (q.length) {
      const act = q.shift();
      if (act.type === "lock" || act.type === "add") lockPlayerByName(act.name);
      else if (act.type === "boost") boostPlayerByName(act.name);
    }
  }

  // Expose compatible global hooks for Hub & Leverage & Waves
  window.renderPgaLineupBuilder = function () {
    if (!S.initialized && !S.loading) loadAllHubData(false);
    else render();
  };
  window.pgaLbAdd = function (name) {
    if (!S.initialized) {
      window.__pgaLbPendingActions = window.__pgaLbPendingActions || [];
      window.__pgaLbPendingActions.push({ type: "lock", name });
      if (!S.loading) loadAllHubData(false);
      return;
    }
    lockPlayerByName(name);
  };
  window.pgaLbLock = window.pgaLbAdd;
  window.pgaLbBoost = function (name) {
    if (!S.initialized) {
      window.__pgaLbPendingActions = window.__pgaLbPendingActions || [];
      window.__pgaLbPendingActions.push({ type: "boost", name });
      if (!S.loading) loadAllHubData(false);
      return;
    }
    boostPlayerByName(name);
  };
  window.pgaLbClear = function () {
    currentPlayers().forEach((p) => { p.locked = false; p.boosted = false; p.excluded = false; p.minExposure = 0; p.maxExposure = 100; });
    S.generatedLineups = [];
    render();
  };
  window.pgaLbAutoFill = runOptimizer;
  window.pgaLbExportCsv = function () {
    if (!S.generatedLineups.length) runOptimizer();
    if (S.generatedLineups.length) downloadCsvFile("dk-pga-lineups-upload.csv", C.buildDkUploadCsv(S.generatedLineups));
  };

  // ───────────────────────────── Rendering Helpers ─────────────────────────────
  function renderExposurePanel(lineups, title) {
    if (!lineups.length) return "";
    const exp = C.computeExposureSummary(lineups, currentPlayers());
    return (
      '<div class="plb-card">' +
        '<div class="plb-card-head">' +
          '<h3 class="plb-card-title">' + esc(title || "Portfolio Exposure vs. Field Ownership") + '</h3>' +
          '<span class="plb-badge plb-badge-teal">' + exp.totalLineups + ' Lineups · ' + (exp.amPct || exp.pmPct ? (exp.amPct + '% AM / ' + exp.pmPct + '% PM') : 'Waves TBD') + '</span>' +
        '</div>' +
        '<div class="plb-kpi-strip">' +
          '<div class="plb-kpi"><div class="plb-kpi-lbl">Avg Salary</div><div class="plb-kpi-val">' + money(exp.avgSalary) + '</div></div>' +
          '<div class="plb-kpi"><div class="plb-kpi-lbl">Avg Proj FP</div><div class="plb-kpi-val">' + num(exp.avgPoints, 1) + '</div></div>' +
          '<div class="plb-kpi"><div class="plb-kpi-lbl">Avg Ceiling</div><div class="plb-kpi-val">' + num(exp.avgCeiling, 1) + '</div></div>' +
          '<div class="plb-kpi"><div class="plb-kpi-lbl">Avg Floor</div><div class="plb-kpi-val">' + num(exp.avgFloor, 1) + '</div></div>' +
          '<div class="plb-kpi"><div class="plb-kpi-lbl">Avg Total Own</div><div class="plb-kpi-val">' + num(exp.avgOwnership, 1) + '%</div></div>' +
        '</div>' +
        '<div class="plb-table-wrap" style="max-height:300px;overflow-y:auto">' +
          '<table class="plb-table"><thead><tr>' +
            '<th>Golfer</th><th class="num">Salary</th><th>Wave</th><th>Var</th>' +
            '<th class="num">Count</th><th class="num">Portfolio %</th><th class="num">Field Own %</th><th class="num">Leverage Δ</th><th class="num">Target</th>' +
          '</tr></thead><tbody>' +
          exp.rows.map((r) => {
            const dCls = r.leverageDelta >= 5 ? "plb-badge-green" : r.leverageDelta <= -5 ? "plb-badge-red" : "plb-badge-teal";
            const vCls = r.varianceTier === "High" ? "plb-badge-amber" : r.varianceTier === "Low" ? "plb-badge-green" : "plb-badge-teal";
            return '<tr>' +
              '<td><strong>' + esc(r.baseName) + '</strong></td>' +
              '<td class="num">' + money(r.salary) + '</td>' +
              '<td>' + (r.wave ? '<span class="plb-badge plb-badge-teal">' + esc(r.wave) + '</span>' : '—') + '</td>' +
              '<td><span class="plb-badge ' + vCls + '">' + esc(r.varianceTier) + '</span></td>' +
              '<td class="num">' + r.count + '</td>' +
              '<td class="num"><strong>' + num(r.exposurePct, 1) + '%</strong></td>' +
              '<td class="num">' + num(r.fieldOwnership, 1) + '%</td>' +
              '<td class="num"><span class="plb-badge ' + dCls + '">' + signed(r.leverageDelta, 1) + '%</span></td>' +
              '<td class="num plb-muted">' + r.minExposure + '–' + r.maxExposure + '%</td>' +
            '</tr>';
          }).join("") +
          '</tbody></table></div>' +
      '</div>'
    );
  }

  function renderLineupsTable(lineups, targetKey, title, elapsedMs) {
    if (!lineups.length) return "";
    const sorted = lineups.slice();
    const sk = S.luSort.key, sd = S.luSort.dir === "asc" ? 1 : -1;
    if (sk !== "idx") {
      sorted.sort((a, b) => ((a[sk] || 0) - (b[sk] || 0)) * sd);
    }
    return (
      '<div class="plb-card">' +
        '<div class="plb-card-head">' +
          '<div>' +
            '<h3 class="plb-card-title">' + esc(title) + ' (' + lineups.length + ')</h3>' +
            '<div class="plb-muted">Click any golfer in a lineup to swap them out (single lineup or all lineups).' + (elapsedMs ? (' · Built in ' + elapsedMs + ' ms') : '') + '</div>' +
          '</div>' +
          '<div style="display:flex;flex-wrap:wrap;gap:6px">' +
            '<button type="button" class="plb-btn plb-btn-primary" data-plb-export-dk="' + targetKey + '">DK Bulk Upload CSV</button>' +
            '<button type="button" class="plb-btn" data-plb-export-ls="' + targetKey + '">Late-Swap CSV</button>' +
            '<button type="button" class="plb-btn" data-plb-export-det="' + targetKey + '">Detailed CSV</button>' +
          '</div>' +
        '</div>' +
        '<div class="plb-table-wrap" style="max-height:440px;overflow-y:auto">' +
          '<table class="plb-table"><thead><tr>' +
            '<th data-plb-lusort="idx">#</th>' +
            '<th>G1</th><th>G2</th><th>G3</th><th>G4</th><th>G5</th><th>G6</th>' +
            '<th class="num" data-plb-lusort="totalSalary">Salary</th>' +
            '<th class="num" data-plb-lusort="totalPoints">Proj FP</th>' +
            '<th class="num" data-plb-lusort="totalCeiling">Ceiling</th>' +
            '<th class="num" data-plb-lusort="totalFloor">Floor</th>' +
            '<th class="num" data-plb-lusort="totalOwnership">Own %</th>' +
            '<th class="num" data-plb-lusort="avgMadeCutPct">Cut %</th>' +
            '<th>Waves</th>' +
          '</tr></thead><tbody>' +
          sorted.map((lu, i) => {
            const origIdx = lineups.indexOf(lu);
            return '<tr>' +
              '<td><strong>' + (i + 1) + '</strong></td>' +
              lu.golfers.map((g, si) =>
                '<td><button type="button" class="plb-slot-btn" data-plb-replace="' + targetKey + ':' + origIdx + ':' + si + '" title="Click to replace ' + esc(g.baseName) + '">' +
                  esc(g.baseName) + ' <span class="plb-muted">' + money(g.salary) + '</span>' +
                '</button></td>'
              ).join("") +
              '<td class="num">' + money(lu.totalSalary) + '</td>' +
              '<td class="num"><strong>' + num(lu.totalPoints, 1) + '</strong></td>' +
              '<td class="num">' + num(lu.totalCeiling, 1) + '</td>' +
              '<td class="num">' + num(lu.totalFloor, 1) + '</td>' +
              '<td class="num">' + num(lu.totalOwnership, 1) + '%</td>' +
              '<td class="num">' + num(lu.avgMadeCutPct, 1) + '%</td>' +
              '<td><span class="plb-badge plb-badge-teal">' + esc(lu.waveSplit) + '</span></td>' +
            '</tr>';
          }).join("") +
          '</tbody></table></div>' +
      '</div>'
    );
  }

  // ───────────────────────────── Tab 0: Optimizer ─────────────────────────────
  function renderOptimizerTab() {
    const all = currentPlayers();
    const pool = filteredPlayers();
    const teetimes = Array.from(new Set(all.map((p) => p.teetime || "TBD"))).sort();
    const courses = Array.from(new Set(all.map((p) => p.course || "—"))).sort();

    // Sort pool
    const pk = S.poolSort.key, pd = S.poolSort.dir === "asc" ? 1 : -1;
    const sortedPool = pool.slice().sort((a, b) => {
      if (pk === "baseName" || pk === "wave" || pk === "varianceTier") {
        return String(a[pk] || "").localeCompare(String(b[pk] || "")) * pd;
      }
      return ((Number(a[pk]) || 0) - (Number(b[pk]) || 0)) * pd;
    });

    const cmCount = getHubCustomModelRows().length;

    return (
      // Projection Source & Slate Bar
      '<div class="plb-source-bar">' +
        '<div style="display:flex;flex-wrap:wrap;align-items:center;gap:8px">' +
          '<label class="plb-label" style="margin:0">Slate:</label>' +
          '<select id="plb-slate-sel" class="plb-select" style="width:auto;min-width:210px">' +
            S.slateNames.map((sl) => '<option value="' + esc(sl) + '"' + (sl === S.selectedSlate ? ' selected' : '') + '>' + esc(sl) + ' (' + S.slates[sl].length + ')</option>').join("") +
          '</select>' +
          '<button type="button" class="plb-btn plb-btn-sm" id="plb-load-remote" title="Fetch fallback slates CSV">Load Remote Slates</button>' +
        '</div>' +
        '<div style="display:flex;flex-wrap:wrap;align-items:center;gap:6px">' +
          '<span class="plb-badge plb-badge-brass">Projections: ' + esc(S.projSourceLabel) + '</span>' +
          '<button type="button" class="plb-btn plb-btn-sm ' + (S.projSource === "custom_model" ? "plb-btn-primary" : "") + '" id="plb-use-cm">Use My Custom Model' + (cmCount ? ' (' + cmCount + ')' : '') + '</button>' +
          '<input type="file" id="plb-csv-inp" accept=".csv,.json,text/csv" class="plb-hidden">' +
          '<button type="button" class="plb-btn plb-btn-sm" id="plb-upload-csv">Upload CSV</button>' +
          '<button type="button" class="plb-btn plb-btn-sm" id="plb-dl-proj">Download Proj</button>' +
          (S.projSource !== "925" ? '<button type="button" class="plb-btn plb-btn-sm" id="plb-reset-proj">Reset 925</button>' : '') +
        '</div>' +
      '</div>' +

      // Optimizer Controls Card
      '<div class="plb-card">' +
        '<div class="plb-card-head">' +
          '<div>' +
            '<h3 class="plb-card-title">Optimizer Settings &amp; Constraints</h3>' +
            (S.weatherSummary ? '<div class="plb-muted">Weather Forecast: ' + esc(S.weatherSummary) + '</div>' : '') +
          '</div>' +
          '<div class="plb-pill-group" role="group" aria-label="Optimization mode">' +
            '<button type="button" class="plb-pill-btn' + (S.optMode === "balanced" ? " active" : "") + '" data-plb-mode="balanced">Balanced (Proj FP)</button>' +
            '<button type="button" class="plb-pill-btn' + (S.optMode === "ceiling" ? " active" : "") + '" data-plb-mode="ceiling">GPP Ceiling</button>' +
            '<button type="button" class="plb-pill-btn' + (S.optMode === "floor" ? " active" : "") + '" data-plb-mode="floor">Cash Floor</button>' +
          '</div>' +
        '</div>' +

        // Row 1: Core Numeric Constraints
        '<div class="plb-grid-4" style="margin-bottom:10px">' +
          '<div class="plb-field"><label class="plb-label"># Lineups <strong>' + S.numLineups + '</strong></label>' +
            '<input type="number" class="plb-input" id="plb-num-lu" min="1" max="500" value="' + S.numLineups + '"></div>' +
          '<div class="plb-field"><label class="plb-label">Global Max Exposure <strong>' + S.globalMaxExposure + '%</strong></label>' +
            '<input type="range" class="plb-range" id="plb-max-exp" min="5" max="100" step="5" value="' + S.globalMaxExposure + '"></div>' +
          '<div class="plb-field"><label class="plb-label">Salary Range <strong>' + money(S.minSalary) + ' – ' + money(S.maxSalary) + '</strong></label>' +
            '<div class="plb-dual-range">' +
              '<input type="number" class="plb-input" id="plb-min-sal" min="30000" max="50000" step="100" value="' + S.minSalary + '" aria-label="Min salary">' +
              '<input type="number" class="plb-input" id="plb-max-sal" min="30000" max="50000" step="100" value="' + S.maxSalary + '" aria-label="Max salary">' +
            '</div></div>' +
          '<div class="plb-field"><label class="plb-label">Total Own % <strong>' + S.minTotalOwnership + '% – ' + S.maxTotalOwnership + '%</strong></label>' +
            '<div class="plb-dual-range">' +
              '<input type="number" class="plb-input" id="plb-min-own" min="0" max="500" step="5" value="' + S.minTotalOwnership + '" aria-label="Min ownership">' +
              '<input type="number" class="plb-input" id="plb-max-own" min="0" max="500" step="5" value="' + S.maxTotalOwnership + '" aria-label="Max ownership">' +
            '</div></div>' +
        '</div>' +

        // Row 2: Uniqueness, Leverage, Waves, Weather Boost
        '<div class="plb-grid-4" style="margin-bottom:12px">' +
          '<div class="plb-field"><label class="plb-label">Min Unique Golfers <strong>' + S.minUnique + '</strong></label>' +
            '<select class="plb-select" id="plb-min-uniq">' +
              [1, 2, 3, 4, 5].map((n) => '<option value="' + n + '"' + (S.minUnique === n ? ' selected' : '') + '>' + n + ' unique golfer' + (n > 1 ? 's' : '') + '</option>').join("") +
            '</select></div>' +
          '<div class="plb-field"><label class="plb-label">Min Leverage Plays (+3pp) <strong>' + S.minLeveragePlayers + '</strong></label>' +
            '<select class="plb-select" id="plb-min-lev">' +
              [0, 1, 2, 3, 4, 5, 6].map((n) => '<option value="' + n + '"' + (S.minLeveragePlayers === n ? ' selected' : '') + '>' + (n === 0 ? 'No minimum' : ('At least ' + n + ' leverage play' + (n > 1 ? 's' : ''))) + '</option>').join("") +
            '</select></div>' +
          '<div class="plb-field"><label class="plb-label">AM/PM Wave Stack</label>' +
            '<div class="plb-dual-range">' +
              '<select class="plb-select" id="plb-wave-rule">' +
                '<option value="none"' + (S.waveRule === "none" ? ' selected' : '') + '>No wave rule</option>' +
                '<option value="same_wave"' + (S.waveRule === "same_wave" ? ' selected' : '') + '>Same Wave (6/6)</option>' +
                '<option value="min_am"' + (S.waveRule === "min_am" ? ' selected' : '') + '>Min AM</option>' +
                '<option value="min_pm"' + (S.waveRule === "min_pm" ? ' selected' : '') + '>Min PM</option>' +
                '<option value="balanced"' + (S.waveRule === "balanced" ? ' selected' : '') + '>Balanced (3/3)</option>' +
              '</select>' +
              '<input type="number" class="plb-input" id="plb-wave-cnt" min="1" max="6" value="' + S.waveCount + '"' + (S.waveRule === "min_am" || S.waveRule === "min_pm" ? '' : ' disabled') + ' aria-label="Wave count">' +
            '</div></div>' +
          '<div class="plb-field"><label class="plb-label">Weather-Edge Boost <strong>+' + S.weatherBoostPct + '%</strong></label>' +
            '<input type="range" class="plb-range" id="plb-wx-boost" min="0" max="15" step="1" value="' + S.weatherBoostPct + '"' + (S.advantagedWave ? '' : ' title="Applied when AM/PM weather forecast favors a wave"') + '></div>' +
        '</div>' +

        // Row 3: Min Proj FP, Tee Time / Course Filter, Groups, Run Button
        '<div class="plb-grid-4" style="align-items:end">' +
          '<div class="plb-field"><label class="plb-label">Min Projected FP <strong>' + S.minProjectedFP + '</strong></label>' +
            '<input type="range" class="plb-range" id="plb-min-fp" min="0" max="120" step="1" value="' + S.minProjectedFP + '"></div>' +
          '<div class="plb-field"><label class="plb-label">Tee Time / Course Filter</label>' +
            '<div class="plb-dual-range">' +
              '<select class="plb-select" id="plb-tee-filter"><option value="">All Tee Times (' + teetimes.length + ')</option>' +
                teetimes.map((t) => '<option value="' + esc(t) + '"' + (S.filterTeetimes.has(t) ? ' selected' : '') + '>' + esc(t) + '</option>').join("") +
              '</select>' +
              '<select class="plb-select" id="plb-crs-filter"><option value="">All Courses</option>' +
                courses.map((c) => '<option value="' + esc(c) + '"' + (S.filterCourses.has(c) ? ' selected' : '') + '>' + esc(c) + '</option>').join("") +
              '</select>' +
            '</div></div>' +
          '<button type="button" class="plb-btn" id="plb-open-groups" style="height:36px">Configure Groups' + (S.groups.length ? ' (' + S.groups.length + ')' : '') + '</button>' +
          '<button type="button" class="plb-btn plb-btn-brass" id="plb-run-opt" style="height:36px;font-size:0.86rem">Run Optimizer</button>' +
        '</div>' +
      '</div>' +

      // Generated Lineups & Exposure (shown above pool once generated so user immediately sees results)
      (S.genLog.length ? '<div class="plb-card" style="padding:10px 14px;color:var(--plb-amber);font-size:0.78rem">' + S.genLog.map(esc).join(" · ") + '</div>' : '') +
      renderLineupsTable(S.generatedLineups, "opt", "Generated Lineups", S.genElapsedMs) +
      renderExposurePanel(S.generatedLineups, "Portfolio Exposure vs. Field Ownership") +

      // Player Pool Card
      '<div class="plb-card">' +
        '<div class="plb-card-head">' +
          '<div>' +
            '<h3 class="plb-card-title">Player Pool (' + sortedPool.length + ' golfers)</h3>' +
            '<div class="plb-muted">L = Lock (100%) · B = Boost (+10%) · X = Exclude. Edit Proj FP or Min/Max Exposure inline.</div>' +
          '</div>' +
          '<div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center">' +
            '<input type="search" class="plb-input" id="plb-pool-search" placeholder="Search golfer…" value="' + esc(S.playerSearch) + '" style="width:190px">' +
            '<button type="button" class="plb-btn plb-btn-sm" id="plb-clear-pool">Reset Locks/Exp</button>' +
          '</div>' +
        '</div>' +
        '<div class="plb-table-wrap" style="max-height:460px;overflow-y:auto">' +
          '<table class="plb-table"><thead><tr>' +
            '<th>Actions</th>' +
            '<th data-plb-psort="baseName">Golfer</th>' +
            '<th class="num" data-plb-psort="salary">Salary</th>' +
            '<th class="num" data-plb-psort="projectedFP">Proj FP</th>' +
            '<th class="num" data-plb-psort="projFloor">Floor</th>' +
            '<th class="num" data-plb-psort="projCeiling">Ceiling</th>' +
            '<th data-plb-psort="varianceTier">Variance</th>' +
            '<th class="num" data-plb-psort="ownership">Own %</th>' +
            '<th class="num" data-plb-psort="leverage">Leverage</th>' +
            '<th class="num" data-plb-psort="madeCut">Cut %</th>' +
            '<th data-plb-psort="wave">Wave / Tee</th>' +
            '<th class="num">Min %</th>' +
            '<th class="num">Max %</th>' +
          '</tr></thead><tbody>' +
          sortedPool.map((p) => {
            const rowCls = p.excluded ? "plb-excluded" : (p.locked ? "plb-locked" : "");
            const vCls = p.varianceTier === "High" ? "plb-badge-amber" : p.varianceTier === "Low" ? "plb-badge-green" : "plb-badge-teal";
            const lCls = p.leverage >= 3 ? "plb-badge-green" : p.leverage <= -5 ? "plb-badge-red" : "plb-badge-teal";
            const cutPct = p.madeCut > 1 ? p.madeCut : p.madeCut * 100;
            return '<tr class="' + rowCls + '">' +
              '<td><div class="plb-act-grp">' +
                '<button type="button" class="plb-ico' + (p.locked ? ' on-lock' : '') + '" data-plb-lock="' + esc(p.displayName) + '" title="Lock (100%)">L</button>' +
                '<button type="button" class="plb-ico' + (p.boosted ? ' on-boost' : '') + '" data-plb-boost="' + esc(p.displayName) + '" title="Boost (+10%)">B</button>' +
                '<button type="button" class="plb-ico' + (p.excluded ? ' on-excl' : '') + '" data-plb-excl="' + esc(p.displayName) + '" title="Exclude">X</button>' +
              '</div></td>' +
              '<td><strong>' + esc(p.baseName) + '</strong></td>' +
              '<td class="num">' + money(p.salary) + '</td>' +
              '<td class="num"><input type="number" step="0.1" class="plb-num-inp" data-plb-fp="' + esc(p.displayName) + '" value="' + p.projectedFP + '"></td>' +
              '<td class="num">' + num(p.projFloor, 1) + '</td>' +
              '<td class="num">' + num(p.projCeiling, 1) + '</td>' +
              '<td><span class="plb-badge ' + vCls + '" title="SD multiplier ' + p.sdMult + 'x · ' + esc(p.varianceNote) + '">' + esc(p.varianceTier) + ' (' + p.sdMult + 'x)</span></td>' +
              '<td class="num">' + num(p.ownership, 1) + '%</td>' +
              '<td class="num"><span class="plb-badge ' + lCls + '">' + signed(p.leverage, 1) + '</span></td>' +
              '<td class="num">' + num(cutPct, 0) + '%</td>' +
              '<td>' + (p.wave ? '<span class="plb-badge plb-badge-teal">' + esc(p.wave) + '</span> ' : '') + '<span class="plb-muted">' + esc(p.teetime || "") + '</span></td>' +
              '<td class="num"><input type="number" min="0" max="100" step="5" class="plb-num-inp" style="width:52px" data-plb-minexp="' + esc(p.displayName) + '" value="' + p.minExposure + '"></td>' +
              '<td class="num"><input type="number" min="0" max="100" step="5" class="plb-num-inp" style="width:52px" data-plb-maxexp="' + esc(p.displayName) + '" value="' + p.maxExposure + '"></td>' +
            '</tr>';
          }).join("") +
          '</tbody></table></div>' +
      '</div>'
    );
  }

  // ───────────────────────────── Tab 1: Custom Variations ─────────────────────────────
  function renderVariationsTab() {
    const all = currentPlayers().filter((p) => !p.excluded);
    const baseSet = new Set(S.baseLineup.map((g) => g.displayName));
    const baseSal = S.baseLineup.reduce((s, g) => s + g.salary, 0);
    const remSal = S.maxSalary - baseSal;
    const q = S.varSearch.trim().toLowerCase();
    const avail = all
      .filter((p) => !baseSet.has(p.displayName) && (!q || p.baseName.toLowerCase().includes(q)))
      .sort((a, b) => {
        if (S.varSort === "projectedFP") return b.projectedFP - a.projectedFP;
        if (S.varSort === "ownership") return b.ownership - a.ownership;
        if (S.varSort === "leverage") return b.leverage - a.leverage;
        return b.salary - a.salary;
      });

    if (S.selectedPivotBase && !baseSet.has(S.selectedPivotBase)) S.selectedPivotBase = "";
    const activePivotBase = S.baseLineup.find((g) => g.displayName === S.selectedPivotBase) || null;
    const pivotSet = activePivotBase ? (S.pivotMap[activePivotBase.displayName] || new Set()) : new Set();

    return (
      '<div class="plb-grid-2">' +
        // Left: Available Golfers
        '<div class="plb-card">' +
          '<div class="plb-card-head">' +
            '<h3 class="plb-card-title">Available Golfers</h3>' +
            '<select id="plb-var-sort" class="plb-select" style="width:auto">' +
              '<option value="salary"' + (S.varSort === "salary" ? ' selected' : '') + '>Sort: Salary</option>' +
              '<option value="projectedFP"' + (S.varSort === "projectedFP" ? ' selected' : '') + '>Sort: Proj FP</option>' +
              '<option value="ownership"' + (S.varSort === "ownership" ? ' selected' : '') + '>Sort: Own %</option>' +
              '<option value="leverage"' + (S.varSort === "leverage" ? ' selected' : '') + '>Sort: Leverage</option>' +
            '</select>' +
          '</div>' +
          '<input type="search" id="plb-var-search" class="plb-input" placeholder="Search golfer to add to base lineup…" value="' + esc(S.varSearch) + '" style="margin-bottom:8px">' +
          '<div class="plb-var-list">' +
            avail.map((p) => {
              const cantFit = S.baseLineup.length >= 6 || p.salary > remSal;
              return '<div class="plb-var-row">' +
                '<div><strong>' + esc(p.baseName) + '</strong> <span class="plb-muted">' + money(p.salary) + ' · ' + num(p.projectedFP, 1) + ' FP · ' + num(p.ownership, 1) + '%</span></div>' +
                '<button type="button" class="plb-btn plb-btn-sm plb-btn-primary" data-plb-add-base="' + esc(p.displayName) + '"' + (cantFit ? ' disabled' : '') + '>+ Add</button>' +
              '</div>';
            }).join("") +
          '</div>' +
        '</div>' +

        // Right: Base Lineup
        '<div class="plb-card">' +
          '<div class="plb-card-head">' +
            '<h3 class="plb-card-title">Base Lineup <span class="plb-badge plb-badge-brass">' + S.baseLineup.length + ' / 6</span></h3>' +
            '<div style="display:flex;gap:6px;flex-wrap:wrap">' +
              '<button type="button" class="plb-btn plb-btn-sm" id="plb-base-top">Load Top Opt</button>' +
              '<button type="button" class="plb-btn plb-btn-sm" id="plb-base-rand">Random 6</button>' +
              '<button type="button" class="plb-btn plb-btn-sm plb-btn-danger" id="plb-base-clear">Clear</button>' +
            '</div>' +
          '</div>' +
          '<div class="plb-kpi-strip">' +
            '<div class="plb-kpi"><div class="plb-kpi-lbl">Used Salary</div><div class="plb-kpi-val">' + money(baseSal) + '</div></div>' +
            '<div class="plb-kpi"><div class="plb-kpi-lbl">Remaining</div><div class="plb-kpi-val">' + money(remSal) + '</div></div>' +
            '<div class="plb-kpi"><div class="plb-kpi-lbl">Proj FP</div><div class="plb-kpi-val">' + num(S.baseLineup.reduce((s, g) => s + g.projectedFP, 0), 1) + '</div></div>' +
          '</div>' +
          '<div class="plb-table-wrap"><table class="plb-table"><thead><tr><th>Slot</th><th>Golfer</th><th class="num">Salary</th><th class="num">Proj FP</th><th></th></tr></thead><tbody>' +
            Array.from({ length: 6 }, (_, i) => {
              const g = S.baseLineup[i];
              if (!g) return '<tr><td>G' + (i + 1) + '</td><td colspan="4" class="plb-muted">Empty slot — add a golfer from the left</td></tr>';
              return '<tr><td><strong>G' + (i + 1) + '</strong></td><td><strong>' + esc(g.baseName) + '</strong></td><td class="num">' + money(g.salary) + '</td><td class="num">' + num(g.projectedFP, 1) + '</td>' +
                '<td class="num"><button type="button" class="plb-btn plb-btn-sm plb-btn-danger" data-plb-rm-base="' + i + '">×</button></td></tr>';
            }).join("") +
          '</tbody></table></div>' +
        '</div>' +
      '</div>' +

      // Swap-Eligible Pivots + Controls
      '<div class="plb-card">' +
        '<div class="plb-card-head">' +
          '<div>' +
            '<h3 class="plb-card-title">Swap-Eligible Pivots</h3>' +
            '<div class="plb-muted">Click any base golfer below to pick exact swap pivots, or leave empty to auto-pivot within salary tolerance.</div>' +
          '</div>' +
          '<label style="display:inline-flex;align-items:center;gap:6px;font-size:0.78rem;font-weight:600">' +
            '<input type="checkbox" id="plb-pivot-only"' + (S.pivotOnly ? ' checked' : '') + '> Restrict to configured pivots when set' +
          '</label>' +
        '</div>' +
        (S.baseLineup.length
          ? '<div class="plb-pivot-cards">' +
              S.baseLineup.map((g) => {
                const cnt = (S.pivotMap[g.displayName] && S.pivotMap[g.displayName].size) || 0;
                const active = S.selectedPivotBase === g.displayName;
                return '<div class="plb-pivot-card' + (active ? ' active' : '') + '" data-plb-sel-pbase="' + esc(g.displayName) + '">' +
                  '<div><strong>' + esc(g.baseName) + '</strong></div>' +
                  '<div class="plb-muted">' + money(g.salary) + ' · ' + cnt + ' pivot' + (cnt === 1 ? '' : 's') + '</div>' +
                '</div>';
              }).join("") +
            '</div>'
          : '<div class="plb-muted" style="margin-bottom:10px">Add 6 golfers to your Base Lineup to configure swap pivots.</div>') +
        (activePivotBase
          ? '<div style="margin-bottom:12px">' +
              '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px">' +
                '<strong style="font-size:0.8rem">Pivots for ' + esc(activePivotBase.baseName) + ' (' + money(activePivotBase.salary) + ')</strong>' +
                '<button type="button" class="plb-btn plb-btn-sm" id="plb-clear-pivots">Clear Pivots</button>' +
              '</div>' +
              '<div class="plb-var-list" style="max-height:180px">' +
                all.filter((p) => !baseSet.has(p.displayName) && Math.abs(p.salary - activePivotBase.salary) <= Math.max(2500, S.salaryTolerance))
                  .map((p) => '<label class="plb-dd-item"><input type="checkbox" data-plb-tog-pivot="' + esc(p.displayName) + '"' + (pivotSet.has(p.displayName) ? ' checked' : '') + '> ' +
                    esc(p.baseName) + ' (' + money(p.salary) + ' · ' + num(p.projectedFP, 1) + ' FP)</label>').join("") +
              '</div>' +
            '</div>'
          : '') +

        '<div class="plb-grid-4" style="align-items:end">' +
          '<div class="plb-field"><label class="plb-label"># Variations</label><input type="number" class="plb-input" id="plb-num-vars" min="1" max="300" value="' + S.numVariations + '"></div>' +
          '<div class="plb-field"><label class="plb-label">Swaps per Variation</label><input type="number" class="plb-input" id="plb-num-swaps" min="1" max="5" value="' + S.numSwaps + '"></div>' +
          '<div class="plb-field"><label class="plb-label">Salary Tolerance ($)</label><input type="number" class="plb-input" id="plb-sal-tol" min="500" max="5000" step="100" value="' + S.salaryTolerance + '"></div>' +
          '<button type="button" class="plb-btn plb-btn-brass" id="plb-run-vars" style="height:36px">Generate Variations</button>' +
        '</div>' +
      '</div>' +

      (S.varLog.length ? '<div class="plb-card" style="padding:10px 14px;color:var(--plb-amber);font-size:0.78rem">' + S.varLog.map(esc).join(" · ") + '</div>' : '') +
      renderLineupsTable(S.variations, "var", "Generated Variations") +
      renderExposurePanel(S.variations, "Variations Exposure Summary")
    );
  }

  // ───────────────────────────── Tab 2: GPP Tiered Builder ─────────────────────────────
  function renderGppTab() {
    return (
      '<div class="plb-card">' +
        '<div class="plb-card-head">' +
          '<div>' +
            '<h3 class="plb-card-title">GPP Tiered Builder</h3>' +
            '<div class="plb-muted">Enforce salary-tier structures (Classic GPP, Chalkiest, or Custom) while leaving salary on the table for uniqueness.</div>' +
          '</div>' +
          '<div style="display:flex;gap:6px;flex-wrap:wrap">' +
            '<button type="button" class="plb-btn plb-btn-sm" id="plb-gpp-classic">Reload Classic</button>' +
            '<button type="button" class="plb-btn plb-btn-sm" id="plb-gpp-chalk">Load Chalk</button>' +
          '</div>' +
        '</div>' +

        '<div class="plb-grid-4" style="margin-bottom:12px">' +
          '<div class="plb-field"><label class="plb-label">Preset Mode</label>' +
            '<select class="plb-select" id="plb-gpp-mode">' +
              '<option value="classic"' + (S.gppMode === "classic" ? ' selected' : '') + '>Classic GPP (Balanced Tiers)</option>' +
              '<option value="chalk"' + (S.gppMode === "chalk" ? ' selected' : '') + '>Chalkiest (Stars &amp; Scrubs)</option>' +
              '<option value="custom"' + (S.gppMode === "custom" ? ' selected' : '') + '>Custom Tiers</option>' +
            '</select></div>' +
          '<div class="plb-field"><label class="plb-label"># Lineups</label><input type="number" class="plb-input" id="plb-gpp-num" min="1" max="200" value="' + S.gppNumLineups + '"></div>' +
          '<div class="plb-field"><label class="plb-label">Leave Money ($)</label><input type="number" class="plb-input" id="plb-gpp-leave" min="0" max="5000" step="100" value="' + S.gppLeaveMoney + '"></div>' +
          '<div class="plb-field"><label class="plb-label">Min Unique / Mode</label>' +
            '<div class="plb-dual-range">' +
              '<select class="plb-select" id="plb-gpp-uniq">' + [1, 2, 3, 4].map((n) => '<option value="' + n + '"' + (S.gppMinUnique === n ? ' selected' : '') + '>' + n + ' uniq</option>').join("") + '</select>' +
              '<select class="plb-select" id="plb-gpp-opt">' +
                '<option value="ceiling"' + (S.gppOptMode === "ceiling" ? ' selected' : '') + '>Ceiling</option>' +
                '<option value="balanced"' + (S.gppOptMode === "balanced" ? ' selected' : '') + '>Proj FP</option>' +
                '<option value="floor"' + (S.gppOptMode === "floor" ? ' selected' : '') + '>Floor</option>' +
              '</select>' +
            '</div></div>' +
        '</div>' +

        '<div style="margin-bottom:10px">' +
          '<div class="plb-label" style="margin-bottom:6px">Salary Tiers (Min Sal / Max Sal / Min Players / Max Players)</div>' +
          S.gppTiers.map((t, i) =>
            '<div class="plb-tier-row">' +
              '<input type="number" class="plb-input" step="100" data-plb-tier="' + i + ':minSal" value="' + t.minSal + '" aria-label="Tier min salary">' +
              '<input type="number" class="plb-input" step="100" data-plb-tier="' + i + ':maxSal" value="' + t.maxSal + '" aria-label="Tier max salary">' +
              '<input type="number" class="plb-input" min="0" max="6" data-plb-tier="' + i + ':minCount" value="' + t.minCount + '" aria-label="Tier min players">' +
              '<input type="number" class="plb-input" min="0" max="6" data-plb-tier="' + i + ':maxCount" value="' + t.maxCount + '" aria-label="Tier max players">' +
              '<button type="button" class="plb-btn plb-btn-sm plb-btn-danger" data-plb-rm-tier="' + i + '">×</button>' +
            '</div>'
          ).join("") +
          '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-top:8px">' +
            '<button type="button" class="plb-btn plb-btn-sm" id="plb-add-tier">+ Add Tier</button>' +
            '<button type="button" class="plb-btn plb-btn-brass" id="plb-run-gpp" style="min-width:210px;height:38px">Generate Tiered GPP Lineups</button>' +
          '</div>' +
        '</div>' +
      '</div>' +

      (S.gppLog.length ? '<div class="plb-card" style="padding:10px 14px;color:var(--plb-amber);font-size:0.78rem">' + S.gppLog.map(esc).join(" · ") + '</div>' : '') +
      renderLineupsTable(S.gppLineups, "gpp", "Generated Tiered GPP Lineups") +
      renderExposurePanel(S.gppLineups, "GPP Tiered Portfolio Exposure")
    );
  }

  // ───────────────────────────── Modals ─────────────────────────────
  function renderModals() {
    const all = currentPlayers();
    // Group Modal
    const groupModal =
      '<div class="plb-modal-bg" id="plb-group-modal">' +
        '<div class="plb-modal">' +
          '<div class="plb-card-head"><h3 class="plb-card-title">Configure Golfer Groups</h3>' +
            '<button type="button" class="plb-btn plb-btn-sm" id="plb-close-groups">Close</button></div>' +
          '<div class="plb-grid-2" style="margin-bottom:10px">' +
            '<div class="plb-field"><label class="plb-label">Condition Golfer (Optional)</label>' +
              '<select class="plb-select" id="plb-grp-cond"><option value="">Always apply (no condition)</option>' +
                all.map((p) => '<option value="' + esc(p.displayName) + '"' + (S.groupModalCond === p.displayName ? ' selected' : '') + '>' + esc(p.baseName) + ' (' + money(p.salary) + ')</option>').join("") +
              '</select></div>' +
            '<div class="plb-field"><label class="plb-label">Rule &amp; Count</label>' +
              '<div class="plb-dual-range">' +
                '<select class="plb-select" id="plb-grp-type"><option value="min">At least (Min)</option><option value="max">At most (Max)</option><option value="exact">Exactly</option></select>' +
                '<input type="number" class="plb-input" id="plb-grp-num" min="0" max="6" value="1">' +
              '</div></div>' +
          '</div>' +
          '<div class="plb-field" style="margin-bottom:10px">' +
            '<div class="plb-label"><span>Select Golfers (' + S.groupModalPlayers.size + ' selected)</span>' +
              '<span><button type="button" class="plb-btn plb-btn-sm" id="plb-grp-all">All</button> <button type="button" class="plb-btn plb-btn-sm" id="plb-grp-none">Clear</button></span></div>' +
            '<div class="plb-var-list" style="max-height:170px">' +
              all.map((p) => '<label class="plb-dd-item"><input type="checkbox" data-plb-grp-p="' + esc(p.displayName) + '"' + (S.groupModalPlayers.has(p.displayName) ? ' checked' : '') + '> ' + esc(p.baseName) + ' (' + money(p.salary) + ')</label>').join("") +
            '</div>' +
          '</div>' +
          '<div class="plb-grid-2" style="align-items:end;margin-bottom:12px">' +
            '<div class="plb-field"><label class="plb-label">Apply to % of Lineups</label><input type="number" class="plb-input" id="plb-grp-pct" min="1" max="100" value="100"></div>' +
            '<button type="button" class="plb-btn plb-btn-primary" id="plb-add-group" style="height:36px">Add Group Rule</button>' +
          '</div>' +
          (S.groups.length
            ? '<div><div class="plb-label" style="margin-bottom:6px">Active Groups</div>' +
                S.groups.map((g, i) =>
                  '<div class="plb-var-row"><div>' +
                    (g.conditionPlayer ? '<em>If ' + esc(C.displayName(g.conditionPlayer)) + ':</em> ' : '') +
                    '<strong>' + esc(g.type.toUpperCase()) + ' ' + g.numPlayers + '</strong> of ' + g.players.length + ' golfers (' + g.percentage + '%)' +
                  '</div><button type="button" class="plb-btn plb-btn-sm plb-btn-danger" data-plb-del-grp="' + i + '">Delete</button></div>'
                ).join("") +
              '</div>'
            : '<div class="plb-muted">No groups configured yet.</div>') +
        '</div>' +
      '</div>';

    // Replace Modal
    let replaceModal = '<div class="plb-modal-bg" id="plb-replace-modal"></div>';
    if (S.replaceCtx) {
      const arr = S.replaceCtx.target === "gpp" ? S.gppLineups : (S.replaceCtx.target === "var" ? S.variations : S.generatedLineups);
      const lu = arr[S.replaceCtx.luIdx];
      const curG = lu && lu.golfers[S.replaceCtx.slotIdx];
      if (lu && curG) {
        const used = new Set(lu.golfers.map((g) => g.displayName));
        const maxReplSal = S.maxSalary - (lu.totalSalary - curG.salary);
        const cands = all.filter((p) => !p.excluded && !used.has(p.displayName) && p.salary <= maxReplSal).sort((a, b) => b.projectedFP - a.projectedFP);
        replaceModal =
          '<div class="plb-modal-bg open" id="plb-replace-modal">' +
            '<div class="plb-modal">' +
              '<div class="plb-card-head"><h3 class="plb-card-title">Replace ' + esc(curG.baseName) + ' (' + money(curG.salary) + ')</h3>' +
                '<button type="button" class="plb-btn plb-btn-sm" id="plb-close-replace">Close</button></div>' +
              '<div class="plb-field" style="margin-bottom:10px"><label class="plb-label">Eligible Replacements (≤ ' + money(maxReplSal) + ')</label>' +
                '<select class="plb-select" id="plb-repl-sel">' +
                  cands.map((p) => '<option value="' + esc(p.displayName) + '">' + esc(p.baseName) + ' — ' + money(p.salary) + ' · ' + num(p.projectedFP, 1) + ' FP · ' + num(p.ownership, 1) + '%</option>').join("") +
                '</select></div>' +
              '<label style="display:flex;align-items:center;gap:6px;font-size:0.8rem;margin-bottom:12px"><input type="checkbox" id="plb-repl-all"> Replace ' + esc(curG.baseName) + ' in all generated lineups (where salary fits)</label>' +
              '<button type="button" class="plb-btn plb-btn-primary" id="plb-apply-replace" style="width:100%">Apply Replacement</button>' +
            '</div>' +
          '</div>';
      }
    }

    return groupModal + replaceModal;
  }

  // ───────────────────────────── Main Render & Event Wiring ─────────────────────────────
  function render() {
    const root = document.getElementById("pga-lb-root");
    if (!root) return;
    root.className = "plb-root" + (S.dark ? " plb-dark" : "");

    if (S.loading) {
      root.innerHTML = '<div class="plb-card" style="text-align:center;padding:36px"><div class="spinner mx-auto mb-3"></div><div class="plb-muted">Loading PGA DFS slate, projections, ownership, weather waves &amp; variance…</div></div>';
      return;
    }

    const tabHtml = S.activeTab === 0 ? renderOptimizerTab() : (S.activeTab === 1 ? renderVariationsTab() : renderGppTab());

    root.innerHTML =
      '<div class="plb-hero">' +
        '<div class="plb-hero-top">' +
          '<div>' +
            '<h2 class="plb-title">PGA DFS Lineup Builder</h2>' +
            '<p class="plb-subtitle">DraftKings $50,000 Cap · 925 Model &amp; Custom Model Ready · Variance Ceiling/Floor · AM/PM Wave Stacks · Leverage &amp; Min-Unique</p>' +
          '</div>' +
          '<div class="plb-hero-actions">' +
            '<button type="button" class="plb-btn plb-btn-ghost plb-btn-sm" id="plb-theme-toggle">' + (S.dark ? 'Light Mode' : 'Dark Mode') + '</button>' +
          '</div>' +
        '</div>' +
        '<div class="plb-subtabs">' +
          '<button type="button" class="plb-tab-btn' + (S.activeTab === 0 ? ' active' : '') + '" data-plb-tab="0">Optimizer</button>' +
          '<button type="button" class="plb-tab-btn' + (S.activeTab === 1 ? ' active' : '') + '" data-plb-tab="1">Custom Variations</button>' +
          '<button type="button" class="plb-tab-btn' + (S.activeTab === 2 ? ' active' : '') + '" data-plb-tab="2">GPP Tiered Builder</button>' +
        '</div>' +
      '</div>' +
      tabHtml +
      renderModals();

    bindEvents(root);
  }

  function bindEvents(root) {
    // Sub-tab switch
    root.querySelectorAll("[data-plb-tab]").forEach((b) => {
      b.addEventListener("click", () => { S.activeTab = Number(b.getAttribute("data-plb-tab")); render(); });
    });
    const themeBtn = root.querySelector("#plb-theme-toggle");
    if (themeBtn) themeBtn.addEventListener("click", () => { S.dark = !S.dark; render(); });

    // Slate & Projections
    const slateSel = root.querySelector("#plb-slate-sel");
    if (slateSel) slateSel.addEventListener("change", (e) => { S.selectedSlate = e.target.value; S.generatedLineups = []; S.baseLineup = []; S.variations = []; S.gppLineups = []; render(); });
    const remBtn = root.querySelector("#plb-load-remote");
    if (remBtn) remBtn.addEventListener("click", () => loadAllHubData(true));
    const useCm = root.querySelector("#plb-use-cm");
    if (useCm) useCm.addEventListener("click", applyHubCustomModel);
    const upBtn = root.querySelector("#plb-upload-csv");
    const csvInp = root.querySelector("#plb-csv-inp");
    if (upBtn && csvInp) {
      upBtn.addEventListener("click", () => csvInp.click());
      csvInp.addEventListener("change", (e) => handleCsvImport(e.target.files[0]));
    }
    const dlProj = root.querySelector("#plb-dl-proj");
    if (dlProj) dlProj.addEventListener("click", downloadCurrentProjections);
    const resetProj = root.querySelector("#plb-reset-proj");
    if (resetProj) resetProj.addEventListener("click", resetProjectionsTo925);

    // Optimizer mode pills
    root.querySelectorAll("[data-plb-mode]").forEach((b) => {
      b.addEventListener("click", () => { S.optMode = b.getAttribute("data-plb-mode"); render(); });
    });

    // Optimizer numeric inputs
    const bindNum = (id, key, min, max, reRender) => {
      const el = root.querySelector(id);
      if (!el) return;
      el.addEventListener("change", (e) => {
        const v = Number(e.target.value);
        if (Number.isFinite(v)) S[key] = Math.max(min, Math.min(max, v));
        if (reRender) render();
      });
    };
    bindNum("#plb-num-lu", "numLineups", 1, 500, true);
    bindNum("#plb-max-exp", "globalMaxExposure", 5, 100, true);
    bindNum("#plb-min-sal", "minSalary", 30000, 50000, true);
    bindNum("#plb-max-sal", "maxSalary", 30000, 50000, true);
    bindNum("#plb-min-own", "minTotalOwnership", 0, 500, true);
    bindNum("#plb-max-own", "maxTotalOwnership", 0, 500, true);
    bindNum("#plb-min-uniq", "minUnique", 1, 5, true);
    bindNum("#plb-min-lev", "minLeveragePlayers", 0, 6, true);
    bindNum("#plb-wave-cnt", "waveCount", 1, 6, false);
    bindNum("#plb-wx-boost", "weatherBoostPct", 0, 15, true);
    bindNum("#plb-min-fp", "minProjectedFP", 0, 120, true);

    const waveSel = root.querySelector("#plb-wave-rule");
    if (waveSel) waveSel.addEventListener("change", (e) => { S.waveRule = e.target.value; render(); });
    const teeSel = root.querySelector("#plb-tee-filter");
    if (teeSel) teeSel.addEventListener("change", (e) => { S.filterTeetimes = e.target.value ? new Set([e.target.value]) : new Set(); render(); });
    const crsSel = root.querySelector("#plb-crs-filter");
    if (crsSel) crsSel.addEventListener("change", (e) => { S.filterCourses = e.target.value ? new Set([e.target.value]) : new Set(); render(); });

    const runBtn = root.querySelector("#plb-run-opt");
    if (runBtn) runBtn.addEventListener("click", runOptimizer);

    // Pool search & actions
    const pSearch = root.querySelector("#plb-pool-search");
    if (pSearch) pSearch.addEventListener("input", (e) => { S.playerSearch = e.target.value; render(); const el = document.getElementById("plb-pool-search"); if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); } });
    const clrPool = root.querySelector("#plb-clear-pool");
    if (clrPool) clrPool.addEventListener("click", window.pgaLbClear);

    const byName = new Map(currentPlayers().map((p) => [p.displayName, p]));
    root.querySelectorAll("[data-plb-lock]").forEach((b) => b.addEventListener("click", () => {
      const p = byName.get(b.getAttribute("data-plb-lock"));
      if (!p) return;
      p.locked = !p.locked;
      if (p.locked) { p.excluded = false; p.minExposure = 100; }
      else if (p.minExposure === 100) p.minExposure = 0;
      render();
    }));
    root.querySelectorAll("[data-plb-boost]").forEach((b) => b.addEventListener("click", () => {
      const p = byName.get(b.getAttribute("data-plb-boost"));
      if (!p) return;
      p.boosted = !p.boosted;
      if (p.boosted) p.excluded = false;
      render();
    }));
    root.querySelectorAll("[data-plb-excl]").forEach((b) => b.addEventListener("click", () => {
      const p = byName.get(b.getAttribute("data-plb-excl"));
      if (!p) return;
      p.excluded = !p.excluded;
      if (p.excluded) { p.locked = false; p.boosted = false; p.minExposure = 0; }
      render();
    }));
    root.querySelectorAll("[data-plb-fp]").forEach((inp) => inp.addEventListener("change", (e) => {
      const p = byName.get(inp.getAttribute("data-plb-fp"));
      const v = parseFloat(e.target.value);
      if (p && Number.isFinite(v) && v >= 0) {
        p.projectedFP = Math.round(v * 100) / 100;
        Object.assign(p, C.computeVarianceProfile(p, 19.5));
      }
    }));
    root.querySelectorAll("[data-plb-minexp]").forEach((inp) => inp.addEventListener("change", (e) => {
      const p = byName.get(inp.getAttribute("data-plb-minexp"));
      const v = Math.max(0, Math.min(100, Number(e.target.value) || 0));
      if (p) { p.minExposure = v; if (v > p.maxExposure) p.maxExposure = v; }
    }));
    root.querySelectorAll("[data-plb-maxexp]").forEach((inp) => inp.addEventListener("change", (e) => {
      const p = byName.get(inp.getAttribute("data-plb-maxexp"));
      const v = Math.max(0, Math.min(100, Number(e.target.value) || 0));
      if (p) { p.maxExposure = v; if (v < p.minExposure) p.minExposure = v; }
    }));

    // Sorting
    root.querySelectorAll("[data-plb-psort]").forEach((th) => th.addEventListener("click", () => {
      const k = th.getAttribute("data-plb-psort");
      if (S.poolSort.key === k) S.poolSort.dir = S.poolSort.dir === "asc" ? "desc" : "asc";
      else { S.poolSort.key = k; S.poolSort.dir = (k === "baseName") ? "asc" : "desc"; }
      render();
    }));
    root.querySelectorAll("[data-plb-lusort]").forEach((th) => th.addEventListener("click", () => {
      const k = th.getAttribute("data-plb-lusort");
      if (S.luSort.key === k) S.luSort.dir = S.luSort.dir === "asc" ? "desc" : "asc";
      else { S.luSort.key = k; S.luSort.dir = "desc"; }
      render();
    }));

    // CSV exports
    const getTargetLineups = (k) => k === "gpp" ? S.gppLineups : (k === "var" ? S.variations : S.generatedLineups);
    root.querySelectorAll("[data-plb-export-dk]").forEach((b) => b.addEventListener("click", () => {
      const k = b.getAttribute("data-plb-export-dk");
      downloadCsvFile("dk-pga-" + k + "-upload.csv", C.buildDkUploadCsv(getTargetLineups(k)));
    }));
    root.querySelectorAll("[data-plb-export-ls]").forEach((b) => b.addEventListener("click", () => {
      const k = b.getAttribute("data-plb-export-ls");
      downloadCsvFile("dk-pga-" + k + "-lateswap.csv", C.buildLateSwapCsv(getTargetLineups(k)));
    }));
    root.querySelectorAll("[data-plb-export-det]").forEach((b) => b.addEventListener("click", () => {
      const k = b.getAttribute("data-plb-export-det");
      downloadCsvFile("925-pga-" + k + "-detailed.csv", C.buildDetailedLineupsCsv(getTargetLineups(k)));
    }));

    // Replace golfer modal
    root.querySelectorAll("[data-plb-replace]").forEach((b) => b.addEventListener("click", () => {
      const [target, luIdx, slotIdx] = b.getAttribute("data-plb-replace").split(":");
      S.replaceCtx = { target, luIdx: Number(luIdx), slotIdx: Number(slotIdx) };
      render();
    }));
    const closeRepl = root.querySelector("#plb-close-replace");
    if (closeRepl) closeRepl.addEventListener("click", () => { S.replaceCtx = null; render(); });
    const applyRepl = root.querySelector("#plb-apply-replace");
    if (applyRepl && S.replaceCtx) applyRepl.addEventListener("click", () => {
      const sel = root.querySelector("#plb-repl-sel");
      const allChk = root.querySelector("#plb-repl-all");
      const repl = sel ? byName.get(sel.value) : null;
      if (!repl) return;
      const arr = getTargetLineups(S.replaceCtx.target);
      const curLu = arr[S.replaceCtx.luIdx];
      const oldName = curLu.golfers[S.replaceCtx.slotIdx].displayName;
      const targets = allChk && allChk.checked ? arr : [curLu];
      let changed = 0;
      targets.forEach((lu, idx) => {
        const si = lu.golfers.findIndex((g) => g.displayName === oldName);
        if (si < 0 || lu.golfers.some((g) => g.displayName === repl.displayName)) return;
        const newSal = lu.totalSalary - lu.golfers[si].salary + repl.salary;
        if (newSal > S.maxSalary) return;
        const nextGolfers = lu.golfers.slice();
        nextGolfers[si] = repl;
        Object.assign(lu, C.scoreLineup(nextGolfers, S));
        changed++;
      });
      S.replaceCtx = null;
      toast("Replaced " + C.displayName(oldName) + " with " + repl.baseName + " in " + changed + " lineup(s).");
      render();
    });

    // Groups Modal
    const openGrp = root.querySelector("#plb-open-groups");
    const grpModal = root.querySelector("#plb-group-modal");
    const closeGrp = root.querySelector("#plb-close-groups");
    if (openGrp && grpModal) openGrp.addEventListener("click", () => grpModal.classList.add("open"));
    if (closeGrp && grpModal) closeGrp.addEventListener("click", () => grpModal.classList.remove("open"));
    const grpCond = root.querySelector("#plb-grp-cond");
    if (grpCond) grpCond.addEventListener("change", (e) => { S.groupModalCond = e.target.value; });
    root.querySelectorAll("[data-plb-grp-p]").forEach((cb) => cb.addEventListener("change", () => {
      const nm = cb.getAttribute("data-plb-grp-p");
      if (cb.checked) S.groupModalPlayers.add(nm); else S.groupModalPlayers.delete(nm);
    }));
    const grpAll = root.querySelector("#plb-grp-all");
    if (grpAll) grpAll.addEventListener("click", () => { S.groupModalPlayers = new Set(currentPlayers().map((p) => p.displayName)); render(); document.getElementById("plb-group-modal").classList.add("open"); });
    const grpNone = root.querySelector("#plb-grp-none");
    if (grpNone) grpNone.addEventListener("click", () => { S.groupModalPlayers = new Set(); render(); document.getElementById("plb-group-modal").classList.add("open"); });
    const addGrp = root.querySelector("#plb-add-group");
    if (addGrp) addGrp.addEventListener("click", () => {
      if (!S.groupModalPlayers.size) { toast("Select at least one golfer for the group."); return; }
      const type = root.querySelector("#plb-grp-type").value;
      const numPlayers = Number(root.querySelector("#plb-grp-num").value) || 0;
      const percentage = Math.max(1, Math.min(100, Number(root.querySelector("#plb-grp-pct").value) || 100));
      S.groups.push({ conditionPlayer: S.groupModalCond || "", type, numPlayers, players: Array.from(S.groupModalPlayers), percentage });
      S.groupModalCond = "";
      S.groupModalPlayers = new Set();
      render();
      document.getElementById("plb-group-modal").classList.add("open");
    });
    root.querySelectorAll("[data-plb-del-grp]").forEach((b) => b.addEventListener("click", () => {
      S.groups.splice(Number(b.getAttribute("data-plb-del-grp")), 1);
      render();
      document.getElementById("plb-group-modal").classList.add("open");
    }));

    // Variations Tab Events
    const vSort = root.querySelector("#plb-var-sort");
    if (vSort) vSort.addEventListener("change", (e) => { S.varSort = e.target.value; render(); });
    const vSearch = root.querySelector("#plb-var-search");
    if (vSearch) vSearch.addEventListener("input", (e) => { S.varSearch = e.target.value; render(); const el = document.getElementById("plb-var-search"); if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); } });
    root.querySelectorAll("[data-plb-add-base]").forEach((b) => b.addEventListener("click", () => {
      const p = byName.get(b.getAttribute("data-plb-add-base"));
      if (p && S.baseLineup.length < 6) { S.baseLineup.push(p); render(); }
    }));
    root.querySelectorAll("[data-plb-rm-base]").forEach((b) => b.addEventListener("click", () => {
      S.baseLineup.splice(Number(b.getAttribute("data-plb-rm-base")), 1);
      render();
    }));
    const bClear = root.querySelector("#plb-base-clear");
    if (bClear) bClear.addEventListener("click", () => { S.baseLineup = []; S.pivotMap = {}; S.selectedPivotBase = ""; render(); });
    const bTop = root.querySelector("#plb-base-top");
    if (bTop) bTop.addEventListener("click", () => {
      if (S.generatedLineups.length) { S.baseLineup = S.generatedLineups[0].golfers.slice(); render(); return; }
      const res = C.generateLineups(currentPlayers(), { numLineups: 1, maxSalary: S.maxSalary, minSalary: 35000 });
      if (res.lineups.length) { S.baseLineup = res.lineups[0].golfers.slice(); render(); }
    });
    const bRand = root.querySelector("#plb-base-rand");
    if (bRand) bRand.addEventListener("click", () => {
      const res = C.generateLineups(currentPlayers(), { numLineups: 1, maxSalary: S.maxSalary, minSalary: 35000, randomness: 0.45 });
      if (res.lineups.length) { S.baseLineup = res.lineups[0].golfers.slice(); render(); }
    });
    root.querySelectorAll("[data-plb-sel-pbase]").forEach((c) => c.addEventListener("click", () => {
      S.selectedPivotBase = c.getAttribute("data-plb-sel-pbase");
      render();
    }));
    const pOnly = root.querySelector("#plb-pivot-only");
    if (pOnly) pOnly.addEventListener("change", (e) => { S.pivotOnly = e.target.checked; });
    root.querySelectorAll("[data-plb-tog-pivot]").forEach((cb) => cb.addEventListener("change", () => {
      if (!S.selectedPivotBase) return;
      if (!S.pivotMap[S.selectedPivotBase]) S.pivotMap[S.selectedPivotBase] = new Set();
      const nm = cb.getAttribute("data-plb-tog-pivot");
      if (cb.checked) S.pivotMap[S.selectedPivotBase].add(nm);
      else S.pivotMap[S.selectedPivotBase].delete(nm);
    }));
    const clrPiv = root.querySelector("#plb-clear-pivots");
    if (clrPiv) clrPiv.addEventListener("click", () => { if (S.selectedPivotBase) delete S.pivotMap[S.selectedPivotBase]; render(); });
    bindNum("#plb-num-vars", "numVariations", 1, 300, false);
    bindNum("#plb-num-swaps", "numSwaps", 1, 5, false);
    bindNum("#plb-sal-tol", "salaryTolerance", 500, 5000, false);
    const runVars = root.querySelector("#plb-run-vars");
    if (runVars) runVars.addEventListener("click", runVariations);

    // GPP Tiered Tab Events
    const gMode = root.querySelector("#plb-gpp-mode");
    if (gMode) gMode.addEventListener("change", (e) => {
      S.gppMode = e.target.value;
      if (S.gppMode === "classic") S.gppTiers = C.CLASSIC_GPP_TIERS.map((t) => ({ ...t }));
      else if (S.gppMode === "chalk") S.gppTiers = C.CHALKIEST_GPP_TIERS.map((t) => ({ ...t }));
      render();
    });
    const gClassic = root.querySelector("#plb-gpp-classic");
    if (gClassic) gClassic.addEventListener("click", () => { S.gppMode = "classic"; S.gppTiers = C.CLASSIC_GPP_TIERS.map((t) => ({ ...t })); render(); });
    const gChalk = root.querySelector("#plb-gpp-chalk");
    if (gChalk) gChalk.addEventListener("click", () => { S.gppMode = "chalk"; S.gppTiers = C.CHALKIEST_GPP_TIERS.map((t) => ({ ...t })); render(); });
    bindNum("#plb-gpp-num", "gppNumLineups", 1, 200, false);
    bindNum("#plb-gpp-leave", "gppLeaveMoney", 0, 5000, false);
    bindNum("#plb-gpp-uniq", "gppMinUnique", 1, 4, false);
    const gOpt = root.querySelector("#plb-gpp-opt");
    if (gOpt) gOpt.addEventListener("change", (e) => { S.gppOptMode = e.target.value; });
    root.querySelectorAll("[data-plb-tier]").forEach((inp) => inp.addEventListener("change", (e) => {
      const [idx, field] = inp.getAttribute("data-plb-tier").split(":");
      S.gppMode = "custom";
      if (S.gppTiers[Number(idx)]) S.gppTiers[Number(idx)][field] = Number(e.target.value) || 0;
    }));
    root.querySelectorAll("[data-plb-rm-tier]").forEach((b) => b.addEventListener("click", () => {
      S.gppTiers.splice(Number(b.getAttribute("data-plb-rm-tier")), 1);
      S.gppMode = "custom";
      render();
    }));
    const addTier = root.querySelector("#plb-add-tier");
    if (addTier) addTier.addEventListener("click", () => {
      S.gppTiers.push({ minSal: 6000, maxSal: 7500, minCount: 0, maxCount: 2 });
      S.gppMode = "custom";
      render();
    });
    const runGpp = root.querySelector("#plb-run-gpp");
    if (runGpp) runGpp.addEventListener("click", runGppTiered);
  }

  // Auto-init immediately when lazy-loaded
  loadAllHubData(false);
})();
