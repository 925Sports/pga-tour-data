/* NineToFive Fantasy Golf Hub — One and Done Tab UI (lazy-loaded).
 * Strictly isolated from the 5 core Fantasy tabs. Private-club ivory/brass/teal theme.
 */
(function () {
  "use strict";
  if (window.__hubOadLoaded) return;
  window.__hubOadLoaded = true;

  var C = window.HubOadCore;
  if (!C) {
    console.warn("HubOadCore missing");
    return;
  }

  var STORAGE_KEY = "n25_oad_state_v1";
  var DATA_URL = "data/one_and_done.json";

  var state = {
    data: null,
    plan: null,
    loading: false,
    error: null,
    plannerMode: "oad", // "oad" | "fantasy"
    subTab: "week", // "week" | "season" | "picks"
    search: "",
    tagFilter: "all", // "all" | "Use Now" | "Consider" | "Save"
    fieldFilter: "likely", // "likely" (>=40%) | "all"
    hideUsed: true,
    sortKey: "oad_score",
    sortDir: "desc",
    drillGolferIdx: null,
    // Persisted user settings & used golfers
    usedKeys: {}, // { golferKey: { name, eventNote, ts } }
    majorsDouble: false,
    format: "earnings", // "earnings" | "points"
    strategy: "ev", // "ev" | "safer" | "upside"
    includePlayoffs: true,
    includeOppositeTeam: false,
  };

  function loadPersisted() {
    try {
      var raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return;
      var parsed = JSON.parse(raw);
      if (parsed && typeof parsed === "object") {
        if (parsed.usedKeys && typeof parsed.usedKeys === "object") state.usedKeys = parsed.usedKeys;
        if (typeof parsed.majorsDouble === "boolean") state.majorsDouble = parsed.majorsDouble;
        if (parsed.format === "points" || parsed.format === "earnings") state.format = parsed.format;
        if (parsed.strategy === "ev" || parsed.strategy === "safer" || parsed.strategy === "upside") state.strategy = parsed.strategy;
        if (typeof parsed.includePlayoffs === "boolean") state.includePlayoffs = parsed.includePlayoffs;
        if (typeof parsed.includeOppositeTeam === "boolean") state.includeOppositeTeam = parsed.includeOppositeTeam;
      }
    } catch (e) {}
  }

  function savePersisted() {
    try {
      localStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({
          usedKeys: state.usedKeys,
          majorsDouble: state.majorsDouble,
          format: state.format,
      strategy: state.strategy,
          strategy: state.strategy,
          includePlayoffs: state.includePlayoffs,
          includeOppositeTeam: state.includeOppositeTeam,
        })
      );
    } catch (e) {}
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
    var m = parseInt(parts[1], 10) - 1;
    var d = parseInt(parts[2], 10);
    return (months[m] || parts[1]) + " " + d;
  }

  function injectStyles() {
    if (document.getElementById("oad-styles")) return;
    var st = document.createElement("style");
    st.id = "oad-styles";
    st.textContent = [
      "#main-section-oad{background:#F6F4EE;min-height:70vh;padding:18px 16px 84px;font-family:Inter,system-ui,-apple-system,sans-serif;color:#142828;max-width:100vw;overflow-x:hidden;box-sizing:border-box}",
      ".oad-wrap{max-width:1320px;margin:0 auto;width:100%;box-sizing:border-box}",
      ".oad-mode-bar{display:inline-flex;gap:4px;background:#e8e3d5;border:1px solid rgba(197,160,89,.45);border-radius:999px;padding:4px;margin-bottom:14px}",
      ".oad-mode-btn{border:none;background:transparent;color:#174D4D;font-family:Inter,system-ui,sans-serif;font-size:13px;font-weight:700;padding:7px 16px;border-radius:999px;cursor:pointer;transition:all .15s}",
      ".oad-mode-btn.active{background:#174D4D;color:#FDFBF7;box-shadow:0 2px 8px rgba(23,77,77,.2)}",
      ".oad-mode-btn:hover:not(.active){background:rgba(253,251,247,.7)}",
      ".oad-hero{background:linear-gradient(135deg,#123f3f 0%,#174D4D 58%,#1f5f5a 100%);color:#FDFBF7;border-radius:16px;padding:20px 22px;border-bottom:4px solid #C5A059;box-shadow:0 8px 24px rgba(18,63,63,.12);margin-bottom:16px}",
      ".oad-hero-top{display:flex;flex-wrap:wrap;align-items:flex-start;justify-content:space-between;gap:14px}",
      ".oad-kicker{font-size:11px;font-weight:700;letter-spacing:.11em;text-transform:uppercase;color:#DFC487;margin-bottom:4px}",
      ".oad-title{font-family:Fraunces,Georgia,serif;font-size:26px;font-weight:600;line-height:1.15;margin:0;color:#FDFBF7}",
      ".oad-sub{font-size:13px;color:#d6e7e6;margin-top:6px;line-height:1.45}",
      ".oad-hero-kpis{display:flex;flex-wrap:wrap;gap:10px;margin-top:14px}",
      ".oad-kpi{background:rgba(253,251,247,.09);border:1px solid rgba(223,196,135,.28);border-radius:10px;padding:8px 12px;min-width:110px}",
      ".oad-kpi-lbl{font-size:10px;text-transform:uppercase;letter-spacing:.08em;color:#d0e2e1;font-weight:600}",
      ".oad-kpi-val{font-family:Fraunces,Georgia,serif;font-size:18px;font-weight:600;color:#FDFBF7;margin-top:2px}",
      ".oad-subnav{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px;background:#FDFBF7;border:1px solid #e5dfd2;border-radius:12px;padding:8px 12px;margin-bottom:14px}",
      ".oad-tabs{display:flex;flex-wrap:wrap;gap:6px}",
      ".oad-tab-btn{border:1px solid transparent;background:transparent;color:#475c5c;font-size:13px;font-weight:600;padding:7px 14px;border-radius:8px;cursor:pointer;transition:all .15s}",
      ".oad-tab-btn:hover{background:#f0ece1;color:#174D4D}",
      ".oad-tab-btn.active{background:#174D4D;color:#FDFBF7;border-color:#174D4D}",
      ".oad-quick-toggles{display:flex;flex-wrap:wrap;align-items:center;gap:8px}",
      ".oad-pill-toggle{display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:600;color:#174D4D;background:#F6F4EE;border:1px solid #dcd4c2;border-radius:999px;padding:5px 11px;cursor:pointer;user-select:none}",
      ".oad-pill-toggle.on{background:#e7f3f2;border-color:#237374;color:#123f3f}",
      ".oad-spotlight{background:#FDFBF7;border:1px solid #e2d8c3;border-left:4px solid #C5A059;border-radius:12px;padding:14px 16px;margin-bottom:14px;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px}",
      ".oad-spot-name{font-family:Fraunces,Georgia,serif;font-size:20px;font-weight:600;color:#174D4D;cursor:pointer;text-decoration:none}",
      ".oad-spot-name:hover{text-decoration:underline}",
      ".oad-spot-meta{font-size:12.5px;color:#4d6262;margin-top:3px;display:flex;flex-wrap:wrap;gap:10px}",
      ".oad-controls{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px;margin-bottom:12px}",
      ".oad-controls-left{display:flex;flex-wrap:wrap;align-items:center;gap:8px}",
      ".oad-input,.oad-select{background:#FDFBF7;border:1px solid #d9d1c0;border-radius:8px;padding:7px 10px;font-size:13px;color:#142828;outline:none}",
      ".oad-input:focus,.oad-select:focus{border-color:#237374}",
      ".oad-btn{background:#237374;color:#FDFBF7;border:1px solid #174D4D;border-radius:8px;padding:7px 12px;font-size:12.5px;font-weight:600;cursor:pointer;transition:background .15s}",
      ".oad-btn:hover{background:#174D4D}",
      ".oad-btn.ghost{background:#FDFBF7;color:#174D4D;border-color:#d4cbb7}",
      ".oad-btn.ghost:hover{background:#f0ece1}",
      ".oad-btn.brass{background:#C5A059;color:#142828;border-color:#b28d46}",
      ".oad-btn.brass:hover{background:#b58f48;color:#fff}",
      ".oad-btn.small{padding:4px 9px;font-size:11.5px;border-radius:6px}",
      ".oad-card{background:#FDFBF7;border:1px solid #e5dfd2;border-radius:12px;overflow:hidden;box-shadow:0 2px 10px rgba(23,77,77,.04)}",
      ".oad-table-wrap{width:100%;overflow-x:auto;-webkit-overflow-scrolling:touch}",
      "table.oad-table{width:100%;border-collapse:collapse;font-size:13px;min-width:860px}",
      "table.oad-table thead th{background:#f1ede3;color:#354c4c;font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.05em;padding:10px 10px;text-align:left;border-bottom:1px solid #dfd7c5;white-space:nowrap;cursor:pointer;user-select:none}",
      "table.oad-table thead th.num,table.oad-table tbody td.num{text-align:right;font-variant-numeric:tabular-nums}",
      "table.oad-table thead th.sorted{color:#174D4D;background:#e8e2d3}",
      "table.oad-table tbody td{padding:9px 10px;border-bottom:1px solid #efeae0;vertical-align:middle}",
      "table.oad-table tbody tr:hover{background:#f7f4ec}",
      "table.oad-table tbody tr.oad-row-opt{background:#edf7f6}",
      "table.oad-table tbody tr.oad-row-used{opacity:.52;background:#f5f3ee}",
      "table.oad-table tbody tr.oad-row-major{background:linear-gradient(90deg,rgba(197,160,89,.13) 0%,rgba(253,251,247,0) 60%)}",
      ".oad-player-btn{background:none;border:none;padding:0;font-weight:600;color:#174D4D;cursor:pointer;text-align:left;font-size:13.5px}",
      ".oad-player-btn:hover{color:#237374;text-decoration:underline}",
      ".oad-subtxt{font-size:11px;color:#627676;margin-top:2px}",
      ".oad-tag{display:inline-flex;align-items:center;padding:3px 8px;border-radius:999px;font-size:11px;font-weight:700;white-space:nowrap}",
      ".oad-tag.use{background:#dff3f1;color:#145252;border:1px solid #9ad3ce}",
      ".oad-tag.consider{background:#f8eed8;color:#7a5b1b;border:1px solid #e1c586}",
      ".oad-tag.save{background:#f5e6e4;color:#7f2d28;border:1px solid #e3b7b2}",
      ".oad-var{display:inline-flex;align-items:center;gap:4px;font-size:11px;font-weight:700;padding:2px 8px;border-radius:999px;white-space:nowrap;cursor:help}",
      ".oad-var.low{background:#dff3f1;color:#145252;border:1px solid #9ad3ce}",
      ".oad-var.med{background:#f5f0e2;color:#6d5a2e;border:1px solid #dfd3b2}",
      ".oad-var.high{background:#fdf0e7;color:#9a4a1c;border:1px solid #ecc6aa}",
      ".oad-strat-group{display:inline-flex;flex-wrap:wrap;background:#ECE7DB;border:1px solid #d6cfbf;border-radius:9px;padding:2px;gap:2px}",
      ".oad-strat-btn{border:none;background:transparent;color:#3d5252;font-size:12px;font-weight:600;padding:5px 10px;border-radius:7px;cursor:pointer;white-space:nowrap;transition:all .15s}",
      ".oad-strat-btn.active{background:#174D4D;color:#FDFBF7;box-shadow:0 1px 3px rgba(23,77,77,.25)}",
      ".oad-strat-btn:hover:not(.active){background:rgba(23,77,77,.08)}",
      ".oad-tier{display:inline-flex;align-items:center;padding:2px 7px;border-radius:6px;font-size:10.5px;font-weight:700;text-transform:uppercase;letter-spacing:.04em;white-space:nowrap}",
      ".oad-tier.major{background:#C5A059;color:#142828}",
      ".oad-tier.players{background:#174D4D;color:#FDFBF7}",
      ".oad-tier.signature{background:#dff3f1;color:#174D4D;border:1px solid #a7d7d3}",
      ".oad-tier.playoff{background:#237374;color:#FDFBF7}",
      ".oad-tier.full{background:#efeae0;color:#475c5c}",
      ".oad-tier.opposite,.oad-tier.team{background:#f2f0ec;color:#6c7b7b}",
      ".oad-opt-badge{display:inline-flex;align-items:center;gap:3px;background:#174D4D;color:#DFC487;font-size:10px;font-weight:700;padding:2px 6px;border-radius:5px;margin-left:6px;vertical-align:middle}",
      ".oad-chip{display:inline-block;background:#f3efe4;border:1px solid #e2dac8;color:#2c4242;border-radius:6px;padding:2px 6px;font-size:11px;margin:1px 3px 1px 0;white-space:nowrap}",
      ".oad-chip.major{background:#fbf2dd;border-color:#d8b874;color:#6a4d12;font-weight:600}",
      ".oad-bar{width:54px;height:6px;background:#e6e0d2;border-radius:999px;overflow:hidden;display:inline-block;vertical-align:middle;margin-right:6px}",
      ".oad-bar-fill{display:block;height:100%;background:#237374;border-radius:999px}",
      ".oad-grid-2{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:14px}",
      ".oad-panel{background:#FDFBF7;border:1px solid #e5dfd2;border-radius:12px;padding:16px}",
      ".oad-panel h3{font-family:Fraunces,Georgia,serif;font-size:18px;color:#174D4D;margin:0 0 10px}",
      ".oad-used-list{display:flex;flex-wrap:wrap;gap:8px;margin-top:10px}",
      ".oad-used-chip{display:inline-flex;align-items:center;gap:6px;background:#174D4D;color:#FDFBF7;padding:5px 10px;border-radius:999px;font-size:12px;font-weight:600}",
      ".oad-used-chip button{background:none;border:none;color:#DFC487;font-weight:700;cursor:pointer;padding:0 2px;font-size:14px;line-height:1}",
      ".oad-setting-row{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 0;border-bottom:1px solid #efeae0}",
      ".oad-setting-row:last-child{border-bottom:none}",
      ".oad-modal-bg{position:fixed;inset:0;background:rgba(12,32,32,.6);backdrop-filter:blur(2px);z-index:95;display:flex;align-items:center;justify-content:center;padding:16px}",
      ".oad-modal{background:#FDFBF7;border:1px solid #d9cfb8;border-radius:16px;width:min(960px,96vw);max-height:90vh;display:flex;flex-direction:column;overflow:hidden;box-shadow:0 20px 50px rgba(0,0,0,.3)}",
      ".oad-modal-head{background:linear-gradient(135deg,#123f3f,#174D4D);color:#FDFBF7;padding:16px 20px;border-bottom:3px solid #C5A059;display:flex;align-items:flex-start;justify-content:space-between;gap:12px}",
      ".oad-modal-body{padding:16px 20px;overflow-y:auto;flex:1}",
      ".oad-msg{padding:32px;text-align:center;color:#475c5c;font-size:14px;background:#FDFBF7;border:1px solid #e5dfd2;border-radius:12px}",
      "@media (max-width:640px){#main-section-oad{padding:12px 10px 88px}.oad-hero{padding:15px 14px}.oad-title{font-size:21px}.oad-kpi{min-width:92px;padding:7px 10px}.oad-kpi-val{font-size:16px}.oad-subnav{padding:8px}.oad-modal-bg{padding:0;align-items:flex-end}.oad-modal{width:100vw;max-height:92vh;border-radius:16px 16px 0 0}.oad-modal-head,.oad-modal-body{padding:14px}}",
    ].join("\n");
    document.head.appendChild(st);
  }

  function recompute() {
    if (!state.data) return;
    state.plan = C.computePlan(state.data, {
      usedKeys: state.usedKeys,
      majorsDouble: state.majorsDouble,
      format: state.format,
      strategy: state.strategy,
      includePlayoffs: state.includePlayoffs,
      includeOppositeTeam: state.includeOppositeTeam,
    });
    syncExportPayload();
  }

  function syncExportPayload() {
    if (!state.plan || !state.data) return;
    var p = state.plan;
    var ev = p.currentEvent;
    var fmt = state.format;

    var weekRows = getFilteredWeekRows().slice(0, 12).map(function (r, idx) {
      var bf = r.best_future.slice(0, 2).map(function (x) { return x.short_name; }).join(", ") || "—";
      return [
        String(idx + 1),
        r.golfer.name,
        Math.round(r.play_prob * 100) + "%",
        C.fmtPct(r.win_pct, 1),
        C.fmtPct(r.t10_pct, 1),
        C.fmtVal(r.val, fmt),
        r.tag,
        C.fmtPct(r.better_prob, 0),
        bf,
      ];
    });

    var seasonRows = p.seasonPath.slice(0, 14).map(function (s, idx) {
      return [
        String(idx + 1),
        fmtDateShort(s.event.start_date),
        s.event.short_name + (s.event.is_major && state.majorsDouble ? " (2x)" : ""),
        C.tierLabel(s.event.tier),
        C.fmtCompactMoney(s.event.purse),
        s.golfer.name,
        Math.round(s.play_prob * 100) + "%",
        C.fmtVal(s.val, fmt),
      ];
    });

    window.__hxOadExport = {
      week: {
        title: "One & Done — " + (ev ? ev.name : "This Week"),
        subtitle: (ev ? fmtDateShort(ev.start_date) + " · Purse " + C.fmtCompactMoney(ev.purse) + " · " + ev.field_size + " players" : "") + (state.majorsDouble ? " · Majors 2x" : ""),
        headers: ["#", "Golfer", "Play %", "Win %", "Top 10", fmt === "points" ? "Exp Pts" : "Exp Earnings", "Strategy", "Better Spot %", "Best Future"],
        rows: weekRows,
      },
      season: {
        title: "One & Done — Optimal Season Path",
        subtitle: p.seasonPath.length + " events · Total Optimal " + (fmt === "points" ? C.fmtPts(p.totalWeightedVal) : C.fmtMoney(p.totalWeightedVal)) + (state.majorsDouble ? " · Majors 2x" : ""),
        headers: ["#", "Date", "Event", "Tier", "Purse", "Recommended Pick", "Play %", fmt === "points" ? "Exp Pts" : "Exp Earnings"],
        rows: seasonRows,
      },
    };
  }

  function getFilteredWeekRows() {
    if (!state.plan) return [];
    var q = state.search.trim().toLowerCase();
    var rows = state.plan.thisWeekRows.filter(function (r) {
      if (state.hideUsed && r.is_used) return false;
      if (state.fieldFilter === "likely" && r.play_prob < 0.40) return false;
      if (state.tagFilter !== "all" && r.tag !== state.tagFilter) return false;
      if (q && r.golfer.name.toLowerCase().indexOf(q) < 0) return false;
      return true;
    });

    var mul = state.sortDir === "asc" ? 1 : -1;
    var key = state.sortKey;
    rows.sort(function (a, b) {
      var va, vb;
      if (key === "name") { va = a.golfer.name; vb = b.golfer.name; return mul * va.localeCompare(vb); }
      if (key === "play_prob") { va = a.play_prob; vb = b.play_prob; }
      else if (key === "win_pct") { va = a.win_pct; vb = b.win_pct; }
      else if (key === "t10_pct") { va = a.t10_pct; vb = b.t10_pct; }
      else if (key === "cut_pct") { va = a.cut_pct; vb = b.cut_pct; }
      else if (key === "val") { va = a.val; vb = b.val; }
      else if (key === "ratio") { va = a.ratio; vb = b.ratio; }
      else if (key === "better_prob") { va = a.better_prob; vb = b.better_prob; }
      else if (key === "future_share") { va = a.future_share; vb = b.future_share; }
      else { va = a.oad_score; vb = b.oad_score; }
      return mul * ((va || 0) - (vb || 0));
    });
    return rows;
  }

  function toggleUsed(golferKey, golferName, eventNote) {
    if (state.usedKeys[golferKey]) {
      delete state.usedKeys[golferKey];
    } else {
      state.usedKeys[golferKey] = {
        name: golferName || golferKey,
        eventNote: eventNote || "",
        ts: Date.now(),
      };
    }
    savePersisted();
    recompute();
    render();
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

  function thHtml(key, label, isNum, title) {
    var active = state.sortKey === key;
    var arrow = active ? (state.sortDir === "desc" ? " ▼" : " ▲") : "";
    return '<th class="' + (isNum ? "num " : "") + (active ? "sorted" : "") + '" data-oad-sort="' + key + '"' + (title ? ' title="' + esc(title) + '"' : "") + ">" + esc(label) + arrow + "</th>";
  }

  function tagClass(tag) {
    return tag === "Use Now" ? "use" : tag === "Consider" ? "consider" : "save";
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
    return s === "safer" ? "Safer (Floor-Weighted)" : s === "upside" ? "Upside (Ceiling-Weighted)" : "Expected Value";
  }

  function renderHero() {
    var p = state.plan;
    var ev = p.currentEvent;
    var usedCount = Object.keys(state.usedKeys).length;
    var fmt = state.format;
    var ks = (ev && ev.key_stats ? ev.key_stats : []).map(function (k) {
      return '<span class="oad-chip" style="background:rgba(253,251,247,.12);border-color:rgba(223,196,135,.32);color:#FDFBF7">' + esc(k.label || k) + "</span>";
    }).join("");

    return (
      '<div class="oad-hero">' +
        '<div class="oad-hero-top">' +
          '<div>' +
            '<div class="oad-kicker">NineToFive One &amp; Done Planner · ' + esc(state.data.meta.season) + ' PGA Tour Season</div>' +
            '<h1 class="oad-title">' + esc(ev ? ev.name : "One & Done") + "</h1>" +
            '<div class="oad-sub">' +
              (ev ? esc(fmtDateShort(ev.start_date)) + " – " + esc(fmtDateShort(ev.end_date)) + " · " + esc(ev.course || "PGA Tour Venue") + (ev.location ? " (" + esc(ev.location) + ")" : "") + " · Cut: " + esc(ev.cut_rule) : "") +
            "</div>" +
            (ks ? '<div style="margin-top:8px">' + ks + "</div>" : "") +
          "</div>" +
          '<div style="display:flex;gap:8px;flex-wrap:wrap">' +
            '<button type="button" class="oad-btn brass" data-oad-export="' + (state.subTab === "season" ? "oad-season" : "oad-week") + '">Creator Export</button>' +
          "</div>" +
        "</div>" +
        '<div class="oad-hero-kpis">' +
          '<div class="oad-kpi"><div class="oad-kpi-lbl">This Week Purse</div><div class="oad-kpi-val">' + (ev ? C.fmtCompactMoney(ev.purse) : "—") + "</div></div>" +
          '<div class="oad-kpi"><div class="oad-kpi-lbl">Field &amp; Strength</div><div class="oad-kpi-val">' + (ev ? ev.field_size + " · " + esc(ev.field_strength_label) : "—") + "</div></div>" +
          '<div class="oad-kpi"><div class="oad-kpi-lbl">Optimal Season ' + (fmt === "points" ? "Pts" : "EV") + '</div><div class="oad-kpi-val">' + C.fmtCompactVal(p.totalWeightedVal, fmt) + "</div></div>" +
          '<div class="oad-kpi"><div class="oad-kpi-lbl">Events Left</div><div class="oad-kpi-val">' + p.activeEventIndices.length + "</div></div>" +
          '<div class="oad-kpi"><div class="oad-kpi-lbl">Used Golfers</div><div class="oad-kpi-val">' + usedCount + "</div></div>" +
        "</div>" +
      "</div>"
    );
  }

  function renderSubNav() {
    var usedCount = Object.keys(state.usedKeys).length;
    return (
      '<div class="oad-subnav">' +
        '<div class="oad-tabs">' +
          '<button type="button" class="oad-tab-btn ' + (state.subTab === "week" ? "active" : "") + '" data-oad-sub="week">This Week</button>' +
          '<button type="button" class="oad-tab-btn ' + (state.subTab === "season" ? "active" : "") + '" data-oad-sub="season">Season Planner</button>' +
          '<button type="button" class="oad-tab-btn ' + (state.subTab === "picks" ? "active" : "") + '" data-oad-sub="picks">My Picks &amp; Rules' + (usedCount ? " (" + usedCount + ")" : "") + "</button>" +
        "</div>" +
        '<div class="oad-quick-toggles">' +
          '<button type="button" class="oad-pill-toggle ' + (state.majorsDouble ? "on" : "") + '" data-oad-toggle="majorsDouble">Majors 2×: ' + (state.majorsDouble ? "ON" : "OFF") + "</button>" +
          '<button type="button" class="oad-pill-toggle ' + (state.format === "points" ? "on" : "") + '" data-oad-toggle="format">Format: ' + (state.format === "points" ? "FedEx Pts" : "Prize Money") + "</button>" +
        "</div>" +
      "</div>"
    );
  }

  function renderWeekView() {
    var p = state.plan;
    var fmt = state.format;
    var optStep = p.optimalByEvent[p.activeEventIndices[0]];
    var spotHtml = "";
    if (optStep) {
      var optRow = p.thisWeekRows[optStep.golfer_idx];
      var isUsed = !!state.usedKeys[optStep.golfer.key];
      spotHtml =
        '<div class="oad-spotlight">' +
          '<div>' +
            '<div class="oad-kicker" style="color:#8b6b28;margin-bottom:2px">★ Optimal Season-Path Pick for ' + esc(p.currentEvent.short_name) + (state.strategy !== "ev" ? " · " + esc(stratLabel(state.strategy)) : "") + "</div>" +
            '<button type="button" class="oad-spot-name" data-oad-drill="' + optStep.golfer_idx + '">' + esc(optStep.golfer.name) + "</button>" +
            '<div class="oad-spot-meta">' +
              '<span>Play Prob: <b>' + Math.round(optStep.play_prob * 100) + "%</b></span>" +
              '<span>Exp ' + (fmt === "points" ? "Pts" : "Earnings") + ': <b>' + C.fmtVal(optStep.val, fmt) + "</b></span>" +
              '<span>Win: <b>' + C.fmtPct(optRow.win_pct, 1) + "</b> · Top 10: <b>" + C.fmtPct(optRow.t10_pct, 1) + "</b></span>" +
              '<span>10th–90th: <b>' + C.fmtCompactVal(optRow.floor_val, fmt) + " – " + C.fmtCompactVal(optRow.ceil_val, fmt) + "</b></span>" +
              '<span class="oad-var ' + varCls(optRow.var_label) + '" title="' + esc(optRow.var_tip) + '">' + esc(optRow.var_label) + " Var · " + esc(fmtCadence(optRow.wks_off, optRow.streak)) + "</span>" +
              '<span>' + esc(optRow.hist || "925 Rank #" + optStep.golfer.rank) + "</span>" +
            "</div>" +
          "</div>" +
          '<div style="display:flex;gap:8px;align-items:center">' +
            '<button type="button" class="oad-btn small ghost" data-oad-drill="' + optStep.golfer_idx + '">Schedule Drill-Down</button>' +
            '<button type="button" class="oad-btn small" data-oad-use-key="' + esc(optStep.golfer.key) + '" data-oad-use-name="' + esc(optStep.golfer.name) + '" data-oad-use-ev="' + esc(p.currentEvent.short_name) + '">' + (isUsed ? "Restore" : "Mark Used") + "</button>" +
          "</div>" +
        "</div>";
    }

    var rows = getFilteredWeekRows();
    var bodyRows = rows.slice(0, 100).map(function (r, idx) {
      var g = r.golfer;
      var trCls = r.is_used ? "oad-row-used" : r.is_optimal_now ? "oad-row-opt" : "";
      var bfHtml = r.best_future.length
        ? r.best_future.map(function (x) {
            return '<span class="oad-chip ' + (x.is_major ? "major" : "") + '" title="Play ' + Math.round(x.play_prob * 100) + '% · Weighted ' + C.fmtCompactVal(x.weighted_val, fmt) + '">' + esc(x.short_name) + " " + C.fmtCompactVal(x.weighted_val, fmt) + "</span>";
          }).join("")
        : '<span class="oad-subtxt">No bigger future spot</span>';

      var optBadge = r.is_optimal_now ? '<span class="oad-opt-badge">★ OPTIMAL</span>' : "";
      return (
        '<tr class="' + trCls + '">' +
          '<td class="num" style="color:#627676;font-weight:600">' + (idx + 1) + "</td>" +
          '<td>' +
            '<button type="button" class="oad-player-btn" data-oad-drill="' + r.golfer_idx + '">' + esc(g.name) + "</button>" + optBadge +
            '<div class="oad-subtxt">925 #' + g.rank + " · " + esc(r.hist || r.reason) + "</div>" +
          "</td>" +
          '<td class="num">' + Math.round(r.play_prob * 100) + '%<div class="oad-subtxt">' + esc(r.reason) + "</div></td>" +
          '<td class="num"><b>' + C.fmtPct(r.win_pct, 1) + "</b></td>" +
          '<td class="num">' + C.fmtPct(r.t10_pct, 1) + "</td>" +
          '<td class="num">' + C.fmtPct(r.cut_pct, 0) + "</td>" +
          '<td class="num"><b>' + C.fmtVal(r.val, fmt) + '</b><div class="oad-subtxt" title="10th to 90th percentile outcome range">' + C.fmtCompactVal(r.floor_val, fmt) + "–" + C.fmtCompactVal(r.ceil_val, fmt) + "</div></td>" +
          '<td><span class="oad-var ' + varCls(r.var_label) + '" title="' + esc(r.var_tip) + '">' + esc(r.var_label) + '</span><div class="oad-subtxt">' + esc(fmtCadence(r.wks_off, r.streak)) + "</div></td>" +
          '<td><span class="oad-tag ' + tagClass(r.tag) + '">' + esc(r.tag) + '</span><div class="oad-subtxt">Ratio ' + (r.ratio >= 9.9 ? "Max" : r.ratio.toFixed(2) + "×") + "</div></td>" +
          '<td class="num">' +
            '<b>' + C.fmtPct(r.better_prob, 0) + '</b> better spot' +
            '<div class="oad-subtxt">' + C.fmtPct(r.future_share, 0) + " future val</div>" +
          "</td>" +
          "<td>" + bfHtml + "</td>" +
          '<td class="num"><button type="button" class="oad-btn small ' + (r.is_used ? "brass" : "ghost") + '" data-oad-use-key="' + esc(g.key) + '" data-oad-use-name="' + esc(g.name) + '" data-oad-use-ev="' + esc(p.currentEvent.short_name) + '">' + (r.is_used ? "Used ✓" : "Use") + "</button></td>" +
        "</tr>"
      );
    }).join("");

    return (
      spotHtml +
      '<div class="oad-controls">' +
        '<div class="oad-controls-left">' +
          '<input type="search" class="oad-input" id="oad-search" placeholder="Search golfer…" value="' + esc(state.search) + '" style="width:185px">' +
          '<select class="oad-select" id="oad-tag-filter" aria-label="Filter by Use vs Save">' +
            '<option value="all"' + (state.tagFilter === "all" ? " selected" : "") + '>All Strategy Tags</option>' +
            '<option value="Use Now"' + (state.tagFilter === "Use Now" ? " selected" : "") + '>Use Now</option>' +
            '<option value="Consider"' + (state.tagFilter === "Consider" ? " selected" : "") + '>Consider</option>' +
            '<option value="Save"' + (state.tagFilter === "Save" ? " selected" : "") + '>Save</option>' +
          "</select>" +
          '<select class="oad-select" id="oad-field-filter" aria-label="Filter by field likelihood">' +
            '<option value="likely"' + (state.fieldFilter === "likely" ? " selected" : "") + '>Likely in Field (≥40%)</option>' +
            '<option value="all"' + (state.fieldFilter === "all" ? " selected" : "") + '>All 150 Golfers</option>' +
          "</select>" +
          '<label class="oad-pill-toggle ' + (state.hideUsed ? "on" : "") + '" style="margin:0"><input type="checkbox" id="oad-hide-used" ' + (state.hideUsed ? "checked" : "") + ' style="accent-color:#237374"> Hide Used</label>' +
          '<div class="oad-strat-group" role="group" aria-label="Projection strategy">' +
            '<button type="button" class="oad-strat-btn ' + (state.strategy === "ev" ? "active" : "") + '" data-oad-strategy="ev" title="Rank & optimize by Expected Value (default)">Expected Value</button>' +
            '<button type="button" class="oad-strat-btn ' + (state.strategy === "safer" ? "active" : "") + '" data-oad-strategy="safer" title="Penalize high variance & weight 10th-percentile floor">Safer</button>' +
            '<button type="button" class="oad-strat-btn ' + (state.strategy === "upside" ? "active" : "") + '" data-oad-strategy="upside" title="Weight 90th-percentile ceiling for chasing in standings">Upside</button>' +
          "</div>" +
        "</div>" +
        '<div class="oad-subtxt" style="font-size:12px">Showing <b>' + rows.length + "</b> golfers · Click any golfer for full season schedule</div>" +
      "</div>" +
      '<div class="oad-card"><div class="oad-table-wrap"><table class="oad-table"><thead><tr>' +
        '<th class="num">#</th>' +
        thHtml("name", "Golfer", false, "Click any golfer for full season schedule") +
        thHtml("play_prob", "Play %", true, "Blended Best Ball projected schedule + likely field probability") +
        thHtml("win_pct", "Win %", true, "925 Model win probability") +
        thHtml("t10_pct", "Top 10", true, "925 Model Top-10 probability") +
        thHtml("cut_pct", "Cut %", true, "925 Model make-cut probability") +
        thHtml("val", fmt === "points" ? "Exp Pts / Range" : "Exp Earnings / Range", true, "Expected value with 10th–90th percentile floor–ceiling below") +
        thHtml("var_mult", "Variance", false, "Outcome volatility from weeks off, consecutive-start rhythm, and golfer round SD (hover badge for details)") +
        thHtml("ratio", "Use vs Save", false, "This week EV divided by best play-weighted future EV") +
        thHtml("better_prob", "Reuse Later", true, "Probability a meaningfully better future spot appears + % of season value ahead") +
        '<th>Best Future Spots</th>' +
        '<th class="num">Action</th>' +
      "</tr></thead><tbody>" +
        (bodyRows || '<tr><td colspan="12" class="oad-msg">No golfers match the current filters.</td></tr>') +
      "</tbody></table></div></div>"
    );
  }

  function renderSeasonView() {
    var p = state.plan;
    var fmt = state.format;
    var rows = p.seasonPath.map(function (s, idx) {
      var ev = s.event;
      var g = s.golfer;
      var isMajor = ev.is_major;
      var trCls = isMajor ? "oad-row-major" : "";
      var multTag = isMajor && state.majorsDouble ? ' <span class="oad-opt-badge" style="background:#C5A059;color:#142828">2×</span>' : "";
      return (
        '<tr class="' + trCls + '">' +
          '<td class="num" style="color:#627676;font-weight:600">' + (idx + 1) + "</td>" +
          '<td style="white-space:nowrap;font-weight:500">' + esc(fmtDateShort(ev.start_date)) + "</td>" +
          '<td><b>' + esc(ev.name) + "</b>" + multTag + '<div class="oad-subtxt">' + esc(ev.course || "") + (ev.location ? " · " + esc(ev.location) : "") + "</div></td>" +
          '<td><span class="oad-tier ' + esc(ev.tier) + '">' + esc(C.tierLabel(ev.tier)) + "</span></td>" +
          '<td class="num"><b>' + C.fmtCompactMoney(ev.purse) + '</b><div class="oad-subtxt">' + ev.field_size + " plyrs</div></td>" +
          '<td><button type="button" class="oad-player-btn" data-oad-drill="' + s.golfer_idx + '">' + esc(g.name) + '</button><div class="oad-subtxt">925 #' + g.rank + " · " + g.sg.toFixed(2) + " SG</div></td>" +
          '<td class="num"><span class="oad-bar"><span class="oad-bar-fill" style="width:' + Math.round(s.play_prob * 100) + '%"></span></span>' + Math.round(s.play_prob * 100) + "%</td>" +
          '<td class="num">' + C.fmtPct(s.win_pct, 1) + "</td>" +
          '<td class="num"><b>' + C.fmtVal(s.val, fmt) + "</b></td>" +
          '<td class="num">' + C.fmtVal(s.weighted_val, fmt) + "</td>" +
          '<td class="num"><button type="button" class="oad-btn small ghost" data-oad-use-key="' + esc(g.key) + '" data-oad-use-name="' + esc(g.name) + '" data-oad-use-ev="' + esc(ev.short_name) + '">Mark Used</button></td>' +
        "</tr>"
      );
    }).join("");

    return (
      '<div class="oad-spotlight" style="border-left-color:#237374">' +
        '<div>' +
          '<div class="oad-kicker" style="color:#237374;margin-bottom:2px">Optimal Season Assignment (Zero Duplicate Golfers)</div>' +
          '<div style="font-family:Fraunces,Georgia,serif;font-size:19px;font-weight:600;color:#174D4D">Total Projected Value: ' + C.fmtVal(p.totalWeightedVal, fmt) + " across " + p.seasonPath.length + " events</div>" +
          '<div class="oad-subtxt" style="font-size:12px;margin-top:3px">Automatically excludes your Used Golfers and recalculates the highest-EV unique path across all remaining tournaments.</div>' +
        "</div>" +
        '<button type="button" class="oad-btn small brass" data-oad-export="oad-season">Export Season Plan</button>' +
      "</div>" +
      '<div class="oad-card"><div class="oad-table-wrap"><table class="oad-table"><thead><tr>' +
        '<th class="num">#</th><th>Date</th><th>Tournament</th><th>Tier</th><th class="num">Purse</th><th>Recommended Pick</th><th class="num">Play %</th><th class="num">Win %</th><th class="num">Cond. ' + (fmt === "points" ? "Pts" : "EV") + '</th><th class="num">Weighted ' + (fmt === "points" ? "Pts" : "EV") + '</th><th class="num">Action</th>' +
      "</tr></thead><tbody>" + rows + "</tbody></table></div></div>"
    );
  }

  function renderPicksView() {
    var usedEntries = Object.keys(state.usedKeys).map(function (k) {
      return { key: k, info: state.usedKeys[k] };
    });
    var golferOptions = state.data.golfers
      .filter(function (g) { return !state.usedKeys[g.key]; })
      .map(function (g) {
        return '<option value="' + esc(g.key) + '">' + esc(g.name) + " (925 #" + g.rank + ")</option>";
      })
      .join("");

    var usedChips = usedEntries.length
      ? usedEntries.map(function (u) {
          var note = u.info.eventNote ? " · " + u.info.eventNote : "";
          return '<span class="oad-used-chip">' + esc(u.info.name + note) + '<button type="button" title="Remove" data-oad-remove-used="' + esc(u.key) + '">&times;</button></span>';
        }).join("")
      : '<div class="oad-subtxt" style="font-size:12.5px">No golfers marked as used yet. Mark golfers from This Week, Season Planner, or add them above — your picks save automatically in this browser.</div>';

    return (
      '<div class="oad-grid-2">' +
        '<div class="oad-panel">' +
          "<h3>My Used Golfers (" + usedEntries.length + ")</h3>" +
          '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px">' +
            '<select id="oad-add-used-select" class="oad-select" style="flex:1;min-width:180px">' +
              '<option value="">Select a golfer to mark used…</option>' + golferOptions +
            "</select>" +
            '<button type="button" class="oad-btn small" id="oad-add-used-btn">Add Used</button>' +
            (usedEntries.length ? '<button type="button" class="oad-btn small ghost" id="oad-clear-used-btn">Reset All</button>' : "") +
          "</div>" +
          '<div class="oad-used-list">' + usedChips + "</div>" +
        "</div>" +
        '<div class="oad-panel">' +
          "<h3>Contest Rules &amp; Scoring</h3>" +
          '<div class="oad-setting-row">' +
            '<div><b>Majors Count Double (2×)</b><div class="oad-subtxt">Doubles expected value for The Masters, PGA Championship, U.S. Open, and The Open.</div></div>' +
            '<button type="button" class="oad-pill-toggle ' + (state.majorsDouble ? "on" : "") + '" data-oad-toggle="majorsDouble">' + (state.majorsDouble ? "ON" : "OFF") + "</button>" +
          "</div>" +
          '<div class="oad-setting-row">' +
            '<div><b>Scoring Format</b><div class="oad-subtxt">Switch between standard PGA Tour Prize Money ($) and FedEx Cup Points.</div></div>' +
            '<button type="button" class="oad-pill-toggle ' + (state.format === "points" ? "on" : "") + '" data-oad-toggle="format">' + (state.format === "points" ? "FedEx Pts" : "Prize Money") + "</button>" +
          "</div>" +
          '<div class="oad-setting-row">' +
            '<div><b>Include FedEx Cup Playoffs</b><div class="oad-subtxt">Include FedEx St. Jude Championship &amp; BMW Championship in the Season Planner.</div></div>' +
            '<button type="button" class="oad-pill-toggle ' + (state.includePlayoffs ? "on" : "") + '" data-oad-toggle="includePlayoffs">' + (state.includePlayoffs ? "ON" : "OFF") + "</button>" +
          "</div>" +
          '<div class="oad-setting-row">' +
            '<div><b>Include Opposite-Field &amp; Team Events</b><div class="oad-subtxt">Include Zurich Classic, Myrtle Beach, ISCO, and Corales in the Season Planner.</div></div>' +
            '<button type="button" class="oad-pill-toggle ' + (state.includeOppositeTeam ? "on" : "") + '" data-oad-toggle="includeOppositeTeam">' + (state.includeOppositeTeam ? "ON" : "OFF") + "</button>" +
          "</div>" +
        "</div>" +
      "</div>"
    );
  }

  function renderDrillModal() {
    if (state.drillGolferIdx == null || !state.plan) return "";
    var gi = state.drillGolferIdx;
    var row = state.plan.thisWeekRows[gi];
    if (!row) return "";
    var g = row.golfer;
    var fmt = state.format;
    var optEvIdx = row.optimal_event_idx;
    var optEv = optEvIdx != null ? state.data.events[optEvIdx] : null;
    var topSet = {};
    row.best_future.forEach(function (x) { topSet[x.event_idx] = true; });

    var schedRows = state.plan.activeEventIndices.map(function (ei) {
      var ev = state.data.events[ei];
      var p = C.cellPlayProb(g, ei);
      var val = C.cellValue(g, ei, ev, state.plan.opts);
      var wVal = p * val;
      var wPct = ((g.w && g.w[ei]) || 0) / 100;
      var t10Pct = ((g.t10 && g.t10[ei]) || 0) / 10;
      var vmEv = C.cellVarMult(g, ei);
      var vLblEv = C.varLabel(vmEv);
      var wkEv = (g.wk && g.wk[ei] != null) ? g.wk[ei] : 0;
      var stEv = (g.st && g.st[ei] != null) ? g.st[ei] : 1;
      var flEv = C.cellFloor(g, ei, ev, state.plan.opts);
      var ceEv = C.cellCeil(g, ei, ev, state.plan.opts);
      var isOpt = ei === optEvIdx;
      var isTop = !!topSet[ei];
      var cls = isOpt ? "oad-row-opt" : ev.is_major ? "oad-row-major" : "";
      return (
        '<tr class="' + cls + '">' +
          '<td style="white-space:nowrap">' + esc(fmtDateShort(ev.start_date)) + "</td>" +
          '<td><b>' + esc(ev.short_name) + "</b>" +
            (isOpt ? '<span class="oad-opt-badge">★ OPTIMAL</span>' : "") +
            (!isOpt && isTop ? ' <span class="oad-chip major">Top Spot</span>' : "") +
          "</td>" +
          '<td><span class="oad-tier ' + esc(ev.tier) + '">' + esc(C.tierLabel(ev.tier)) + "</span></td>" +
          '<td class="num">' + C.fmtCompactMoney(ev.purse) + "</td>" +
          '<td class="num"><span class="oad-bar"><span class="oad-bar-fill" style="width:' + Math.round(p * 100) + '%"></span></span>' + Math.round(p * 100) + "%</td>" +
          '<td class="num">' + C.fmtPct(wPct, 1) + "</td>" +
          '<td class="num">' + C.fmtPct(t10Pct, 1) + "</td>" +
          '<td><span class="oad-var ' + varCls(vLblEv) + '" title="' + vmEv.toFixed(2) + 'x SD · ' + esc(fmtCadence(wkEv, stEv)) + '">' + esc(vLblEv) + '</span><div class="oad-subtxt">' + esc(fmtCadence(wkEv, stEv)) + "</div></td>" +
          '<td class="num">' + C.fmtVal(val, fmt) + '<div class="oad-subtxt">' + C.fmtCompactVal(flEv, fmt) + "–" + C.fmtCompactVal(ceEv, fmt) + "</div></td>" +
          '<td class="num"><b>' + C.fmtVal(wVal, fmt) + "</b></td>" +
        "</tr>"
      );
    }).join("");

    return (
      '<div class="oad-modal-bg" id="oad-drill-modal">' +
        '<div class="oad-modal" role="dialog" aria-label="Golfer projected schedule">' +
          '<div class="oad-modal-head">' +
            '<div>' +
              '<div class="oad-kicker">Golfer Projected Schedule · 925 Rank #' + g.rank + " · " + g.sg.toFixed(2) + " SG</div>" +
              '<div style="font-family:Fraunces,Georgia,serif;font-size:23px;font-weight:600">' + esc(g.name) + "</div>" +
              '<div style="font-size:12.5px;color:#d6e7e6;margin-top:4px">' +
                (optEv ? "★ Optimal Season-Path Assignment: <b>" + esc(optEv.name) + "</b> (" + esc(fmtDateShort(optEv.start_date)) + ")" : "Not assigned in current optimal path") +
              "</div>" +
            "</div>" +
            '<div style="display:flex;gap:8px;align-items:center">' +
              '<button type="button" class="oad-btn small brass" data-oad-use-key="' + esc(g.key) + '" data-oad-use-name="' + esc(g.name) + '" data-oad-use-ev="' + esc(optEv ? optEv.short_name : "") + '">' + (row.is_used ? "Restore Golfer" : "Mark Used") + "</button>" +
              '<button type="button" class="oad-btn small ghost" data-oad-close-modal="1">Close</button>' +
            "</div>" +
          "</div>" +
          '<div class="oad-modal-body">' +
            '<div style="display:flex;flex-wrap:wrap;gap:10px;margin-bottom:14px">' +
              '<span class="oad-tag ' + tagClass(row.tag) + '">This Week: ' + esc(row.tag) + " (" + (row.ratio >= 9.9 ? "Max" : row.ratio.toFixed(2) + "×") + ")</span>" +
              '<span class="oad-chip">This Week ' + (fmt === "points" ? "Pts" : "EV") + ": <b>" + C.fmtVal(row.val, fmt) + "</b></span>" +
              '<span class="oad-chip">Better Future Spot Prob: <b>' + C.fmtPct(row.better_prob, 0) + "</b></span>" +
              '<span class="oad-chip">Future Value Share: <b>' + C.fmtPct(row.future_share, 0) + "</b></span>" +
              '<span class="oad-chip">High-Value Spots Ahead: <b>' + row.future_spots_n + "</b></span>" +
              '<span class="oad-var ' + varCls(row.var_label) + '" title="' + esc(row.var_tip) + '">' + esc(row.var_label) + " Variance (" + row.var_mult.toFixed(2) + "× SD)</span>" +
              '<span class="oad-chip">Last Start: <b>' + (g.last_start ? esc(fmtDateShort(g.last_start)) + (g.last_event ? " · " + esc(g.last_event) : "") : "Off-season") + "</b></span>" +
              '<span class="oad-chip">10th–90th: <b>' + C.fmtCompactVal(row.floor_val, fmt) + " – " + C.fmtCompactVal(row.ceil_val, fmt) + "</b></span>" +
              (g.vol_sd ? '<span class="oad-chip">Round SG SD: <b>' + Number(g.vol_sd).toFixed(2) + "</b></span>" : "") +
            "</div>" +
            '<div class="oad-card"><div class="oad-table-wrap"><table class="oad-table" style="min-width:680px"><thead><tr>' +
              '<th>Date</th><th>Tournament</th><th>Tier</th><th class="num">Purse</th><th class="num">Play %</th><th class="num">Win %</th><th class="num">Top 10</th><th>Variance</th><th class="num">Cond. ' + (fmt === "points" ? "Pts" : "EV") + ' / Range</th><th class="num">Weighted ' + (fmt === "points" ? "Pts" : "EV") + "</th>" +
            "</tr></thead><tbody>" + schedRows + "</tbody></table></div></div>" +
          "</div>" +
        "</div>" +
      "</div>"
    );
  }


  var fsScriptsLoaded = false;
  var fsScriptsLoading = false;
  function ensureFantasyScripts(cb) {
    if (fsScriptsLoaded && window.HubFantasySeason) { cb(); return; }
    if (fsScriptsLoading) return;
    fsScriptsLoading = true;
    function loadJs(src, done) {
      var s = document.createElement("script");
      s.src = src; s.async = false;
      s.onload = done;
      s.onerror = function () { fsScriptsLoading = false; };
      document.body.appendChild(s);
    }
    loadJs("assets/fantasy-season-core.js", function () {
      loadJs("assets/fantasy-season.js", function () {
        fsScriptsLoaded = true;
        fsScriptsLoading = false;
        cb();
      });
    });
  }

  function renderModeBar() {
    return (
      '<div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px">' +
        '<div class="oad-mode-bar" role="tablist" aria-label="Season Planner Mode">' +
          '<button type="button" role="tab" aria-selected="' + (state.plannerMode === "oad" ? "true" : "false") + '" class="oad-mode-btn ' + (state.plannerMode === "oad" ? "active" : "") + '" data-oad-mode="oad">One &amp; Done</button>' +
          '<button type="button" role="tab" aria-selected="' + (state.plannerMode === "fantasy" ? "true" : "false") + '" class="oad-mode-btn ' + (state.plannerMode === "fantasy" ? "active" : "") + '" data-oad-mode="fantasy">Season-Long Fantasy</button>' +
        "</div>" +
      "</div>"
    );
  }

  function render() {
    var root = document.getElementById("oad-root");
    if (!root) return;
    if (state.plannerMode === "fantasy") {
      root.innerHTML = '<div class="oad-wrap">' + renderModeBar() + '<div id="fs-mount"><div class="oad-msg">Loading Season-Long Fantasy Golf planner…</div></div></div>';
      ensureFantasyScripts(function () {
        if (state.plannerMode !== "fantasy") return;
        var m = document.getElementById("fs-mount");
        if (m && window.HubFantasySeason) window.HubFantasySeason.mount(m);
      });
      return;
    }
    if (state.loading) {
      root.innerHTML = '<div class="oad-wrap">' + renderModeBar() + '<div class="oad-msg">Loading One &amp; Done season planner…</div></div>';
      return;
    }
    if (state.error) {
      root.innerHTML = '<div class="oad-wrap"><div class="oad-msg">One &amp; Done data is not available yet (' + esc(state.error) + "). It refreshes automatically with the scheduled updates.</div></div>";
      return;
    }
    if (!state.plan) return;

    var content = state.subTab === "season"
      ? renderSeasonView()
      : state.subTab === "picks"
      ? renderPicksView()
      : renderWeekView();

    root.innerHTML = '<div class="oad-wrap">' + renderModeBar() + renderHero() + renderSubNav() + content + "</div>" + renderDrillModal();
    bindDom(root);
  }

  function bindDom(root) {
    var searchEl = root.querySelector("#oad-search");
    if (searchEl) {
      searchEl.addEventListener("input", function (e) {
        state.search = e.target.value;
        var pos = e.target.selectionStart;
        syncExportPayload();
        render();
        var next = document.getElementById("oad-search");
        if (next) { next.focus(); try { next.setSelectionRange(pos, pos); } catch (err) {} }
      });
    }
    var tagSel = root.querySelector("#oad-tag-filter");
    if (tagSel) tagSel.addEventListener("change", function (e) { state.tagFilter = e.target.value; syncExportPayload(); render(); });
    var fieldSel = root.querySelector("#oad-field-filter");
    if (fieldSel) fieldSel.addEventListener("change", function (e) { state.fieldFilter = e.target.value; syncExportPayload(); render(); });
    var hideChk = root.querySelector("#oad-hide-used");
    if (hideChk) hideChk.addEventListener("change", function (e) { state.hideUsed = e.target.checked; syncExportPayload(); render(); });

    var addBtn = root.querySelector("#oad-add-used-btn");
    if (addBtn) {
      addBtn.addEventListener("click", function () {
        var sel = document.getElementById("oad-add-used-select");
        if (!sel || !sel.value) return;
        var g = state.data.golfers.find(function (x) { return x.key === sel.value; });
        if (g) toggleUsed(g.key, g.name, "Manual");
      });
    }
    var clearBtn = root.querySelector("#oad-clear-used-btn");
    if (clearBtn) {
      clearBtn.addEventListener("click", function () {
        state.usedKeys = {};
        savePersisted();
        recompute();
        render();
      });
    }
  }

  function handleRootClick(e) {
    var t = e.target;
    if (!t || !t.closest) return;

    var closeModal = t.closest("[data-oad-close-modal]");
    if (closeModal || t.id === "oad-drill-modal") {
      state.drillGolferIdx = null;
      render();
      return;
    }

    var stratBtn = t.closest("[data-oad-strategy]");
    if (stratBtn) {
      var nextStrat = stratBtn.getAttribute("data-oad-strategy");
      if (nextStrat === "ev" || nextStrat === "safer" || nextStrat === "upside") {
        state.strategy = nextStrat;
        savePersisted();
        recompute();
        render();
      }
      return;
    }

        var expBtn = t.closest("[data-oad-export]");
    if (expBtn) {
      e.preventDefault();
      triggerExport(expBtn.getAttribute("data-oad-export"));
      return;
    }

    var modeBtn = t.closest("[data-oad-mode]");
    if (modeBtn) {
      var nm = modeBtn.getAttribute("data-oad-mode");
      if (nm === "oad" || nm === "fantasy") {
        state.plannerMode = nm;
        render();
      }
      return;
    }

    var subBtn = t.closest("[data-oad-sub]");
    if (subBtn) {
      state.subTab = subBtn.getAttribute("data-oad-sub");
      render();
      return;
    }

    var togBtn = t.closest("[data-oad-toggle]");
    if (togBtn) {
      var k = togBtn.getAttribute("data-oad-toggle");
      if (k === "format") state.format = state.format === "points" ? "earnings" : "points";
      else state[k] = !state[k];
      savePersisted();
      recompute();
      render();
      return;
    }

    var sortTh = t.closest("[data-oad-sort]");
    if (sortTh) {
      var sk = sortTh.getAttribute("data-oad-sort");
      if (state.sortKey === sk) state.sortDir = state.sortDir === "desc" ? "asc" : "desc";
      else { state.sortKey = sk; state.sortDir = sk === "name" ? "asc" : "desc"; }
      syncExportPayload();
      render();
      return;
    }

    var drillBtn = t.closest("[data-oad-drill]");
    if (drillBtn) {
      state.drillGolferIdx = parseInt(drillBtn.getAttribute("data-oad-drill"), 10);
      render();
      return;
    }

    var useBtn = t.closest("[data-oad-use-key]");
    if (useBtn) {
      toggleUsed(
        useBtn.getAttribute("data-oad-use-key"),
        useBtn.getAttribute("data-oad-use-name"),
        useBtn.getAttribute("data-oad-use-ev")
      );
      return;
    }

    var remBtn = t.closest("[data-oad-remove-used]");
    if (remBtn) {
      toggleUsed(remBtn.getAttribute("data-oad-remove-used"));
      return;
    }
  }

  function loadData() {
    if (state.data) return Promise.resolve(state.data);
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

  function hideOadSection() {
    var sec = document.getElementById("main-section-oad");
    if (sec) { sec.classList.add("hidden"); sec.style.display = "none"; }
    document.querySelectorAll("[data-oad-tab]").forEach(function (b) {
      b.classList.remove("active", "border-b-2", "border-blue-600");
      if (!b.closest("#hub-bottom-nav")) b.classList.add("text-slate-500");
    });
  }

  function openOadTab() {
    injectStyles();
    for (var i = 0; i <= 4; i++) {
      var s = document.getElementById("main-section-" + i);
      if (s) { s.classList.add("hidden"); s.style.display = "none"; }
    }
    ["main-section-preview", "main-section-majors"].forEach(function (id) {
      var el = document.getElementById(id);
      if (el) { el.classList.add("hidden"); el.style.display = "none"; }
    });
    document.querySelectorAll(".nav-tab:not([data-oad-tab])").forEach(function (b) {
      b.classList.remove("active", "border-b-2", "border-blue-600");
      b.classList.add("text-slate-500");
    });
    document.querySelectorAll("#hub-bottom-nav button").forEach(function (b) { b.classList.remove("active"); });

    var sec = document.getElementById("main-section-oad");
    if (sec) { sec.classList.remove("hidden"); sec.style.display = "block"; }
    document.querySelectorAll("[data-oad-tab]").forEach(function (b) {
      b.classList.add("active");
      if (!b.closest("#hub-bottom-nav")) {
        b.classList.add("border-b-2", "border-blue-600");
        b.classList.remove("text-slate-500");
      }
    });
    try { window.scrollTo({ top: 0, behavior: "instant" }); } catch (e) { window.scrollTo(0, 0); }
    loadData();
  }

  function hookNav() {
    if (typeof window.switchMainTab === "function" && !window.switchMainTab.__oadWrapped) {
      var orig = window.switchMainTab;
      var wrapped = function () {
        hideOadSection();
        return orig.apply(this, arguments);
      };
      wrapped.__oadWrapped = true;
      window.switchMainTab = wrapped;
    }
    document.addEventListener("click", function (ev) {
      var t = ev.target;
      if (!t || !t.closest) return;
      if (t.closest("[data-preview-tab]")) {
        hideOadSection();
      } else if (t.closest("[data-oad-tab]")) {
        ev.preventDefault();
        openOadTab();
      }
    }, true);
  }

  function boot() {
    loadPersisted();
    injectStyles();
    hookNav();
    var root = document.getElementById("oad-root");
    if (root && !root.__oadBound) {
      root.__oadBound = true;
      root.addEventListener("click", handleRootClick);
    }
    window.hubOpenOadTab = openOadTab;
    // If loaded lazily because user just clicked the OAD tab, open immediately!
    if (window.__hubOadPendingOpen) {
      window.__hubOadPendingOpen = false;
      openOadTab();
    }
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
