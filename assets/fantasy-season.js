/* NineToFive Fantasy Golf Hub — Season-Long Fantasy Planner UI (lazy-loaded).
 * Strictly isolated from the 5 core Fantasy tabs. Private-club ivory/brass/teal theme.
 */
(function () {
  "use strict";
  if (window.HubFantasySeason) return;

  var STORAGE_KEY = "n25_fantasy_season_v1";
  var DATA_URL = "data/fantasy_season.json";

  var state = {
    mountEl: null,
    data: null,
    plan: null,
    loading: false,
    error: null,
    subTab: "week", // "week" | "season" | "roster"
    search: "",
    tagFilter: "all", // "all" | "Start" | "Save Use" | "Bench" | "Cap Used"
    fieldFilter: "likely", // "likely" (>=40%) | "all"
    sortKey: "weightedPts",
    sortDir: "desc",
    drillGolferIdx: null,
    // Persisted league rules & roster
    presetId: "default_925",
    startersPerWeek: 4,
    usageCap: 3,
    capScope: "segment", // "segment" | "season"
    segmentCount: 3,
    majorsMultiplier: 1.0,
    includePlayoffs: true,
    includeOppositeTeam: false,
    strategy: "ev",
    scoring: null, // overrides or preset copy
    rosterMode: "all", // "all" | "roster"
    rosterKeys: {}, // { golferKey: true }
    usedCounts: {}, // { golferKey: number }
  };

  function getCore() {
    return window.HubFantasySeasonCore;
  }

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtDateShort(iso) {
    if (!iso) return "";
    var parts = String(iso).split("-");
    if (parts.length !== 3) return iso;
    var months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    return (months[parseInt(parts[1], 10) - 1] || parts[1]) + " " + parseInt(parts[2], 10);
  }

  function fmtPts(v) {
    if (v == null || isNaN(v)) return "—";
    return Number(v).toFixed(1) + " pts";
  }

  function fmtPct(v, d) {
    if (v == null || isNaN(v)) return "—";
    return Number(v).toFixed(d == null ? 1 : d) + "%";
  }

  function tierLabel(tier) {
    switch (tier) {
      case "major": return "Major";
      case "players": return "PLAYERS";
      case "signature": return "Signature";
      case "playoff": return "Playoff";
      case "opposite": return "Opposite";
      case "team": return "Team";
      default: return "Full Field";
    }
  }

  function loadPersisted() {
    try {
      var raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return;
      var p = JSON.parse(raw);
      if (!p || typeof p !== "object") return;
      if (typeof p.presetId === "string") state.presetId = p.presetId;
      if (typeof p.startersPerWeek === "number") state.startersPerWeek = p.startersPerWeek;
      if (typeof p.usageCap === "number") state.usageCap = p.usageCap;
      if (p.capScope === "season" || p.capScope === "segment") state.capScope = p.capScope;
      if (typeof p.segmentCount === "number") state.segmentCount = p.segmentCount;
      if (typeof p.majorsMultiplier === "number") state.majorsMultiplier = p.majorsMultiplier;
      if (typeof p.includePlayoffs === "boolean") state.includePlayoffs = p.includePlayoffs;
      if (typeof p.includeOppositeTeam === "boolean") state.includeOppositeTeam = p.includeOppositeTeam;
      if (p.scoring && typeof p.scoring === "object") state.scoring = p.scoring;
      if (p.rosterMode === "roster" || p.rosterMode === "all") state.rosterMode = p.rosterMode;
      if (p.rosterKeys && typeof p.rosterKeys === "object") state.rosterKeys = p.rosterKeys;
      if (p.usedCounts && typeof p.usedCounts === "object") state.usedCounts = p.usedCounts;
    } catch (e) {}
  }

  function savePersisted() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify({
        presetId: state.presetId,
        startersPerWeek: state.startersPerWeek,
        usageCap: state.usageCap,
        capScope: state.capScope,
        segmentCount: state.segmentCount,
        majorsMultiplier: state.majorsMultiplier,
        includePlayoffs: state.includePlayoffs,
        includeOppositeTeam: state.includeOppositeTeam,
      strategy: state.strategy,
        scoring: state.scoring,
        rosterMode: state.rosterMode,
        rosterKeys: state.rosterKeys,
        usedCounts: state.usedCounts,
      }));
    } catch (e) {}
  }

  function applyPreset(presetId) {
    if (!state.data || !state.data.presets) return;
    if (presetId === "custom") {
      state.presetId = "custom";
      savePersisted();
      recompute();
      render();
      return;
    }
    var pr = state.data.presets[presetId];
    if (!pr) return;
    state.presetId = presetId;
    state.startersPerWeek = pr.starters_per_week;
    state.usageCap = pr.usage_cap;
    state.capScope = pr.cap_scope;
    state.segmentCount = pr.segment_count;
    state.majorsMultiplier = pr.majors_multiplier || 1.0;
    state.scoring = Object.assign({}, pr.scoring);
    savePersisted();
    recompute();
    render();
  }

  function injectStyles() {
    if (document.getElementById("fs-styles")) return;
    var st = document.createElement("style");
    st.id = "fs-styles";
    st.textContent = [
      ".fs-preset-bar{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px;background:#FDFBF7;border:1px solid rgba(197,160,89,.35);border-radius:12px;padding:10px 14px;margin-bottom:14px}",
      ".fs-presets{display:flex;flex-wrap:wrap;gap:6px;align-items:center}",
      ".fs-preset-btn{border:1px solid rgba(23,77,77,.2);background:#F6F4EE;color:#174D4D;border-radius:999px;padding:6px 12px;font-size:12px;font-weight:600;cursor:pointer;transition:all .15s}",
      ".fs-preset-btn.active{background:#174D4D;color:#FDFBF7;border-color:#174D4D}",
      ".fs-preset-btn:hover:not(.active){border-color:#C5A059;background:#fff}",
      ".fs-approx{display:inline-block;font-size:10px;font-weight:700;text-transform:uppercase;letter-spacing:.05em;background:rgba(197,160,89,.2);color:#7a5b1e;border:1px solid rgba(197,160,89,.45);border-radius:999px;padding:1px 6px;margin-left:5px;vertical-align:middle}",
      ".fs-lineup-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:10px;margin-bottom:16px}",
      ".fs-starter-card{background:#FDFBF7;border:1px solid rgba(35,115,116,.28);border-top:3px solid #237374;border-radius:12px;padding:12px 14px;box-shadow:0 3px 10px rgba(23,77,77,.06);display:flex;flex-direction:column;gap:6px}",
      ".fs-starter-top{display:flex;align-items:flex-start;justify-content:space-between;gap:8px}",
      ".fs-starter-name{font-family:Fraunces,Georgia,serif;font-size:16px;font-weight:600;color:#174D4D;cursor:pointer;text-decoration:none;border:none;background:none;padding:0;text-align:left}",
      ".fs-starter-name:hover{color:#237374;text-decoration:underline}",
      ".fs-starter-pts{font-size:17px;font-weight:700;color:#174D4D;white-space:nowrap}",
      ".fs-starter-meta{display:flex;flex-wrap:wrap;gap:6px;font-size:11px;color:#4a6363}",
      ".fs-starter-foot{display:flex;align-items:center;justify-content:space-between;gap:8px;padding-top:6px;border-top:1px solid rgba(23,77,77,.08);margin-top:auto}",
      ".fs-tag{display:inline-flex;align-items:center;border-radius:999px;padding:2px 9px;font-size:11px;font-weight:700;letter-spacing:.02em;white-space:nowrap}",
      ".fs-tag.start{background:#e2f3f0;color:#14584f;border:1px solid rgba(35,115,116,.35)}",
      ".fs-tag.save{background:#fbf2dc;color:#855b14;border:1px solid rgba(197,160,89,.5)}",
      ".fs-tag.bench{background:#eff2f2;color:#4a6060;border:1px solid rgba(23,77,77,.16)}",
      ".fs-tag.capped{background:#fbeaea;color:#8a2c2c;border:1px solid rgba(180,60,60,.3)}",
      ".fs-seg-cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px;margin-bottom:14px}",
      ".fs-seg-card{background:#FDFBF7;border:1px solid rgba(197,160,89,.35);border-radius:12px;padding:12px 14px}",
      ".fs-seg-lbl{font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.07em;color:#7a5b1e}",
      ".fs-seg-val{font-family:Fraunces,Georgia,serif;font-size:20px;font-weight:600;color:#174D4D;margin-top:2px}",
      ".fs-chip-list{display:flex;flex-wrap:wrap;gap:5px}",
      ".fs-starter-chip{display:inline-flex;align-items:center;gap:4px;background:#F6F4EE;border:1px solid rgba(23,77,77,.18);border-radius:8px;padding:3px 7px;font-size:11.5px;color:#142828;cursor:pointer}",
      ".fs-starter-chip:hover{border-color:#237374;background:#edf6f5}",
      ".fs-starter-chip b{color:#174D4D}",
      ".fs-stepper{display:inline-flex;align-items:center;gap:4px}",
      ".fs-step-btn{width:22px;height:22px;border-radius:6px;border:1px solid rgba(23,77,77,.25);background:#F6F4EE;color:#174D4D;font-weight:700;font-size:13px;line-height:1;cursor:pointer;display:inline-flex;align-items:center;justify-content:center}",
      ".fs-step-btn:hover{background:#174D4D;color:#FDFBF7}",
      ".fs-rules-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(290px,1fr));gap:14px}",
      ".fs-form-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}",
      ".fs-field{display:flex;flex-direction:column;gap:4px}",
      ".fs-field label{font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.05em;color:#4a6363}",
      ".fs-field input,.fs-field select{border:1px solid rgba(23,77,77,.22);border-radius:8px;padding:6px 8px;font-size:13px;background:#fff;color:#142828;width:100%;box-sizing:border-box}",
      ".fs-warn{background:#fbf2dc;border:1px solid rgba(197,160,89,.55);color:#7a5312;border-radius:10px;padding:10px 14px;font-size:12.5px;margin-bottom:12px}",
      ".fs-modal-hd{background:linear-gradient(135deg,#123f3f,#174D4D);color:#FDFBF7;padding:16px 20px;display:flex;align-items:center;justify-content:space-between;gap:12px;border-bottom:3px solid #C5A059}",
      ".fs-modal-bd{padding:16px 20px;overflow-y:auto}",
      "@media (max-width: 640px){.fs-form-grid{grid-template-columns:1fr}.fs-lineup-grid{grid-template-columns:1fr}}"
    ].join("\n");
    document.head.appendChild(st);
  }

  function recompute() {
    var C = getCore();
    if (!C || !state.data) return;
    if (!state.scoring && state.data.presets && state.data.presets.default_925) {
      state.scoring = Object.assign({}, state.data.presets.default_925.scoring);
    }
    state.plan = C.computeFantasyPlan(state.data, {
      presetId: state.presetId,
      startersPerWeek: state.startersPerWeek,
      usageCap: state.usageCap,
      capScope: state.capScope,
      segmentCount: state.segmentCount,
      majorsMultiplier: state.majorsMultiplier,
      scoring: state.scoring,
      rosterMode: state.rosterMode,
      rosterKeys: state.rosterKeys,
      usedCounts: state.usedCounts,
      includePlayoffs: state.includePlayoffs,
      includeOppositeTeam: state.includeOppositeTeam,
    });
    syncExportPayload();
  }

  function syncExportPayload() {
    if (!state.plan || !state.data) return;
    var p = state.plan;
    var ev = p.currentEvent;
    var pr = (state.data.presets && state.data.presets[state.presetId]) || { name: "Custom League" };
    window.__hubExportPayloads = window.__hubExportPayloads || {};

    var weekRows = p.thisWeekRows
      .slice()
      .sort(function (a, b) { return b.weightedPts - a.weightedPts; })
      .slice(0, 12)
      .map(function (r) {
        return [
          r.golfer.name,
          r.tag,
          r.usesLeft + "/" + r.cap,
          fmtPct(r.playProb * 100, 0),
          r.condPts.toFixed(1),
          r.weightedPts.toFixed(1),
          r.marginalFuturePts > 0 ? r.marginalFuturePts.toFixed(1) : "—",
        ];
      });

    window.__hubExportPayloads["fantasy-week"] = {
      kicker: "NineToFive Season-Long Fantasy · " + pr.name,
      title: (ev ? ev.name : "This Week") + " — Optimal Lineup",
      subtitle: p.config.startersPerWeek + " Starters · Cap " + p.config.usageCap + "/" + (p.config.capScope === "season" ? "Season" : "Seg") + " · Lineup Proj: " + fmtPts(p.thisWeekTotalPts),
      columns: ["Golfer", "Action", "Uses Left", "Play %", "Cond. Pts", "Wtd. Pts", "Marg. Future"],
      rows: weekRows,
      filename: "ninetofive-fantasy-week",
    };

    var seasonRows = p.seasonPlan.slice(0, 14).map(function (s) {
      return [
        fmtDateShort(s.event.start_date),
        s.event.short_name,
        "S" + (s.segId + 1),
        s.starters.map(function (x) { return x.golfer.name.split(" ").slice(-1)[0] + " (" + x.useNum + "/" + x.cap + ")"; }).join(", "),
        s.totalWeightedPts.toFixed(1),
      ];
    });

    window.__hubExportPayloads["fantasy-season"] = {
      kicker: "NineToFive Season-Long Fantasy · " + state.data.meta.season + " Season",
      title: "Optimal Capped Season Planner",
      subtitle: pr.name + " · Total Proj: " + fmtPts(p.totalWeightedPts) + " across " + p.seasonPlan.length + " events",
      columns: ["Date", "Tournament", "Seg", "Optimal Starters", "Lineup Pts"],
      rows: seasonRows,
      filename: "ninetofive-fantasy-season",
    };
  }

  function triggerExport(kind) {
    syncExportPayload();
    if (typeof window.hubOpenExport === "function") {
      window.hubOpenExport(kind);
      return;
    }
    if (typeof window.hubLoadExtras === "function") {
      window.hubLoadExtras();
      var tries = 0;
      var iv = setInterval(function () {
        tries++;
        if (typeof window.hubOpenExport === "function") {
          clearInterval(iv);
          window.hubOpenExport(kind);
        } else if (tries > 30) {
          clearInterval(iv);
        }
      }, 150);
    }
  }

  function varCls(lbl) {
    return lbl === "Low" ? "low" : lbl === "High" ? "high" : "med";
  }
  function fmtCadence(wksOff, streak) {
    var w = Math.max(0, Math.round(Number(wksOff) || 0));
    var s = Math.max(1, Math.round(Number(streak) || 1));
    if (s >= 2 && w <= 2) return s + (s === 2 ? "nd" : s === 3 ? "rd" : "th") + " straight";
    return w + "w off · #" + s;
  }
  function stratLabel(s) {
    return s === "safer" ? "Safer (Floor)" : s === "upside" ? "Upside (Ceiling)" : "Expected Value";
  }
  function tagCls(tag) {
    if (tag === "Start") return "start";
    if (tag === "Save Use") return "save";
    if (tag === "Cap Used") return "capped";
    return "bench";
  }

  function renderHero() {
    var p = state.plan;
    var ev = p.currentEvent;
    var pr = (state.data.presets && state.data.presets[state.presetId]) || { name: "Custom League", approx: false };
    var rosterCount = Object.keys(state.rosterKeys).filter(function (k) { return !!state.rosterKeys[k]; }).length;
    var scopeLbl = p.config.capScope === "season" ? "Full Season" : p.currentSegLabel;

    return (
      '<div class="oad-hero">' +
        '<div class="oad-hero-top">' +
          '<div>' +
            '<div class="oad-kicker">NineToFive Season-Long Fantasy Planner · ' + esc(state.data.meta.season) + " PGA Tour · " + esc(scopeLbl) + "</div>" +
            '<h1 class="oad-title">' + esc(ev ? ev.name : "Season-Long Fantasy") + "</h1>" +
            '<div class="oad-sub">' +
              (ev ? esc(fmtDateShort(ev.start_date)) + " – " + esc(fmtDateShort(ev.end_date)) + " · " + esc(ev.course || "PGA Tour Venue") + " · Preset: <b>" + esc(pr.name) + "</b>" : "") +
            "</div>" +
          "</div>" +
          '<div style="display:flex;gap:8px;flex-wrap:wrap">' +
            '<button type="button" class="oad-btn brass" data-fs-export="' + (state.subTab === "season" ? "fantasy-season" : "fantasy-week") + '">Creator Export</button>' +
          "</div>" +
        "</div>" +
        '<div class="oad-hero-kpis">' +
          '<div class="oad-kpi"><div class="oad-kpi-lbl">This Week Lineup</div><div class="oad-kpi-val">' + fmtPts(p.thisWeekTotalPts) + "</div></div>" +
          '<div class="oad-kpi"><div class="oad-kpi-lbl">Optimal Season Proj</div><div class="oad-kpi-val">' + Math.round(p.totalWeightedPts).toLocaleString("en-US") + " pts</div></div>" +
          '<div class="oad-kpi"><div class="oad-kpi-lbl">Weekly Format</div><div class="oad-kpi-val">' + p.config.startersPerWeek + " Starters · Cap " + p.config.usageCap + "/" + (p.config.capScope === "season" ? "Yr" : "Seg") + "</div></div>" +
          '<div class="oad-kpi"><div class="oad-kpi-lbl">Events Left</div><div class="oad-kpi-val">' + p.activeEventIndices.length + "</div></div>" +
          '<div class="oad-kpi"><div class="oad-kpi-lbl">Golfer Pool</div><div class="oad-kpi-val">' + (p.config.useRosterFilter ? "My Roster (" + rosterCount + ")" : "All " + state.data.golfers.length) + "</div></div>" +
        "</div>" +
      "</div>"
    );
  }

  function renderPresetBar() {
    var presets = state.data.presets || {};
    var order = ["default_925", "yahoo_approx", "pga_tour_approx"];
    var btns = order.map(function (id) {
      var pr = presets[id];
      if (!pr) return "";
      return '<button type="button" class="fs-preset-btn ' + (state.presetId === id ? "active" : "") + '" data-fs-preset="' + id + '">' + esc(pr.short_name || pr.name) + "</button>";
    }).join("") + '<button type="button" class="fs-preset-btn ' + (state.presetId === "custom" ? "active" : "") + '" data-fs-preset="custom">Custom</button>';

    var rosterCount = Object.keys(state.rosterKeys).filter(function (k) { return !!state.rosterKeys[k]; }).length;
    var majNext = state.majorsMultiplier === 1 ? "1×" : state.majorsMultiplier + "×";

    return (
      '<div class="fs-preset-bar">' +
        '<div class="fs-presets"><span style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.06em;color:#7a5b1e;margin-right:4px">League Preset:</span>' + btns + "</div>" +
        '<div class="oad-quick-toggles">' +
          '<button type="button" class="oad-pill-toggle ' + (state.rosterMode === "roster" ? "on" : "") + '" data-fs-toggle="rosterMode">Pool: ' + (state.rosterMode === "roster" ? "My Roster (" + rosterCount + ")" : "All Golfers") + "</button>" +
          '<button type="button" class="oad-pill-toggle ' + (state.majorsMultiplier > 1 ? "on" : "") + '" data-fs-toggle="majorsMultiplier">Majors: ' + majNext + "</button>" +
        "</div>" +
      "</div>"
    );
  }

  function renderSubNav() {
    var rosterCount = Object.keys(state.rosterKeys).filter(function (k) { return !!state.rosterKeys[k]; }).length;
    var usedTotal = Object.keys(state.usedCounts).reduce(function (s, k) { return s + (Number(state.usedCounts[k]) || 0); }, 0);
    return (
      '<div class="oad-subnav">' +
        '<div class="oad-tabs">' +
          '<button type="button" class="oad-tab-btn ' + (state.subTab === "week" ? "active" : "") + '" data-fs-sub="week">This Week Lineup</button>' +
          '<button type="button" class="oad-tab-btn ' + (state.subTab === "season" ? "active" : "") + '" data-fs-sub="season">Season Planner</button>' +
          '<button type="button" class="oad-tab-btn ' + (state.subTab === "roster" ? "active" : "") + '" data-fs-sub="roster">My Roster &amp; Rules' + (rosterCount || usedTotal ? " (" + rosterCount + "R · " + usedTotal + "U)" : "") + "</button>" +
        "</div>" +
      "</div>"
    );
  }

  function thHtml(key, label, isNum, title) {
    var active = state.sortKey === key;
    var arrow = active ? (state.sortDir === "desc" ? " ▼" : " ▲") : "";
    return '<th class="' + (isNum ? "num " : "") + (active ? "sorted" : "") + '" data-fs-sort="' + key + '"' + (title ? ' title="' + esc(title) + '"' : "") + ">" + esc(label) + arrow + "</th>";
  }

  function renderWeekView() {
    var p = state.plan;
    var warnHtml = "";
    if (state.rosterMode === "roster" && p.config.rosterCount === 0) {
      warnHtml = '<div class="fs-warn">Your roster is currently empty — showing all 150 golfers until you add golfers under <b>My Roster &amp; Rules</b> (or click <b>+ Roster</b> on any golfer below).</div>';
    } else if (p.rosterShortfall) {
      warnHtml = '<div class="fs-warn">Your active roster does not have enough remaining golfer uses to fill all ' + p.config.startersPerWeek + ' starter slots across every event in this scope. Add more golfers or switch Pool to <b>All Golfers</b> for waiver/draft targets.</div>';
    }

    var starterCards = p.thisWeekStarters.map(function (r, idx) {
      var g = r.golfer;
      return (
        '<div class="fs-starter-card">' +
          '<div class="fs-starter-top">' +
            '<div>' +
              '<div style="font-size:10.5px;font-weight:700;text-transform:uppercase;letter-spacing:.07em;color:#237374">Starter #' + (idx + 1) + ' · Rank #' + g.rank + "</div>" +
              '<button type="button" class="fs-starter-name" data-fs-drill="' + r.golferIdx + '">' + esc(g.name) + "</button>" +
            "</div>" +
            '<div class="fs-starter-pts">' + r.weightedPts.toFixed(1) + '<span style="font-size:11px;font-weight:500;color:#4a6363"> pts</span></div>' +
          "</div>" +
          '<div class="fs-starter-meta">' +
            '<span>Play: <b>' + fmtPct(r.playProb * 100, 0) + "</b></span>" +
            '<span>· Cond: <b>' + r.condPts.toFixed(1) + "</b></span>" +
            '<span>· 10–90%: <b>' + r.floorPts.toFixed(0) + "–" + r.ceilPts.toFixed(0) + "</b></span>" +
            '<span>· Uses: <b>' + r.usesLeft + "/" + r.cap + "</b></span>" +
            (g.fit != null ? '<span>· Fit: <b>' + g.fit + "</b></span>" : "") +
          "</div>" +
          '<div class="fs-starter-foot">' +
            '<div style="display:flex;gap:5px;align-items:center;flex-wrap:wrap">' +
              '<span class="fs-tag start">Optimal Start</span>' +
              '<span class="oad-var ' + varCls(r.varLabel) + '" title="' + esc(r.varTip) + '">' + esc(r.varLabel) + " · " + esc(fmtCadence(r.wksOff, r.streak)) + "</span>" +
            "</div>" +
            '<div style="display:flex;gap:5px">' +
              '<button type="button" class="oad-btn small" style="white-space:nowrap;flex-shrink:0" data-fs-use-delta="' + esc(g.key) + ':1" title="Log 1 start used">+1 Use</button>' +
            "</div>" +
          "</div>" +
        "</div>"
      );
    }).join("");

    // Filtered rows
    var q = state.search.trim().toLowerCase();
    var rows = p.thisWeekRows.filter(function (r) {
      if (state.fieldFilter === "likely" && r.playProb < 0.40 && !r.inOptimalNow) return false;
      if (state.tagFilter !== "all" && r.tag !== state.tagFilter) return false;
      if (q && r.golfer.name.toLowerCase().indexOf(q) === -1) return false;
      return true;
    });

    var sk = state.sortKey;
    var dir = state.sortDir === "asc" ? 1 : -1;
    rows.sort(function (a, b) {
      if (sk === "name") return dir * a.golfer.name.localeCompare(b.golfer.name);
      var av = sk === "fit" ? (a.golfer.fit || 0) : (a[sk] != null ? a[sk] : 0);
      var bv = sk === "fit" ? (b.golfer.fit || 0) : (b[sk] != null ? b[sk] : 0);
      return dir * (av - bv);
    });

    var trs = rows.slice(0, 120).map(function (r) {
      var g = r.golfer;
      var inRoster = !!state.rosterKeys[g.key];
      var bestSpot = r.bestFutureSpots && r.bestFutureSpots[0]
        ? esc(r.bestFutureSpots[0].shortName) + " (" + r.bestFutureSpots[0].weightedPts.toFixed(1) + ")"
        : "—";
      var pPct = Math.round(r.playProb * 100);
      return (
        "<tr>" +
          '<td><button type="button" class="oad-link" data-fs-drill="' + r.golferIdx + '">' + esc(g.name) + '</button><div class="oad-subtxt">#' + g.rank + " · " + esc(g.reason || "Projected") + (g.hist ? " · " + esc(g.hist) : "") + "</div></td>" +
          '<td><span class="fs-tag ' + tagCls(r.tag) + '">' + esc(r.tag) + "</span></td>" +
          '<td class="num"><b>' + r.usesLeft + "</b>/" + r.cap + "</td>" +
          '<td class="num">' + pPct + "%</td>" +
          '<td class="num">' + r.condPts.toFixed(1) + '<div class="oad-subtxt" title="10th to 90th percentile fantasy points">' + r.floorPts.toFixed(0) + "–" + r.ceilPts.toFixed(0) + "</div></td>" +
          '<td class="num"><b>' + r.weightedPts.toFixed(1) + "</b></td>" +
          '<td><span class="oad-var ' + varCls(r.varLabel) + '" title="' + esc(r.varTip) + '">' + esc(r.varLabel) + '</span><div class="oad-subtxt">' + esc(fmtCadence(r.wksOff, r.streak)) + "</div></td>" +
          '<td class="num">' + (r.marginalFuturePts > 0 ? r.marginalFuturePts.toFixed(1) : "—") + '<div class="oad-subtxt">' + bestSpot + "</div></td>" +
          '<td class="num">' + fmtPct(r.betterProb, 0) + "</td>" +
          '<td class="num">' + (g.fit != null ? g.fit : "—") + "</td>" +
          '<td class="num" style="white-space:nowrap">' +
            '<button type="button" class="oad-btn small" data-fs-use-delta="' + esc(g.key) + ':1" title="Log 1 start used">+1 Use</button> ' +
            '<button type="button" class="oad-btn small ' + (inRoster ? "brass" : "") + '" data-fs-roster-toggle="' + esc(g.key) + '">' + (inRoster ? "On Roster" : "+ Roster") + "</button>" +
          "</td>" +
        "</tr>"
      );
    }).join("");

    return (
      warnHtml +
      '<div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;margin-bottom:8px">' +
        '<div style="font-family:Fraunces,Georgia,serif;font-size:18px;font-weight:600;color:#174D4D">Recommended Starting Lineup (' + p.thisWeekStarters.length + " Starters · " + fmtPts(p.thisWeekTotalPts) + ")</div>" +
        '<div class="oad-subtxt">Globally optimized under your ' + p.config.usageCap + "-start " + (p.config.capScope === "season" ? "season" : "segment") + " cap</div>" +
      "</div>" +
      '<div class="fs-lineup-grid">' + starterCards + "</div>" +
      '<div class="oad-controls">' +
        '<input id="fs-search" type="search" class="oad-input" placeholder="Search golfer…" value="' + esc(state.search) + '">' +
        '<select id="fs-tag-filter" class="oad-select">' +
          '<option value="all"' + (state.tagFilter === "all" ? " selected" : "") + ">All Actions</option>" +
          '<option value="Start"' + (state.tagFilter === "Start" ? " selected" : "") + ">Start</option>" +
          '<option value="Save Use"' + (state.tagFilter === "Save Use" ? " selected" : "") + ">Save Use</option>" +
          '<option value="Bench"' + (state.tagFilter === "Bench" ? " selected" : "") + ">Bench</option>" +
          '<option value="Cap Used"' + (state.tagFilter === "Cap Used" ? " selected" : "") + ">Cap Used</option>" +
        "</select>" +
        '<select id="fs-field-filter" class="oad-select">' +
          '<option value="likely"' + (state.fieldFilter === "likely" ? " selected" : "") + ">Likely in Field (≥40%)</option>" +
          '<option value="all"' + (state.fieldFilter === "all" ? " selected" : "") + ">All Golfers</option>" +
        "</select>" +
        '<div class="oad-strat-group" role="group" aria-label="Fantasy strategy">' +
          '<button type="button" class="oad-strat-btn ' + (state.strategy === "ev" ? "active" : "") + '" data-fs-strategy="ev" title="Optimize for Expected Fantasy Points (default)">Expected Value</button>' +
          '<button type="button" class="oad-strat-btn ' + (state.strategy === "safer" ? "active" : "") + '" data-fs-strategy="safer" title="Weight 10th-percentile floor & penalize high variance">Safer</button>' +
          '<button type="button" class="oad-strat-btn ' + (state.strategy === "upside" ? "active" : "") + '" data-fs-strategy="upside" title="Weight 90th-percentile ceiling for upside">Upside</button>' +
        "</div>" +
        '<span class="oad-subtxt" style="margin-left:auto">Showing ' + rows.length + " golfers · Click any name for schedule &amp; per-round stats</span>" +
      "</div>" +
      '<div class="oad-card"><div class="oad-table-wrap"><table class="oad-table"><thead><tr>' +
        thHtml("name", "Golfer", false) +
        "<th>Action</th>" +
        thHtml("usesLeft", "Uses Left", true, "Remaining starts in active cap scope") +
        thHtml("playProb", "Play %", true, "Projected likelihood of playing this week") +
        thHtml("condPts", "Cond. / 10–90%", true, "Expected fantasy points if golfer plays, with 10th–90th percentile range") +
        thHtml("weightedPts", "Wtd. Pts", true, "Play-weighted expected fantasy points") +
        thHtml("varMult", "Variance", false, "Outcome volatility from weeks off, consecutive-start rhythm, and golfer round SD (hover badge)") +
        thHtml("marginalFuturePts", "Marg. Future", true, "Value of the R-th best future event in this scope (opportunity cost of burning a start now)") +
        thHtml("betterProb", "Better Future %", true, "Probability that at least R better future spots materialize in this scope") +
        thHtml("fit", "Fit", true, "925 Course Fit score") +
        '<th class="num">Manage</th>' +
      "</tr></thead><tbody>" + (trs || '<tr><td colspan="11" style="text-align:center;padding:24px;color:#5f7474">No golfers match your current filters.</td></tr>') + "</tbody></table></div></div>"
    );
  }

  function renderSeasonView() {
    var p = state.plan;
    var segCards = p.segments.map(function (s) {
      return (
        '<div class="fs-seg-card">' +
          '<div class="fs-seg-lbl">' + esc(s.label) + "</div>" +
          '<div class="fs-seg-val">' + Math.round(s.totalWeightedPts).toLocaleString("en-US") + " pts</div>" +
          '<div class="oad-subtxt">' + s.eventIndices.length + " events · Cap " + p.config.usageCap + "/golfer</div>" +
        "</div>"
      );
    }).join("");

    var rows = p.seasonPlan.map(function (item, idx) {
      var ev = item.event;
      var chips = item.starters.map(function (st) {
        return (
          '<button type="button" class="fs-starter-chip" data-fs-drill="' + st.golferIdx + '">' +
            "<b>" + esc(st.golfer.name) + "</b> " +
            '<span>' + st.weightedPts.toFixed(1) + "</span>" +
            '<span style="color:#7a5b1e;font-weight:700">(' + st.useNum + "/" + st.cap + ")</span>" +
          "</button>"
        );
      }).join("");
      return (
        "<tr" + (ev.is_major ? ' style="background:#fbf8ef"' : "") + ">" +
          '<td class="num">' + (idx + 1) + "</td>" +
          '<td style="white-space:nowrap">' + esc(fmtDateShort(ev.start_date)) + "</td>" +
          '<td><b>' + esc(ev.short_name) + '</b><div class="oad-subtxt">Seg ' + (item.segId + 1) + " · " + esc(tierLabel(ev.tier)) + (ev.is_major && p.config.majorsMultiplier > 1 ? " · " + p.config.majorsMultiplier + "×" : "") + "</div></td>" +
          '<td><div class="fs-chip-list">' + (chips || '<span class="oad-subtxt">No eligible starters</span>') + "</div></td>" +
          '<td class="num"><b>' + item.totalWeightedPts.toFixed(1) + "</b></td>" +
        "</tr>"
      );
    }).join("");

    return (
      '<div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px;margin-bottom:12px">' +
        '<div>' +
          '<div style="font-family:Fraunces,Georgia,serif;font-size:19px;font-weight:600;color:#174D4D">Optimal Capped Season Path: ' + Math.round(p.totalWeightedPts).toLocaleString("en-US") + " pts</div>" +
          '<div class="oad-subtxt">Exact min-cost flow assignment filling ' + p.config.startersPerWeek + " starters/week while respecting your " + p.config.usageCap + "-start " + (p.config.capScope === "season" ? "season" : "segment") + " cap and logged uses.</div>" +
        "</div>" +
        '<button type="button" class="oad-btn small brass" data-fs-export="fantasy-season">Export Season Plan</button>' +
      "</div>" +
      '<div class="fs-seg-cards">' + segCards + "</div>" +
      '<div class="oad-card"><div class="oad-table-wrap"><table class="oad-table"><thead><tr>' +
        '<th class="num">#</th><th>Date</th><th>Tournament</th><th>Recommended Starters (Pts · Use #)</th><th class="num">Lineup Pts</th>' +
      "</tr></thead><tbody>" + rows + "</tbody></table></div></div>"
    );
  }

  function renderRosterAndRulesView() {
    var golfers = state.data.golfers;
    var rosterList = golfers.filter(function (g) { return !!state.rosterKeys[g.key]; });
    var usedOnly = golfers.filter(function (g) { return !state.rosterKeys[g.key] && (Number(state.usedCounts[g.key]) || 0) > 0; });
    var managed = rosterList.concat(usedOnly);

    var optsHtml = '<option value="">Select golfer to add to roster…</option>' +
      golfers.map(function (g) {
        return '<option value="' + esc(g.key) + '">#' + g.rank + " " + esc(g.name) + "</option>";
      }).join("");

    var managedRows = managed.map(function (g) {
      var u = Math.max(0, Math.floor(Number(state.usedCounts[g.key]) || 0));
      var left = Math.max(0, state.usageCap - u);
      var onR = !!state.rosterKeys[g.key];
      return (
        "<tr>" +
          '<td><b>' + esc(g.name) + '</b><div class="oad-subtxt">#' + g.rank + (onR ? " · On Roster" : " · Used (Off Roster)") + "</div></td>" +
          '<td class="num">' +
            '<div class="fs-stepper">' +
              '<button type="button" class="fs-step-btn" data-fs-use-delta="' + esc(g.key) + ':-1">−</button>' +
              '<span style="min-width:34px;text-align:center;font-weight:700">' + u + "/" + state.usageCap + "</span>" +
              '<button type="button" class="fs-step-btn" data-fs-use-delta="' + esc(g.key) + ':1">+</button>' +
            "</div>" +
          "</td>" +
          '<td class="num"><b>' + left + "</b> left</td>" +
          '<td class="num">' +
            (onR ? '<button type="button" class="oad-btn small" data-fs-roster-toggle="' + esc(g.key) + '">Remove</button>' : '<button type="button" class="oad-btn small" data-fs-roster-toggle="' + esc(g.key) + '">+ Roster</button>') +
          "</td>" +
        "</tr>"
      );
    }).join("");

    var sc = state.scoring || {};
    var scoreFields = [
      ["eagle", "Eagle+"],
      ["birdie", "Birdie"],
      ["par", "Par"],
      ["bogey", "Bogey"],
      ["double_bogey", "Double Bogey+"],
      ["made_cut", "Made Cut"],
      ["bogey_free_round", "Bogey-Free Rd"],
      ["birdie_streak_3", "3-Birdie Streak"],
      ["win", "Win (1st)"],
      ["top2_5", "2nd–5th"],
      ["top6_10", "6th–10th"],
      ["top11_20", "11th–20th"],
      ["top21_cut", "21st–Cut"],
    ];
    var scoreInputs = scoreFields.map(function (f) {
      return (
        '<div class="fs-field">' +
          '<label for="fs-sc-' + f[0] + '">' + esc(f[1]) + "</label>" +
          '<input id="fs-sc-' + f[0] + '" type="number" step="0.5" data-fs-score="' + f[0] + '" value="' + esc(sc[f[0]] != null ? sc[f[0]] : 0) + '">' +
        "</div>"
      );
    }).join("");

    return (
      '<div class="fs-rules-grid">' +
        '<div class="oad-card" style="padding:16px">' +
          '<div style="font-family:Fraunces,Georgia,serif;font-size:18px;font-weight:600;color:#174D4D;margin-bottom:6px">My Roster &amp; Starts Used</div>' +
          '<div class="oad-subtxt" style="margin-bottom:10px">Saved in your browser. Log starts already used in your current ' + (state.capScope === "season" ? "season" : "segment") + " and optionally restrict recommendations to your roster.</div>" +
          '<div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px">' +
            '<select id="fs-add-roster-select" class="oad-select" style="flex:1;min-width:170px">' + optsHtml + "</select>" +
            '<button type="button" class="oad-btn small" id="fs-add-roster-btn">+ Add</button>' +
          "</div>" +
          '<div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:12px">' +
            '<button type="button" class="oad-btn small" id="fs-load-sample-roster">Load Sample 8-Man Roster</button>' +
            '<button type="button" class="oad-btn small" id="fs-clear-uses">Reset Uses</button>' +
            '<button type="button" class="oad-btn small" id="fs-clear-roster">Clear Roster</button>' +
          "</div>" +
          '<div class="oad-table-wrap"><table class="oad-table" style="min-width:320px"><thead><tr><th>Golfer</th><th class="num">Used</th><th class="num">Left</th><th class="num">Roster</th></tr></thead><tbody>' +
            (managedRows || '<tr><td colspan="4" style="text-align:center;padding:18px;color:#5f7474">No roster golfers or used starts logged yet.</td></tr>') +
          "</tbody></table></div>" +
        "</div>" +
        '<div class="oad-card" style="padding:16px">' +
          '<div style="font-family:Fraunces,Georgia,serif;font-size:18px;font-weight:600;color:#174D4D;margin-bottom:6px">League Format &amp; Scoring Table</div>' +
          '<div class="oad-subtxt" style="margin-bottom:10px">Yahoo Fantasy Golf and PGA Tour Fantasy presets are documented approximations; edit any rule below for Custom scoring.</div>' +
          '<div class="fs-form-grid" style="margin-bottom:12px">' +
            '<div class="fs-field"><label for="fs-cfg-starters">Starters / Week</label><input id="fs-cfg-starters" type="number" min="1" max="10" value="' + state.startersPerWeek + '"></div>' +
            '<div class="fs-field"><label for="fs-cfg-cap">Usage Cap / Golfer</label><input id="fs-cfg-cap" type="number" min="1" max="20" value="' + state.usageCap + '"></div>' +
            '<div class="fs-field"><label for="fs-cfg-scope">Cap Scope</label><select id="fs-cfg-scope"><option value="segment"' + (state.capScope === "segment" ? " selected" : "") + '>Per Segment</option><option value="season"' + (state.capScope === "season" ? " selected" : "") + '>Full Season</option></select></div>' +
            '<div class="fs-field"><label for="fs-cfg-segs">Segments (if Per Segment)</label><select id="fs-cfg-segs"><option value="2"' + (state.segmentCount === 2 ? " selected" : "") + '>2 Segments</option><option value="3"' + (state.segmentCount === 3 ? " selected" : "") + '>3 Segments</option><option value="4"' + (state.segmentCount === 4 ? " selected" : "") + '>4 Segments</option></select></div>' +
            '<div class="fs-field"><label for="fs-cfg-majors">Majors Multiplier</label><select id="fs-cfg-majors"><option value="1"' + (state.majorsMultiplier === 1 ? " selected" : "") + '>1.0× (Standard)</option><option value="1.5"' + (state.majorsMultiplier === 1.5 ? " selected" : "") + '>1.5×</option><option value="2"' + (state.majorsMultiplier === 2 ? " selected" : "") + '>2.0× (Double)</option></select></div>' +
            '<div class="fs-field"><label>Schedule Filters</label><div style="display:flex;gap:10px;padding-top:6px;font-size:12px"><label style="text-transform:none;font-weight:500"><input type="checkbox" id="fs-cfg-playoffs"' + (state.includePlayoffs ? " checked" : "") + '> Playoffs</label><label style="text-transform:none;font-weight:500"><input type="checkbox" id="fs-cfg-opp"' + (state.includeOppositeTeam ? " checked" : "") + '> Opp/Team</label></div></div>' +
          "</div>" +
          '<div style="font-size:11.5px;font-weight:700;text-transform:uppercase;letter-spacing:.06em;color:#7a5b1e;margin-bottom:8px">Fantasy Points Weights</div>' +
          '<div class="fs-form-grid">' + scoreInputs + "</div>" +
        "</div>" +
      "</div>"
    );
  }

  function renderDrillModal() {
    if (state.drillGolferIdx == null || !state.data || !state.plan) return "";
    var gIdx = state.drillGolferIdx;
    var g = state.data.golfers[gIdx];
    if (!g) return "";
    var p = state.plan;
    var rp = g.rp || [0, 0, 0, 0, 0, 0, 0];
    var row = p.thisWeekRows.find(function (r) { return r.golferIdx === gIdx; });

    var schedRows = p.activeEventIndices.map(function (ei) {
      var ev = state.data.events[ei];
      var pp = (g.p[ei] || 0) / 1000.0;
      var cp = p.condMat[gIdx][ei];
      var wp = p.wtdMat[gIdx][ei];
      var startsHere = (p.startersByEvent[ei] || []).indexOf(gIdx) !== -1;
      var seg = p.evToSeg[ei] || 0;
      var vmEv = (g.vm && g.vm[ei] != null) ? (g.vm[ei] / 100.0) : 1.0;
      var vLblEv = vmEv <= 0.965 ? "Low" : vmEv >= 1.045 ? "High" : "Med";
      var wkEv = (g.wk && g.wk[ei] != null) ? g.wk[ei] : 0;
      var stEv = (g.st && g.st[ei] != null) ? g.st[ei] : 1;
      var flEv = (g.fl && g.fl[ei] != null) ? (g.fl[ei] / 10.0) : cp * 0.65;
      var ceEv = (g.ce && g.ce[ei] != null) ? (g.ce[ei] / 10.0) : cp * 1.45;
      return (
        "<tr" + (startsHere ? ' style="background:#e9f6f3"' : "") + ">" +
          '<td style="white-space:nowrap">' + esc(fmtDateShort(ev.start_date)) + "</td>" +
          '<td><b>' + esc(ev.short_name) + "</b>" + (startsHere ? ' <span class="fs-tag start" style="margin-left:4px">START</span>' : "") + "</td>" +
          "<td>Seg " + (seg + 1) + " · " + esc(tierLabel(ev.tier)) + "</td>" +
          '<td class="num">' + Math.round(pp * 100) + "%</td>" +
          '<td><span class="oad-var ' + varCls(vLblEv) + '" title="' + vmEv.toFixed(2) + 'x SD · ' + esc(fmtCadence(wkEv, stEv)) + '">' + esc(vLblEv) + '</span><div class="oad-subtxt">' + esc(fmtCadence(wkEv, stEv)) + "</div></td>" +
          '<td class="num">' + cp.toFixed(1) + '<div class="oad-subtxt">' + flEv.toFixed(0) + "–" + ceEv.toFixed(0) + "</div></td>" +
          '<td class="num"><b>' + wp.toFixed(1) + "</b></td>" +
        "</tr>"
      );
    }).join("");

    return (
      '<div class="oad-modal-bg" data-fs-close-modal="1">' +
        '<div class="oad-modal" onclick="event.stopPropagation()">' +
          '<div class="fs-modal-hd">' +
            '<div><div style="font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:#DFC487">Golfer Fantasy Profile</div>' +
            '<div style="font-family:Fraunces,Georgia,serif;font-size:21px;font-weight:600">' + esc(g.name) + ' <span style="font-size:13px;font-weight:400;color:#cfe2e1">#' + g.rank + " · SG " + (g.sg >= 0 ? "+" : "") + g.sg.toFixed(2) + "</span></div></div>" +
            '<button type="button" class="oad-btn small" data-fs-close-modal="1" style="background:rgba(255,255,255,.15);color:#fff;border-color:rgba(255,255,255,.3)">Close</button>' +
          "</div>" +
          '<div class="fs-modal-bd">' +
            '<div style="display:flex;flex-wrap:wrap;gap:8px;margin-bottom:12px">' +
              (row ? '<span class="fs-tag ' + tagCls(row.tag) + '">This Week: ' + esc(row.tag) + "</span>" : "") +
              '<span class="oad-chip">Birdies/Rd: <b>' + rp[1].toFixed(2) + "</b></span>" +
              '<span class="oad-chip">Eagles/Rd: <b>' + rp[0].toFixed(2) + "</b></span>" +
              '<span class="oad-chip">Bogeys/Rd: <b>' + (rp[3] + rp[4]).toFixed(2) + "</b></span>" +
              '<span class="oad-chip">Bogey-Free Rd: <b>' + fmtPct(rp[5] * 100, 1) + "</b></span>" +
              '<span class="oad-chip">3-Birdie Streak/Rd: <b>' + rp[6].toFixed(2) + "</b></span>" +
              (row ? '<span class="oad-var ' + varCls(row.varLabel) + '" title="' + esc(row.varTip) + '">' + esc(row.varLabel) + " Variance (" + row.varMult.toFixed(2) + "× SD)</span>" : "") +
              (row ? '<span class="oad-chip">10th–90th: <b>' + row.floorPts.toFixed(1) + " – " + row.ceilPts.toFixed(1) + " pts</b></span>" : "") +
              '<span class="oad-chip">Last Start: <b>' + (g.last_start ? esc(fmtDateShort(g.last_start)) + (g.last_event ? " · " + esc(g.last_event) : "") : "Off-season") + "</b></span>" +
              (g.vol_sd ? '<span class="oad-chip">Round SG SD: <b>' + Number(g.vol_sd).toFixed(2) + "</b></span>" : "") +
            "</div>" +
            '<div class="oad-card"><div class="oad-table-wrap"><table class="oad-table" style="min-width:560px"><thead><tr>' +
              '<th>Date</th><th>Tournament</th><th>Segment / Tier</th><th class="num">Play %</th><th>Variance</th><th class="num">Cond. / 10–90%</th><th class="num">Wtd. Pts</th>' +
            "</tr></thead><tbody>" + schedRows + "</tbody></table></div></div>" +
          "</div>" +
        "</div>" +
      "</div>"
    );
  }

  function render() {
    var el = state.mountEl;
    if (!el) return;
    if (state.loading) {
      el.innerHTML = '<div class="oad-msg">Loading Season-Long Fantasy Golf planner…</div>';
      return;
    }
    if (state.error) {
      el.innerHTML = '<div class="oad-msg">Season-Long Fantasy data is not available yet (' + esc(state.error) + ").</div>";
      return;
    }
    if (!state.plan) return;

    var content = state.subTab === "season"
      ? renderSeasonView()
      : state.subTab === "roster"
      ? renderRosterAndRulesView()
      : renderWeekView();

    el.innerHTML = renderHero() + renderPresetBar() + renderSubNav() + content + renderDrillModal();
    bindDom(el);
  }

  function bindDom(root) {
    var searchEl = root.querySelector("#fs-search");
    if (searchEl) {
      searchEl.addEventListener("input", function (e) {
        state.search = e.target.value;
        var pos = e.target.selectionStart;
        render();
        var next = document.getElementById("fs-search");
        if (next) { next.focus(); try { next.setSelectionRange(pos, pos); } catch (err) {} }
      });
    }
    var tagSel = root.querySelector("#fs-tag-filter");
    if (tagSel) tagSel.addEventListener("change", function (e) { state.tagFilter = e.target.value; render(); });
    var fieldSel = root.querySelector("#fs-field-filter");
    if (fieldSel) fieldSel.addEventListener("change", function (e) { state.fieldFilter = e.target.value; render(); });

    var addRBtn = root.querySelector("#fs-add-roster-btn");
    if (addRBtn) {
      addRBtn.addEventListener("click", function () {
        var sel = document.getElementById("fs-add-roster-select");
        if (!sel || !sel.value) return;
        state.rosterKeys[sel.value] = true;
        savePersisted();
        recompute();
        render();
      });
    }
    var sampleBtn = root.querySelector("#fs-load-sample-roster");
    if (sampleBtn) {
      sampleBtn.addEventListener("click", function () {
        state.rosterKeys = {};
        state.data.golfers.slice(0, 8).forEach(function (g) { state.rosterKeys[g.key] = true; });
        state.rosterMode = "roster";
        savePersisted();
        recompute();
        render();
      });
    }
    var clearUses = root.querySelector("#fs-clear-uses");
    if (clearUses) {
      clearUses.addEventListener("click", function () {
        state.usedCounts = {};
        savePersisted();
        recompute();
        render();
      });
    }
    var clearRoster = root.querySelector("#fs-clear-roster");
    if (clearRoster) {
      clearRoster.addEventListener("click", function () {
        state.rosterKeys = {};
        state.rosterMode = "all";
        savePersisted();
        recompute();
        render();
      });
    }

    // Rule & scoring inputs
    function bindCfg(id, fn) {
      var inp = root.querySelector("#" + id);
      if (!inp) return;
      inp.addEventListener("change", function (e) {
        fn(e.target);
        state.presetId = "custom";
        savePersisted();
        recompute();
        render();
      });
    }
    bindCfg("fs-cfg-starters", function (t) { state.startersPerWeek = Math.max(1, Math.min(10, parseInt(t.value, 10) || 4)); });
    bindCfg("fs-cfg-cap", function (t) { state.usageCap = Math.max(1, Math.min(20, parseInt(t.value, 10) || 3)); });
    bindCfg("fs-cfg-scope", function (t) { state.capScope = t.value === "season" ? "season" : "segment"; });
    bindCfg("fs-cfg-segs", function (t) { state.segmentCount = Math.max(2, Math.min(4, parseInt(t.value, 10) || 3)); });
    bindCfg("fs-cfg-majors", function (t) { state.majorsMultiplier = Number(t.value) || 1.0; });
    bindCfg("fs-cfg-playoffs", function (t) { state.includePlayoffs = !!t.checked; });
    bindCfg("fs-cfg-opp", function (t) { state.includeOppositeTeam = !!t.checked; });

    root.querySelectorAll("[data-fs-score]").forEach(function (inp) {
      inp.addEventListener("change", function (e) {
        var k = e.target.getAttribute("data-fs-score");
        state.scoring = Object.assign({}, state.scoring || {});
        state.scoring[k] = Number(e.target.value) || 0;
        state.presetId = "custom";
        savePersisted();
        recompute();
        render();
      });
    });
  }

  function onClick(e) {
    if (!state.mountEl || !state.mountEl.contains(e.target)) return;
    var t = e.target;

    var closeModal = t.closest("[data-fs-close-modal]");
    if (closeModal) { state.drillGolferIdx = null; render(); return; }

    var expBtn = t.closest("[data-fs-export]");
    if (expBtn) { triggerExport(expBtn.getAttribute("data-fs-export")); return; }

    var subBtn = t.closest("[data-fs-sub]");
    if (subBtn) { state.subTab = subBtn.getAttribute("data-fs-sub"); render(); return; }

    var stratBtn = t.closest("[data-fs-strategy]");
    if (stratBtn) {
      var nextStrat = stratBtn.getAttribute("data-fs-strategy");
      if (nextStrat === "ev" || nextStrat === "safer" || nextStrat === "upside") {
        state.strategy = nextStrat;
        savePersisted();
        recompute();
        render();
      }
      return;
    }

        var presetBtn = t.closest("[data-fs-preset]");
    if (presetBtn) { applyPreset(presetBtn.getAttribute("data-fs-preset")); return; }

    var togBtn = t.closest("[data-fs-toggle]");
    if (togBtn) {
      var tk = togBtn.getAttribute("data-fs-toggle");
      if (tk === "rosterMode") state.rosterMode = state.rosterMode === "roster" ? "all" : "roster";
      else if (tk === "majorsMultiplier") {
        state.majorsMultiplier = state.majorsMultiplier === 1 ? 1.5 : (state.majorsMultiplier === 1.5 ? 2.0 : 1.0);
      }
      savePersisted();
      recompute();
      render();
      return;
    }

    var sortTh = t.closest("[data-fs-sort]");
    if (sortTh) {
      var sk = sortTh.getAttribute("data-fs-sort");
      if (state.sortKey === sk) state.sortDir = state.sortDir === "desc" ? "asc" : "desc";
      else { state.sortKey = sk; state.sortDir = sk === "name" ? "asc" : "desc"; }
      render();
      return;
    }

    var drillBtn = t.closest("[data-fs-drill]");
    if (drillBtn) {
      state.drillGolferIdx = parseInt(drillBtn.getAttribute("data-fs-drill"), 10);
      render();
      return;
    }

    var useBtn = t.closest("[data-fs-use-delta]");
    if (useBtn) {
      var parts = useBtn.getAttribute("data-fs-use-delta").split(":");
      var key = parts[0];
      var delta = parseInt(parts[1], 10) || 0;
      var next = Math.max(0, Math.min(state.usageCap, (Number(state.usedCounts[key]) || 0) + delta));
      if (next === 0) delete state.usedCounts[key];
      else state.usedCounts[key] = next;
      savePersisted();
      recompute();
      render();
      return;
    }

    var rBtn = t.closest("[data-fs-roster-toggle]");
    if (rBtn) {
      var rk = rBtn.getAttribute("data-fs-roster-toggle");
      if (state.rosterKeys[rk]) delete state.rosterKeys[rk];
      else state.rosterKeys[rk] = true;
      savePersisted();
      recompute();
      render();
      return;
    }
  }

  function loadData() {
    if (state.data) {
      if (!state.plan) recompute();
      render();
      return Promise.resolve(state.data);
    }
    state.loading = true;
    state.error = null;
    render();
    return fetch(DATA_URL + "?v=" + Math.floor(Date.now() / 600000))
      .then(function (r) {
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.json();
      })
      .then(function (json) {
        state.data = json;
        if (!state.scoring && json.presets && json.presets[state.presetId]) {
          state.scoring = Object.assign({}, json.presets[state.presetId].scoring);
        }
        state.loading = false;
        recompute();
        render();
        return json;
      })
      .catch(function (err) {
        state.loading = false;
        state.error = err && err.message ? err.message : "Failed to load";
        render();
      });
  }

  loadPersisted();
  document.addEventListener("click", onClick);

  window.HubFantasySeason = {
    mount: function (el) {
      injectStyles();
      state.mountEl = el;
      loadData();
    },
  };
})();
