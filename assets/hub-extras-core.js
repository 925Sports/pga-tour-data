/* NineToFive Fantasy Golf Hub — Pick'em Slip Builder, DFS Leverage & Weather-Wave Stacks, Creator Export.
 * Lazy-loaded by the small bootstrap at the end of index.html the first time the user opens
 * Betting, DFS or the Upcoming Event Preview. Nothing here runs on the protected tabs
 * (Cheat Sheet, Course History, Key Stats, Recent Form, Custom Model) unless one of those
 * sections is opened. Pure math lives in HubExtrasCore so it can be unit tested in Node.
 */
(function (root) {
  "use strict";

  // ───────────────────────────── Payout tables (standard, no boosts / discounts) ─────────────────────────────
  // PrizePicks base payouts (Power Play / Flex Play), published payout table as of Dec 2026.
  // PrizePicks notes payouts can be adjusted by pick difficulty (e.g. discounted / boosted lines),
  // so the multiplier shown in the app before submitting is the final word.
  // Flex is keyed by number of misses: { 0: all correct, 1: one miss, 2: two misses }.
  const PRIZEPICKS_POWER = { 2: 3, 3: 6, 4: 10, 5: 20, 6: 37.5 };
  const PRIZEPICKS_FLEX = {
    2: { 0: 2, 1: 0.5 },
    3: { 0: 3, 1: 1 },
    4: { 0: 6, 1: 1.5 },
    5: { 0: 10, 1: 2, 2: 0.4 },
    6: { 0: 25, 1: 2, 2: 0.4 },
  };
  // Underdog Pick'em standard / flex payouts (flex table as of the Nov 2026 update).
  const UNDERDOG_STANDARD = { 2: 3.5, 3: 6.5, 4: 12, 5: 20, 6: 35 };
  const UNDERDOG_FLEX = {
    3: { 0: 3.25, 1: 1.09 },
    4: { 0: 7.2, 1: 1.2 },
    5: { 0: 10, 1: 2.5 },
    6: { 0: 25, 1: 2.6, 2: 0.25 },
  };
  const PAYOUTS = {
    PrizePicks: { power: PRIZEPICKS_POWER, flex: PRIZEPICKS_FLEX, powerLabel: "Power Play", flexLabel: "Flex Play" },
    Underdog: { power: UNDERDOG_STANDARD, flex: UNDERDOG_FLEX, powerLabel: "Standard", flexLabel: "Flex" },
  };

  // Per-stat spread used to turn "projection vs line" into a hit probability (logistic approx).
  const STAT_SIGMA = [
    [/birdie/i, 1.7],
    [/bogey/i, 1.3],
    [/\bpars?\b/i, 1.8],
    [/fairway/i, 2.1],
    [/green/i, 2.3],
    [/finish|position/i, 9.0],
    [/stroke/i, 2.9],
  ];
  function sigmaFor(stat) {
    for (const [re, s] of STAT_SIGMA) if (re.test(String(stat || ""))) return s;
    return 2.0;
  }

  // ───────────────────────────── Name helpers ─────────────────────────────
  function stripAccents(s) {
    return String(s || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  }
  /** Canonical key: "Scheffler, Scottie" and "Scottie Scheffler" -> "scottie scheffler". */
  function nameKey(n) {
    let s = stripAccents(n).toLowerCase().replace(/\(.*?\)/g, "").trim();
    if (s.includes(",")) {
      const [last, first] = s.split(",");
      s = (first || "").trim() + " " + (last || "").trim();
    }
    return s.replace(/[^a-z+ ]/g, " ").replace(/\s+/g, " ").trim();
  }
  function displayName(n) {
    const s = String(n || "").trim();
    if (!s.includes(",") || s.includes("+")) return s;
    const [last, first] = s.split(",");
    return ((first || "").trim() + " " + (last || "").trim()).trim();
  }
  function num(v) {
    if (v == null) return null;
    const s = String(v).replace(/[%,$\s]/g, "");
    if (s === "" || /^n\/?a$/i.test(s)) return null;
    const x = Number(s);
    return Number.isFinite(x) ? x : null;
  }

  // ───────────────────────────── Hit probability ─────────────────────────────
  /** P(over) from projection vs line. Integer lines on count stats can push. */
  function overProb(proj, line, stat) {
    if (proj == null || line == null) return null;
    const sigma = sigmaFor(stat);
    const logistic = (z) => 1 / (1 + Math.exp(-1.35 * z));
    const isInt = Math.abs(line - Math.round(line)) < 1e-6;
    const isCount = !/stroke|finish|position/i.test(String(stat || ""));
    if (isInt && isCount) {
      const pOver = 1 - logistic((line + 0.5 - proj) / sigma);
      const pUnder = logistic((line - 0.5 - proj) / sigma);
      const push = Math.max(0, 1 - pOver - pUnder);
      return { over: pOver, under: pUnder, push };
    }
    const p = logistic((proj - line) / sigma);
    return { over: p, under: 1 - p, push: 0 };
  }

  // ───────────────────────────── Slip math ─────────────────────────────
  /** Distribution of the number of winning legs (independent legs), Poisson-binomial DP. */
  function hitsDistribution(probs) {
    let dist = [1];
    for (const p of probs) {
      const next = new Array(dist.length + 1).fill(0);
      for (let k = 0; k < dist.length; k++) {
        next[k] += dist[k] * (1 - p);
        next[k + 1] += dist[k] * p;
      }
      dist = next;
    }
    return dist;
  }

  function payoutTable(platform, mode, n) {
    const t = PAYOUTS[platform] || PAYOUTS.PrizePicks;
    if (mode === "flex") return t.flex[n] || null;
    return t.power[n] != null ? { 0: t.power[n] } : null;
  }

  /**
   * Evaluate a slip. legs: [{ hit, platform }]. Returns combined hit prob (all legs hit),
   * expected return multiple, EV %, and the payout ladder used.
   */
  function evaluateSlip(legs, platform, mode) {
    const n = legs.length;
    const probs = legs.map((l) => Math.max(0.01, Math.min(0.99, Number(l.hit) || 0)));
    const combined = probs.reduce((a, b) => a * b, 1);
    const table = payoutTable(platform, mode, n);
    if (!table || n < 2 || n > 6) {
      return { n, combined, ev: null, expectedReturn: null, table: null, cashProb: null };
    }
    const dist = hitsDistribution(probs);
    let er = 0;
    let cash = 0;
    for (let k = 0; k <= n; k++) {
      const misses = n - k;
      const pay = table[misses] || 0;
      er += dist[k] * pay;
      if (pay > 0) cash += dist[k];
    }
    return { n, combined, ev: (er - 1) * 100, expectedReturn: er, table, cashProb: cash, dist };
  }

  /** Correlation flags: same player, same tee-time wave, same weather window (tee times within 60 min). */
  function correlationFlags(legs) {
    const flags = [];
    for (let i = 0; i < legs.length; i++) {
      for (let j = i + 1; j < legs.length; j++) {
        const a = legs[i], b = legs[j];
        if (nameKey(a.player) === nameKey(b.player)) {
          flags.push({ type: "player", a: i, b: j, text: "Same player: " + displayName(a.player) + " (" + a.stat + " + " + b.stat + ") — outcomes move together" });
          continue;
        }
        if (a.wave && b.wave && a.wave === b.wave) {
          const close = a.teeMin != null && b.teeMin != null && Math.abs(a.teeMin - b.teeMin) <= 60;
          flags.push({
            type: close ? "window" : "wave", a: i, b: j,
            text: displayName(a.player) + " + " + displayName(b.player) + ": same " + a.wave + " tee-time wave" + (close ? " / weather window" : ""),
          });
        }
      }
    }
    return flags;
  }

  function legId(l) {
    return [nameKey(l.player), String(l.stat || "").toLowerCase(), l.platform, l.side, l.line].join("|");
  }

  /**
   * Auto-build: search combinations of 2..6 legs (one leg per player+stat) and rank by EV.
   * candidates should be the best side per player/stat/platform.
   */
  function autoBuildSlips(candidates, platform, mode, opts) {
    opts = opts || {};
    const topN = opts.topN || 5;
    const poolSize = opts.poolSize || 16;
    const maxLegs = Math.min(6, opts.maxLegs || 6);
    let pool = candidates.filter((c) => c.platform === platform && c.hit != null);
    // one leg per player+stat (best hit)
    const best = new Map();
    pool.forEach((c) => {
      const k = nameKey(c.player) + "|" + String(c.stat).toLowerCase();
      if (!best.has(k) || best.get(k).hit < c.hit) best.set(k, c);
    });
    pool = [...best.values()].sort((a, b) => b.hit - a.hit).slice(0, poolSize);
    const results = [];
    const cur = [];
    const usedPlayerStat = new Set();
    function rec(start) {
      if (cur.length >= 2) {
        const ev = evaluateSlip(cur, platform, mode);
        if (ev.ev != null) results.push({ legs: cur.slice(), eval: ev, platform, mode });
      }
      if (cur.length >= maxLegs) return;
      for (let i = start; i < pool.length; i++) {
        const c = pool[i];
        const k = nameKey(c.player) + "|" + String(c.stat).toLowerCase();
        if (usedPlayerStat.has(k)) continue;
        // avoid two legs on the same player in auto slips (correlated)
        if (cur.some((x) => nameKey(x.player) === nameKey(c.player))) continue;
        cur.push(c);
        rec(i + 1);
        cur.pop();
      }
    }
    rec(0);
    results.sort((a, b) => b.eval.ev - a.eval.ev || b.eval.combined - a.eval.combined);
    // de-duplicate slips that share all but nothing — keep diverse: skip slips identical in legs
    const out = [];
    const seen = new Set();
    for (const r of results) {
      const key = r.legs.map(legId).sort().join(";");
      if (seen.has(key)) continue;
      seen.add(key);
      out.push(r);
      if (out.length >= topN) break;
    }
    return out;
  }

  // ───────────────────────────── DFS leverage ─────────────────────────────
  /**
   * Transparent projected-ownership model (used only when no ownership feed covers a golfer):
   *   popularity = 0.40·salaryPct + 0.35·rank925Pct + 0.25·formPct
   * where each *Pct is the golfer's percentile in the pool (1 = highest salary / best 925 rank /
   * best recent-form value). Raw weights w = exp(2.2·popularity) are scaled so ownership sums to
   * 600% (six roster spots × 100%). Golfers missing an input get the pool median percentile.
   */
  const OWN_MODEL = { salary: 0.40, rank925: 0.35, form: 0.25, steepness: 2.2, totalOwn: 600 };
  function percentiles(values, higherIsBetter) {
    const idx = values.map((v, i) => [v, i]).filter((x) => x[0] != null && Number.isFinite(x[0]));
    const out = new Array(values.length).fill(null);
    if (idx.length <= 1) { idx.forEach((x) => (out[x[1]] = 0.5)); return out; }
    idx.sort((a, b) => (higherIsBetter ? a[0] - b[0] : b[0] - a[0]));
    idx.forEach((x, r) => { out[x[1]] = r / (idx.length - 1); });
    return out;
  }
  function modelOwnership(pool) {
    const sp = percentiles(pool.map((p) => p.salary), true);
    const rp = percentiles(pool.map((p) => p.rank925), false);
    const fp = percentiles(pool.map((p) => p.form), true);
    const med = (arr) => { const v = arr.filter((x) => x != null).sort((a, b) => a - b); return v.length ? v[Math.floor(v.length / 2)] : 0.5; };
    const ms = med(sp), mr = med(rp), mf = med(fp);
    const w = pool.map((_, i) => {
      const pop = OWN_MODEL.salary * (sp[i] ?? ms) + OWN_MODEL.rank925 * (rp[i] ?? mr) + OWN_MODEL.form * (fp[i] ?? mf);
      return Math.exp(OWN_MODEL.steepness * pop);
    });
    const tot = w.reduce((a, b) => a + b, 0) || 1;
    return w.map((x) => (OWN_MODEL.totalOwn * x) / tot);
  }

  /**
   * 925 Model optimal % — share of the top 1% of salary-cap-legal 6-golfer lineups (ranked by
   * 925 projected points) that include each golfer. Exact enumeration for pools ≤ 40 golfers,
   * seeded sampling above that. pool: [{ salary, points }].
   */
  function optimalPct(pool, opts) {
    opts = opts || {};
    const spots = opts.spots || 6;
    const cap = opts.cap || 50000;
    const n = pool.length;
    const counts = new Array(n).fill(0);
    const top = []; // min-heap of {score, idx[]}
    const keep = Math.max(25, opts.keep || 0);
    let evaluated = 0;
    const heapPush = (score, idx) => {
      if (top.length < keep) {
        top.push({ score, idx });
        let i = top.length - 1;
        while (i > 0) { const p = (i - 1) >> 1; if (top[p].score <= top[i].score) break; [top[p], top[i]] = [top[i], top[p]]; i = p; }
      } else if (score > top[0].score) {
        top[0] = { score, idx };
        let i = 0;
        for (;;) {
          const l = 2 * i + 1, r = l + 1; let m = i;
          if (l < top.length && top[l].score < top[m].score) m = l;
          if (r < top.length && top[r].score < top[m].score) m = r;
          if (m === i) break;
          [top[m], top[i]] = [top[i], top[m]]; i = m;
        }
      }
    };
    if (n < spots) return { pct: counts, lineups: 0, evaluated: 0 };
    if (n <= 40) {
      const idx = new Array(spots);
      const rec = (start, depth, sal, pts) => {
        if (depth === spots) {
          evaluated++;
          if (sal <= cap) heapPush(pts, idx.slice());
          return;
        }
        for (let i = start; i <= n - (spots - depth); i++) {
          idx[depth] = i;
          rec(i + 1, depth + 1, sal + pool[i].salary, pts + pool[i].points);
        }
      };
      // keep top 1% of legal lineups; unknown until done, so keep a generous buffer then trim
      // Use a two-pass approach: collect all legal scores is heavy; instead keep top K with K large.
      const savedKeep = keep;
      void savedKeep;
      // temporarily keep up to 20000 best lineups
      const maxKeep = 20000;
      const topAll = [];
      const pushAll = (score, ids) => {
        if (topAll.length < maxKeep) {
          topAll.push({ score, idx: ids });
          let i = topAll.length - 1;
          while (i > 0) { const p = (i - 1) >> 1; if (topAll[p].score <= topAll[i].score) break; [topAll[p], topAll[i]] = [topAll[i], topAll[p]]; i = p; }
        } else if (score > topAll[0].score) {
          topAll[0] = { score, idx: ids };
          let i = 0;
          for (;;) {
            const l = 2 * i + 1, r = l + 1; let m = i;
            if (l < topAll.length && topAll[l].score < topAll[m].score) m = l;
            if (r < topAll.length && topAll[r].score < topAll[m].score) m = r;
            if (m === i) break;
            [topAll[m], topAll[i]] = [topAll[i], topAll[m]]; i = m;
          }
        }
      };
      let legal = 0;
      const rec2 = (start, depth, sal, pts) => {
        if (depth === spots) {
          evaluated++;
          if (sal <= cap) { legal++; pushAll(pts, idx.slice()); }
          return;
        }
        for (let i = start; i <= n - (spots - depth); i++) {
          idx[depth] = i;
          rec2(i + 1, depth + 1, sal + pool[i].salary, pts + pool[i].points);
        }
      };
      rec2(0, 0, 0, 0);
      topAll.sort((a, b) => b.score - a.score);
      const k = Math.max(25, Math.round(legal * 0.01));
      const chosen = topAll.slice(0, Math.min(k, topAll.length));
      chosen.forEach((t) => t.idx.forEach((i) => counts[i]++));
      return { pct: counts.map((c) => (chosen.length ? (100 * c) / chosen.length : 0)), lineups: chosen.length, legal, evaluated, method: "exact" };
    }
    // seeded sampling for large pools
    let seed = 925;
    const rnd = () => { seed = (seed * 1664525 + 1013904223) >>> 0; return seed / 4294967296; };
    const samples = [];
    for (let s = 0; s < 60000; s++) {
      const set = new Set();
      while (set.size < spots) set.add(Math.floor(rnd() * n));
      const ids = [...set];
      const sal = ids.reduce((a, i) => a + pool[i].salary, 0);
      if (sal > cap) continue;
      samples.push({ score: ids.reduce((a, i) => a + pool[i].points, 0), idx: ids });
    }
    samples.sort((a, b) => b.score - a.score);
    const k = Math.max(25, Math.round(samples.length * 0.01));
    const chosen = samples.slice(0, k);
    chosen.forEach((t) => t.idx.forEach((i) => counts[i]++));
    return { pct: counts.map((c) => (chosen.length ? (100 * c) / chosen.length : 0)), lineups: chosen.length, legal: samples.length, evaluated: 60000, method: "sampled" };
  }

  /** Leverage score = 925 Model optimal % − projected ownership (percentage points). */
  function leverageRows(pool) {
    const modeled = modelOwnership(pool);
    const opt = optimalPct(pool);
    return pool.map((p, i) => {
      const feed = p.ownFeed != null && p.ownFeed > 0 ? p.ownFeed : null;
      const own = feed != null ? feed : modeled[i];
      const optimal = opt.pct[i];
      return Object.assign({}, p, {
        own, ownSource: feed != null ? "feed" : "model", modelOwn: modeled[i],
        optimal, leverage: optimal - own,
      });
    });
  }

  // ───────────────────────────── Weather waves ─────────────────────────────
  function parseHour(t) {
    const m = String(t || "").trim().match(/^(\d{1,2})(?::(\d{2}))?\s*(AM|PM)?/i);
    if (!m) return null;
    let h = Number(m[1]);
    const mi = Number(m[2] || 0);
    const ap = (m[3] || "").toUpperCase();
    if (ap === "PM" && h < 12) h += 12;
    if (ap === "AM" && h === 12) h = 0;
    return h * 60 + mi;
  }
  /** Scoring-environment strokes added by conditions (mirrors the props weather model). */
  function weatherStrokes(wx) {
    if (!wx || wx.wind == null) return null;
    const wind = wx.wind, gust = wx.gust || 0, rain = wx.rain || 0, temp = wx.temp;
    const wEff = wind + 0.25 * Math.max(0, gust - wind);
    let strokes = wEff <= 8 ? -0.10 * (8 - wEff) / 8 : 0.085 * (wEff - 8);
    if (rain >= 0.05) strokes += Math.min(0.45, 0.15 + 0.6 * rain);
    if (temp != null && temp < 50) strokes += Math.min(0.40, 0.03 * (50 - temp));
    return Math.max(-0.15, Math.min(1.8, strokes));
  }
  /** rows: hourly forecast [{date, time, temp, rain, wind, gust}] -> per-day AM / PM summaries. */
  function waveWeather(rows) {
    const days = {};
    rows.forEach((r) => {
      const mins = parseHour(r.time);
      if (mins == null) return;
      const h = mins / 60;
      let wave = null;
      if (h >= 7 && h < 12) wave = "AM";
      else if (h >= 12 && h < 18) wave = "PM";
      if (!wave) return;
      days[r.date] = days[r.date] || { AM: [], PM: [] };
      days[r.date][wave].push(r);
    });
    const avg = (arr, k) => { const v = arr.map((x) => x[k]).filter((x) => x != null); return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null; };
    const out = [];
    Object.keys(days).forEach((d) => {
      const summ = (arr) => {
        if (!arr.length) return null;
        const wx = { wind: avg(arr, "wind"), gust: avg(arr, "gust"), rain: arr.reduce((a, x) => a + (x.rain || 0), 0), temp: avg(arr, "temp") };
        return Object.assign(wx, { strokes: weatherStrokes(wx) });
      };
      const am = summ(days[d].AM), pm = summ(days[d].PM);
      if (!am || !pm) return;
      const diff = pm.strokes - am.strokes; // >0 → PM tougher → AM advantage
      out.push({ date: d, AM: am, PM: pm, advantage: Math.abs(diff) < 0.08 ? "" : diff > 0 ? "AM" : "PM", diff });
    });
    return out;
  }

  const Core = {
    PAYOUTS, PRIZEPICKS_POWER, PRIZEPICKS_FLEX, UNDERDOG_STANDARD, UNDERDOG_FLEX, OWN_MODEL,
    nameKey, displayName, num, sigmaFor, overProb, hitsDistribution, payoutTable, evaluateSlip,
    correlationFlags, legId, autoBuildSlips, modelOwnership, optimalPct, leverageRows,
    parseHour, weatherStrokes, waveWeather, percentiles,
  };
  root.HubExtrasCore = Core;
  if (typeof module !== "undefined" && module.exports) module.exports = Core;
})(typeof window !== "undefined" ? window : globalThis);
