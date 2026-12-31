/* NineToFive Fantasy Golf Hub — PGA DFS Lineup Builder Core (Pure JS, UMD)
 * Browser (window.PgaLineupBuilderCore) + Node.js (module.exports) for unit testing.
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.PgaLineupBuilderCore = factory();
  }
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  const ROSTER_SIZE = 6;
  const DEFAULT_SALARY_CAP = 50000;

  // ═════════════════════════════ Name & Import Helpers ═════════════════════════════

  function cmStripDiacritics(str) {
    try {
      return String(str || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "");
    } catch (e) {
      return String(str || "");
    }
  }

  function cmNameKey(name) {
    let s = cmStripDiacritics(name).trim();
    if (!s) return "";
    // Strip trailing DK ID e.g. "Scottie Scheffler (45162893)"
    s = s.replace(/\s*\(\d+\)\s*$/, "");
    // Flip "Last, First" -> "First Last"
    if (s.includes(",")) {
      const parts = s.split(",").map((p) => p.trim()).filter(Boolean);
      if (parts.length >= 2) s = parts.slice(1).join(" ") + " " + parts[0];
    }
    s = s.toLowerCase();
    s = s.replace(/\b(jr|sr|ii|iii|iv)\.?\b/g, " ");
    s = s.replace(/[^a-z0-9\s]/g, " ");
    return s.replace(/\s+/g, " ").trim();
  }

  function displayName(name) {
    let s = String(name || "").trim().replace(/\s*\(\d+\)\s*$/, "");
    if (s.includes(",")) {
      const parts = s.split(",").map((p) => p.trim()).filter(Boolean);
      if (parts.length >= 2) s = parts.slice(1).join(" ") + " " + parts[0];
    }
    return s;
  }

  function cmLastFirstKeys(name) {
    const k = cmNameKey(name);
    if (!k) return [];
    const tokens = k.split(" ");
    if (tokens.length < 2) return [k];
    const first = tokens[0];
    const last = tokens[tokens.length - 1];
    const out = [k, first + " " + last];
    if (first.length >= 1) out.push(first[0] + " " + last);
    return Array.from(new Set(out));
  }

  function buildSlateNameIndex(players) {
    const exact = new Map();
    const loose = new Map();
    (players || []).forEach((p) => {
      const nm = p.baseName || p.name || p.displayName || "";
      const k = cmNameKey(nm);
      if (k && !exact.has(k)) exact.set(k, p);
      cmLastFirstKeys(nm).forEach((lk) => {
        if (lk && !loose.has(lk)) loose.set(lk, p);
      });
    });
    return { exact, loose };
  }

  function matchImportNameToSlate(importName, slateIndex) {
    if (!importName || !slateIndex) return null;
    const k = cmNameKey(importName);
    if (k && slateIndex.exact.has(k)) return slateIndex.exact.get(k);
    const keys = cmLastFirstKeys(importName);
    for (let i = 0; i < keys.length; i++) {
      if (slateIndex.loose.has(keys[i])) return slateIndex.loose.get(keys[i]);
    }
    return null;
  }

  function pickRowField(row, names) {
    if (!row || typeof row !== "object") return undefined;
    const keys = Object.keys(row);
    for (let i = 0; i < names.length; i++) {
      if (row[names[i]] !== undefined && row[names[i]] !== "") return row[names[i]];
    }
    const lowerMap = {};
    keys.forEach((k) => { lowerMap[k.toLowerCase().trim()] = row[k]; });
    for (let i = 0; i < names.length; i++) {
      const v = lowerMap[names[i].toLowerCase().trim()];
      if (v !== undefined && v !== "") return v;
    }
    return undefined;
  }

  function stripCmMetaLines(text) {
    const lines = String(text || "").split(/\r?\n/);
    let start = 0;
    while (start < lines.length) {
      const t = lines[start].trim();
      if (!t || t.startsWith("#")) { start++; continue; }
      break;
    }
    return lines.slice(start).join("\n");
  }

  function parseCmNumeric(v) {
    if (v == null || v === "") return NaN;
    if (typeof v === "number") return Number.isFinite(v) ? v : NaN;
    const cleaned = String(v).replace(/[$,%\s]/g, "").trim();
    if (!cleaned || cleaned === "—" || cleaned === "-" || cleaned.toLowerCase() === "n/a") return NaN;
    const n = Number(cleaned);
    return Number.isFinite(n) ? n : NaN;
  }

  function extractProjectionFromRow(row, fieldN) {
    const directFp = parseCmNumeric(pickRowField(row, [
      "Projected FP", "Proj FP", "projFtps", "Proj FTPS", "Fantasy Points",
      "FP", "Projection", "Proj", "proj_points_total", "Points", "pts"
    ]));
    if (Number.isFinite(directFp) && directFp > 0) {
      return { fp: directFp, source: "fp" };
    }
    const rank = parseCmNumeric(pickRowField(row, ["Rank", "rank", "Model Rank", "925 Rank"]));
    if (Number.isFinite(rank) && rank >= 1) {
      const n = Math.max(20, fieldN || 100);
      const pct = Math.max(0, Math.min(1, 1 - (rank - 1) / Math.max(1, n - 1)));
      const fp = 52 + pct * 38;
      return { fp: Math.round(fp * 100) / 100, source: "rank" };
    }
    const score = parseCmNumeric(pickRowField(row, ["Score", "score", "Model Score", "Custom Score"]));
    if (Number.isFinite(score)) {
      const fp = Math.max(35, Math.min(115, 65 + (score - 50) * 0.45));
      return { fp: Math.round(fp * 100) / 100, source: "score" };
    }
    return null;
  }

  function parseTeeTimeMinutes(t) {
    if (!t) return null;
    const m = String(t).trim().match(/(\d{1,2}):(\d{2})(?::\d{2})?\s*(am|pm)?/i);
    if (!m) return null;
    let h = parseInt(m[1], 10);
    const min = parseInt(m[2], 10);
    const ap = (m[3] || "").toLowerCase();
    if (ap === "pm" && h !== 12) h += 12;
    if (ap === "am" && h === 12) h = 0;
    return h * 60 + min;
  }

  function inferWave(waveRaw, teetime) {
    const w = String(waveRaw || "").trim().toLowerCase();
    if (w === "am" || w === "early" || w === "1" || w === "am/pm") return "AM";
    if (w === "pm" || w === "late" || w === "0" || w === "pm/am") return "PM";
    const mins = parseTeeTimeMinutes(teetime);
    if (mins != null) return mins < 720 ? "AM" : "PM";
    return "";
  }

  // ═════════════════════════════ Variance & Ceiling/Floor Model ═════════════════════════════
  // Empirically calibrated multipliers matching the 10-year PGA Tour variance model:
  // - Time off widens spread: 1-3w=1.00, 4-6w=1.04, 7-10w=1.08, 10+w=1.11
  // - Consecutive starts tighten spread: 1-2=1.00, 3-4=0.97, 5+=0.96
  // - Golfer volatility blended in (or read directly if precomputed in one_and_done.json)

  function layoffMultiplier(weeksOff) {
    const w = Number(weeksOff);
    if (!Number.isFinite(w) || w <= 3) return 1.00;
    if (w <= 6) return 1.04;
    if (w <= 10) return 1.08;
    return 1.11;
  }

  function streakMultiplier(consecutiveStarts) {
    const s = Number(consecutiveStarts);
    if (!Number.isFinite(s) || s <= 2) return 1.00;
    if (s <= 4) return 0.97;
    return 0.96;
  }

  function computeVarianceProfile(player, fieldAvgSd) {
    const proj = Number(player.projectedFP || 0);
    const baseSd = Number(player.stdDev) > 0
      ? Number(player.stdDev)
      : Math.max(10, proj * 0.22);
    const refSd = Number(fieldAvgSd) > 0 ? Number(fieldAvgSd) : 19.5;

    let sdMult = 1.0;
    let reasonParts = [];

    if (Number.isFinite(Number(player.precomputedSdMult)) && Number(player.precomputedSdMult) > 0) {
      sdMult = Number(player.precomputedSdMult);
      if (player.layoffWeeks > 3) reasonParts.push(player.layoffWeeks + "w layoff");
      if (player.streakStarts >= 3) reasonParts.push(player.streakStarts + " straight");
    } else {
      const lMult = layoffMultiplier(player.layoffWeeks);
      const sMult = streakMultiplier(player.streakStarts);
      // Golfer-specific relative volatility from std_dev or finish spread
      let volMult = 1.0;
      if (Number(player.stdDev) > 0 && refSd > 0) {
        volMult = Math.max(0.88, Math.min(1.16, Number(player.stdDev) / refSd));
      } else if (Number(player.finishVolatility) > 0) {
        volMult = Math.max(0.90, Math.min(1.15, Number(player.finishVolatility)));
      }
      sdMult = Math.round(lMult * sMult * volMult * 1000) / 1000;
      if (lMult > 1.0) reasonParts.push(player.layoffWeeks + "w off");
      if (sMult < 1.0) reasonParts.push(player.streakStarts + " in a row");
    }

    const effSd = baseSd * sdMult;
    const floor = Math.max(0, Math.round((proj - 0.85 * effSd) * 10) / 10);
    const ceiling = Math.round((proj + 1.15 * effSd) * 10) / 10;
    const tier = sdMult >= 1.05 ? "High" : sdMult <= 0.96 ? "Low" : "Med";

    return {
      sdMult: Math.round(sdMult * 100) / 100,
      effectiveSd: Math.round(effSd * 10) / 10,
      projFloor: floor,
      projCeiling: ceiling,
      varianceTier: tier,
      varianceNote: reasonParts.join(" · ") || (tier + " vol"),
    };
  }

  function playerObjective(player, opts) {
    const mode = (opts && opts.optMode) || "balanced";
    const baseProj = Number(player.projectedFP || 0);
    let val = baseProj;
    if (mode === "ceiling") {
      val = Number.isFinite(player.projCeiling) ? (0.45 * baseProj + 0.55 * player.projCeiling) : baseProj * 1.15;
    } else if (mode === "floor") {
      const cutBonus = (Number(player.madeCut || 0) > 1 ? Number(player.madeCut) / 100 : Number(player.madeCut || 0)) * 8;
      val = (Number.isFinite(player.projFloor) ? (0.45 * baseProj + 0.55 * player.projFloor) : baseProj * 0.85) + cutBonus;
    }
    // Weather-edge wave boost
    const boostPct = Number((opts && opts.weatherBoostPct) || 0);
    const advWave = (opts && opts.advantagedWave) || "";
    if (boostPct > 0 && advWave && player.wave === advWave) {
      val *= (1 + boostPct / 100);
    }
    // User boost from Leverage & Waves or player pool
    if (player.boosted) {
      val *= 1.10;
    }
    return val;
  }

  // ═════════════════════════════ Constraint Checker ═════════════════════════════

  function lineupKey(golfers) {
    return golfers.map((g) => g.key || g.displayName).slice().sort().join("|");
  }

  function countOverlap(aKeys, bKeys) {
    let n = 0;
    for (let i = 0; i < aKeys.length; i++) {
      if (bKeys.has(aKeys[i])) n++;
    }
    return n;
  }

  function checkGroupRule(golfers, group) {
    if (!group || !group.players || !group.players.length) return true;
    const names = new Set(golfers.map((g) => g.displayName));
    if (group.conditionPlayer) {
      if (!names.has(group.conditionPlayer)) return true; // condition not triggered
    }
    let count = 0;
    for (let i = 0; i < group.players.length; i++) {
      if (names.has(group.players[i])) count++;
    }
    const req = Number(group.numPlayers || 0);
    if (group.type === "min") return count >= req;
    if (group.type === "max") return count <= req;
    if (group.type === "exact") return count === req;
    return true;
  }

  function checkWaveRule(golfers, waveRule, waveCount) {
    if (!waveRule || waveRule === "none") return true;
    let am = 0, pm = 0;
    for (let i = 0; i < golfers.length; i++) {
      if (golfers[i].wave === "AM") am++;
      else if (golfers[i].wave === "PM") pm++;
    }
    const req = Number(waveCount || 4);
    if (waveRule === "same_wave") return am === golfers.length || pm === golfers.length;
    if (waveRule === "min_am") return am >= req;
    if (waveRule === "min_pm") return pm >= req;
    if (waveRule === "max_am") return am <= req;
    if (waveRule === "max_pm") return pm <= req;
    if (waveRule === "balanced") return am === 3 && pm === 3;
    return true;
  }

  function checkLineupConstraints(golfers, cfg, activeGroups, forcedSet, prevKeySets) {
    if (!golfers || golfers.length !== ROSTER_SIZE) return false;
    let sal = 0, own = 0, levCount = 0;
    const seen = new Set();
    const levThresh = cfg.leverageThreshold != null ? Number(cfg.leverageThreshold) : 3.0;
    for (let i = 0; i < golfers.length; i++) {
      const g = golfers[i];
      const k = g.key || g.displayName;
      if (seen.has(k)) return false;
      seen.add(k);
      sal += g.salary;
      own += g.ownership;
      if ((g.leverage || 0) >= levThresh) levCount++;
    }
    if (sal > cfg.maxSalary || sal < cfg.minSalary) return false;
    if (own > cfg.maxTotalOwnership || own < cfg.minTotalOwnership) return false;
    if (cfg.minLeveragePlayers > 0 && levCount < cfg.minLeveragePlayers) return false;
    if (!checkWaveRule(golfers, cfg.waveRule, cfg.waveCount)) return false;
    if (forcedSet && forcedSet.size > 0) {
      for (const fk of forcedSet) {
        if (!seen.has(fk)) return false;
      }
    }
    if (activeGroups && activeGroups.length > 0) {
      for (let i = 0; i < activeGroups.length; i++) {
        if (!checkGroupRule(golfers, activeGroups[i])) return false;
      }
    }
    // Min unique check against ALL previous lineups
    const minUnique = Math.max(1, Math.min(ROSTER_SIZE - 1, Number(cfg.minUnique || 1)));
    const maxOverlap = ROSTER_SIZE - minUnique;
    if (prevKeySets && prevKeySets.length > 0) {
      const arr = Array.from(seen);
      for (let i = 0; i < prevKeySets.length; i++) {
        if (countOverlap(arr, prevKeySets[i]) > maxOverlap) return false;
      }
    }
    return true;
  }

  function scoreLineup(golfers, cfg) {
    let totalSalary = 0, totalPoints = 0, totalCeiling = 0, totalFloor = 0, totalOwnership = 0, sumCut = 0, totalLev = 0;
    let am = 0, pm = 0;
    for (let i = 0; i < golfers.length; i++) {
      const g = golfers[i];
      totalSalary += g.salary;
      totalPoints += g.projectedFP;
      totalCeiling += (Number.isFinite(g.projCeiling) ? g.projCeiling : g.projectedFP);
      totalFloor += (Number.isFinite(g.projFloor) ? g.projFloor : g.projectedFP);
      totalOwnership += g.ownership;
      const mc = Number(g.madeCut || 0);
      sumCut += (mc > 1 ? mc / 100 : mc);
      totalLev += (g.leverage || 0);
      if (g.wave === "AM") am++;
      else if (g.wave === "PM") pm++;
    }
    return {
      golfers: golfers.slice().sort((a, b) => b.salary - a.salary),
      totalSalary,
      totalPoints: Math.round(totalPoints * 100) / 100,
      totalCeiling: Math.round(totalCeiling * 100) / 100,
      totalFloor: Math.round(totalFloor * 100) / 100,
      totalOwnership: Math.round(totalOwnership * 100) / 100,
      avgMadeCutPct: Math.round((sumCut / golfers.length) * 1000) / 10,
      totalLeverage: Math.round(totalLev * 10) / 10,
      amCount: am,
      pmCount: pm,
      waveSplit: am + pm > 0 ? (am + " AM / " + pm + " PM") : "—",
    };
  }

  function exposureMaxAllowed(player, targetN, globalMaxPct) {
    const pMax = player.maxExposure != null ? Number(player.maxExposure) : 100;
    const effPct = Math.min(pMax, Number(globalMaxPct != null ? globalMaxPct : 100));
    if (effPct <= 0) return 0;
    return Math.max(1, Math.floor((effPct / 100) * targetN));
  }

  // Deterministic PRNG option (for reproducible unit tests)
  function makeRng(seed) {
    if (seed == null) return Math.random;
    let s = seed >>> 0;
    return function () {
      s = (s * 1664525 + 1013904223) >>> 0;
      return s / 4294967296;
    };
  }

  // ═════════════════════════════ Fast Single-Lineup Solver ═════════════════════════════
  // Constructs a valid 6-golfer lineup maximizing objective + noise, respecting all constraints,
  // then runs 1-swap hill-climbing to polish the lineup to near-optimal!

  function solveSingleLineup(pool, cfg, activeGroups, forcedKeys, prevKeySets, rng, randomness, playerCounts, targetN, currentGenerated) {
    const n = pool.length;
    if (n < ROSTER_SIZE) return null;

    const remaining = Math.max(1, targetN - currentGenerated);
    const progress = targetN > 0 ? currentGenerated / targetN : 0;

    // Score every eligible player once for this iteration
    const scored = new Array(n);
    for (let i = 0; i < n; i++) {
      const p = pool[i];
      let obj = playerObjective(p, cfg);
      // Randomness noise for diversity
      if (randomness > 0) {
        obj *= (1 + (rng() - 0.5) * 2 * randomness);
      }
      // Soft min-exposure urgency boost
      const minReq = p.locked ? targetN : Math.ceil(((p.minExposure || 0) / 100) * targetN);
      const curCnt = playerCounts[p.displayName] || 0;
      if (curCnt < minReq) {
        const urgency = (minReq - curCnt) / remaining;
        const boost = Math.min(1.4, 0.65 * urgency * (1 + progress));
        obj *= (1 + boost);
      }
      // Tiny salary tie-breaker
      obj += p.salary / 1000000;
      scored[i] = { p, obj, valueRatio: obj / Math.max(1000, p.salary) };
    }

    const byObj = scored.slice().sort((a, b) => b.obj - a.obj);
    const bySalAsc = scored.slice().sort((a, b) => a.p.salary - b.p.salary);

    // Precompute cheapest k salaries for fast feasibility pruning
    const minSalSum = [0];
    for (let k = 1; k <= ROSTER_SIZE; k++) {
      minSalSum[k] = minSalSum[k - 1] + (bySalAsc[k - 1] ? bySalAsc[k - 1].p.salary : 99999);
    }

    // Seed with forced players (locked + min-exposure hard-forced)
    const forcedSet = new Set(forcedKeys || []);
    const base = [];
    const baseKeys = new Set();
    let baseSal = 0;
    for (let i = 0; i < byObj.length; i++) {
      const p = byObj[i].p;
      const k = p.key || p.displayName;
      if (forcedSet.has(k) || p.locked) {
        if (!baseKeys.has(k)) {
          base.push(p);
          baseKeys.add(k);
          baseSal += p.salary;
        }
      }
    }
    if (base.length > ROSTER_SIZE || baseSal > cfg.maxSalary) return null;

    // Seed unconditional min/exact groups AND conditional min/exact groups whose conditionPlayer is already locked/in base
    const baseDisplayNames = new Set(base.map((g) => g.displayName));
    const seedGroups = (activeGroups || []).filter((g) =>
      (!g.conditionPlayer || baseDisplayNames.has(g.conditionPlayer)) &&
      (g.type === "min" || g.type === "exact") && g.numPlayers > 0
    );
    const maxGroups = (activeGroups || []).filter((g) => (g.type === "max" || g.type === "exact") && g.players && g.players.length)
      .map((g) => ({ ...g, pSet: new Set(g.players) }));
    // Determine if same_wave or balanced wave rule needs wave-filtered candidates
    let targetWave = "";
    if (cfg.waveRule === "same_wave") {
      const amCount = byObj.filter((x) => x.p.wave === "AM").length;
      const pmCount = byObj.filter((x) => x.p.wave === "PM").length;
      if (base.some((g) => g.wave === "AM")) targetWave = "AM";
      else if (base.some((g) => g.wave === "PM")) targetWave = "PM";
      else if (amCount >= ROSTER_SIZE && pmCount >= ROSTER_SIZE) targetWave = rng() < 0.5 ? "AM" : "PM";
      else if (amCount >= ROSTER_SIZE) targetWave = "AM";
      else if (pmCount >= ROSTER_SIZE) targetWave = "PM";
      else return null;
    }

    const candidates = targetWave ? byObj.filter((x) => x.p.wave === targetWave) : byObj;
    if (candidates.length < ROSTER_SIZE) return null;

    // Helper: build one candidate lineup greedily with randomized top-K sampling
    function buildCandidate(topK) {
      const chosen = base.slice();
      const chosenKeys = new Set(baseKeys);
      let sal = baseSal;

      const violatesMaxGroup = (p) => {
        if (!maxGroups.length) return false;
        for (let mi = 0; mi < maxGroups.length; mi++) {
          const mg = maxGroups[mi];
          if (!mg.pSet.has(p.displayName)) continue;
          if (mg.conditionPlayer && !chosen.some((g) => g.displayName === mg.conditionPlayer)) continue;
          let cnt = 0;
          for (let ci = 0; ci < chosen.length; ci++) {
            if (mg.pSet.has(chosen[ci].displayName)) cnt++;
          }
          if (cnt + 1 > Number(mg.numPlayers || 0)) return true;
        }
        return false;
      };

      const tryAdd = (p) => {
        const k = p.key || p.displayName;
        if (chosenKeys.has(k)) return false;
        const slotsLeftAfter = ROSTER_SIZE - chosen.length - 1;
        if (sal + p.salary + minSalSum[slotsLeftAfter] > cfg.maxSalary) return false;
        if (violatesMaxGroup(p)) return false;
        chosen.push(p);
        chosenKeys.add(k);
        sal += p.salary;
        return true;
      };

      // 1) Satisfy unconditional & triggered conditional min/exact groups first
      for (let gi = 0; gi < seedGroups.length && chosen.length < ROSTER_SIZE; gi++) {
        const g = seedGroups[gi];
        const gSet = new Set(g.players);
        let have = chosen.filter((p) => gSet.has(p.displayName)).length;
        if (have < g.numPlayers) {
          const gCands = candidates.filter((x) => gSet.has(x.p.displayName) && !chosenKeys.has(x.p.key || x.p.displayName));
          const poolCopy = gCands.slice();
          let guardG = 0;
          while (have < g.numPlayers && chosen.length < ROSTER_SIZE && poolCopy.length && guardG < 20) {
            guardG++;
            const kLim = topK <= 1 ? 1 : Math.min(poolCopy.length, Math.max(topK, 8));
            const idx = kLim <= 1 ? 0 : Math.floor(rng() * kLim);
            const picked = poolCopy.splice(idx, 1)[0];
            if (tryAdd(picked.p)) have++;
          }
        }
      }

      // 2) Satisfy minLeveragePlayers if set
      if (cfg.minLeveragePlayers > 0 && chosen.length < ROSTER_SIZE) {
        const levThresh = cfg.leverageThreshold != null ? Number(cfg.leverageThreshold) : 3.0;
        let haveLev = chosen.filter((p) => (p.leverage || 0) >= levThresh).length;
        if (haveLev < cfg.minLeveragePlayers) {
          const lCands = candidates.filter((x) => (x.p.leverage || 0) >= levThresh && !chosenKeys.has(x.p.key || x.p.displayName));
          for (let j = 0; j < lCands.length && haveLev < cfg.minLeveragePlayers && chosen.length < ROSTER_SIZE; j++) {
            if (tryAdd(lCands[j].p)) haveLev++;
          }
        }
      }

      // 3) Satisfy wave minimums (min_am, min_pm, balanced)
      if ((cfg.waveRule === "min_am" || cfg.waveRule === "min_pm" || cfg.waveRule === "balanced") && chosen.length < ROSTER_SIZE) {
        const wantAm = cfg.waveRule === "min_am" ? Number(cfg.waveCount || 4) : cfg.waveRule === "balanced" ? 3 : 0;
        const wantPm = cfg.waveRule === "min_pm" ? Number(cfg.waveCount || 4) : cfg.waveRule === "balanced" ? 3 : 0;
        let haveAm = chosen.filter((p) => p.wave === "AM").length;
        let havePm = chosen.filter((p) => p.wave === "PM").length;
        if (haveAm < wantAm) {
          const wCands = candidates.filter((x) => x.p.wave === "AM" && !chosenKeys.has(x.p.key || x.p.displayName));
          for (let j = 0; j < wCands.length && haveAm < wantAm && chosen.length < ROSTER_SIZE; j++) {
            if (tryAdd(wCands[j].p)) haveAm++;
          }
        }
        if (havePm < wantPm) {
          const wCands = candidates.filter((x) => x.p.wave === "PM" && !chosenKeys.has(x.p.key || x.p.displayName));
          for (let j = 0; j < wCands.length && havePm < wantPm && chosen.length < ROSTER_SIZE; j++) {
            if (tryAdd(wCands[j].p)) havePm++;
          }
        }
      }

      // 4) Fill remaining slots from top-K feasible candidates
      let guard = 0;
      while (chosen.length < ROSTER_SIZE && guard < 40) {
        guard++;
        const slotsLeftAfter = ROSTER_SIZE - chosen.length - 1;
        const maxAllowSal = cfg.maxSalary - sal - minSalSum[slotsLeftAfter];
        const feasible = [];
        for (let i = 0; i < candidates.length && feasible.length < topK; i++) {
          const p = candidates[i].p;
          const k = p.key || p.displayName;
          if (chosenKeys.has(k)) continue;
          if (p.salary > maxAllowSal) continue;
          if (violatesMaxGroup(p)) continue;
          if (cfg.waveRule === "balanced") {
            const am = chosen.filter((g) => g.wave === "AM").length;
            const pm = chosen.filter((g) => g.wave === "PM").length;
            if (p.wave === "AM" && am >= 3) continue;
            if (p.wave === "PM" && pm >= 3) continue;
          }
          feasible.push(p);
        }
        if (!feasible.length) break;
        const pickIdx = topK <= 1 ? 0 : Math.floor(Math.pow(rng(), 1.6) * feasible.length);
        tryAdd(feasible[pickIdx]);
      }
      return chosen.length === ROSTER_SIZE ? chosen : null;
    }

    // Try a handful of randomized constructions, pick the best valid one, and hill-climb with 1-swaps
    const objMap = new Map();
    scored.forEach((x) => objMap.set(x.p.key || x.p.displayName, x.obj));
    const sumObj = (arr) => arr.reduce((s, g) => s + (objMap.get(g.key || g.displayName) || 0), 0);

    let best = null;
    let bestScore = -Infinity;
    const tries = prevKeySets.length > 0 ? 18 : 10;

    for (let t = 0; t < tries; t++) {
      const topK = t === 0 ? 1 : (t < 6 ? 4 : 10);
      const cand = buildCandidate(topK);
      if (!cand) continue;
      if (!checkLineupConstraints(cand, cfg, activeGroups, forcedSet, prevKeySets)) continue;
      const sc = sumObj(cand);
      if (sc > bestScore) {
        best = cand;
        bestScore = sc;
      }
    }

    if (!best) return null;

    // 1-swap local search to improve objective while maintaining ALL constraints
    let improved = true;
    let passes = 0;
    while (improved && passes < 4) {
      improved = false;
      passes++;
      const curKeys = new Set(best.map((g) => g.key || g.displayName));
      for (let slot = 0; slot < ROSTER_SIZE; slot++) {
        const out = best[slot];
        const outKey = out.key || out.displayName;
        if (forcedSet.has(outKey) || out.locked) continue;
        const outObj = objMap.get(outKey) || 0;
        // Scan top 35 candidates for a better valid swap
        const limit = Math.min(candidates.length, 35);
        for (let ci = 0; ci < limit; ci++) {
          const inp = candidates[ci].p;
          const inKey = inp.key || inp.displayName;
          if (curKeys.has(inKey)) continue;
          if (candidates[ci].obj <= outObj + 1e-6) break;
          const next = best.slice();
          next[slot] = inp;
          if (checkLineupConstraints(next, cfg, activeGroups, forcedSet, prevKeySets)) {
            curKeys.delete(outKey);
            curKeys.add(inKey);
            best = next;
            bestScore = sumObj(best);
            improved = true;
            break;
          }
        }
      }
    }

    return best;
  }

  // ═════════════════════════════ Main Optimizer Entry ═════════════════════════════

  function generateLineups(players, options) {
    const opts = options || {};
    const cfg = {
      numLineups: Math.max(1, Math.min(500, Number(opts.numLineups || 20))),
      maxSalary: Number(opts.maxSalary != null ? opts.maxSalary : DEFAULT_SALARY_CAP),
      minSalary: Number(opts.minSalary != null ? opts.minSalary : 40000),
      maxTotalOwnership: Number(opts.maxTotalOwnership != null ? opts.maxTotalOwnership : 500),
      minTotalOwnership: Number(opts.minTotalOwnership != null ? opts.minTotalOwnership : 0),
      globalMaxExposure: Number(opts.globalMaxExposure != null ? opts.globalMaxExposure : 100),
      minProjectedFP: Number(opts.minProjectedFP || 0),
      minUnique: Math.max(1, Math.min(5, Number(opts.minUnique || 1))),
      optMode: opts.optMode || "balanced",
      waveRule: opts.waveRule || "none",
      waveCount: Number(opts.waveCount || 4),
      weatherBoostPct: Number(opts.weatherBoostPct || 0),
      advantagedWave: opts.advantagedWave || "",
      minLeveragePlayers: Math.max(0, Math.min(6, Number(opts.minLeveragePlayers || 0))),
      leverageThreshold: opts.leverageThreshold != null ? Number(opts.leverageThreshold) : 3.0,
      randomness: opts.randomness != null ? Number(opts.randomness) : 0.16,
      groups: Array.isArray(opts.groups) ? opts.groups : [],
      seed: opts.seed != null ? opts.seed : null,
    };

    const rng = makeRng(cfg.seed);
    const eligibleAll = (players || []).filter((p) =>
      !p.excluded &&
      Number(p.salary) > 0 &&
      Number(p.projectedFP) >= cfg.minProjectedFP
    );

    if (eligibleAll.length < ROSTER_SIZE) {
      return { lineups: [], log: ["Need at least 6 eligible golfers to build lineups."], playerCounts: {} };
    }

    const targetN = cfg.numLineups;
    const playerCounts = {};
    eligibleAll.forEach((p) => { playerCounts[p.displayName] = 0; });

    const generated = [];
    const prevKeySets = [];
    const seenExact = new Set();
    const log = [];

    const hardGroups = cfg.groups.filter((g) => Number(g.percentage) === 100);
    const partialGroups = cfg.groups
      .filter((g) => Number(g.percentage) > 0 && Number(g.percentage) < 100)
      .map((g) => ({ ...g, num: Math.floor((targetN * Number(g.percentage)) / 100), generated: 0 }));

    let totalPartial = partialGroups.reduce((s, g) => s + g.num, 0);
    if (totalPartial > targetN && totalPartial > 0) {
      const scale = targetN / totalPartial;
      partialGroups.forEach((g) => { g.num = Math.floor(g.num * scale); });
    }

    function getAvailablePool(forcedKeys) {
      const fSet = new Set(forcedKeys || []);
      return eligibleAll.filter((p) => {
        const k = p.key || p.displayName;
        if (fSet.has(k) || p.locked) return true;
        const cap = exposureMaxAllowed(p, targetN, cfg.globalMaxExposure);
        return (playerCounts[p.displayName] || 0) < cap;
      });
    }

    function acceptLineup(golfers) {
      if (!golfers || golfers.length !== ROSTER_SIZE) return false;
      const key = lineupKey(golfers);
      if (seenExact.has(key)) return false;
      for (let i = 0; i < golfers.length; i++) {
        const g = golfers[i];
        if (!g.locked) {
          const cap = exposureMaxAllowed(g, targetN, cfg.globalMaxExposure);
          if ((playerCounts[g.displayName] || 0) >= cap) return false;
        }
      }
      seenExact.add(key);
      prevKeySets.push(new Set(golfers.map((g) => g.key || g.displayName)));
      golfers.forEach((g) => { playerCounts[g.displayName] = (playerCounts[g.displayName] || 0) + 1; });
      generated.push(scoreLineup(golfers, cfg));
      return true;
    }

    function buildBatch(countNeeded, extraGroup, label) {
      let built = 0;
      let fails = 0;
      const maxFails = Math.max(120, countNeeded * 12);
      const groupsNow = extraGroup ? hardGroups.concat([extraGroup]) : hardGroups;
      let tempMinSal = cfg.minSalary;
      let curRand = cfg.randomness;

      while (built < countNeeded && generated.length < targetN && fails < maxFails) {
        // Check if any player needs hard-forcing to hit minExposure
        const rem = targetN - generated.length;
        const forced = [];
        for (let i = 0; i < eligibleAll.length; i++) {
          const p = eligibleAll[i];
          if (p.locked) { forced.push(p.key || p.displayName); continue; }
          const minReq = Math.ceil(((p.minExposure || 0) / 100) * targetN);
          const cur = playerCounts[p.displayName] || 0;
          if (minReq > cur && (minReq - cur) >= rem) {
            forced.push(p.key || p.displayName);
          }
        }
        const localCfg = tempMinSal === cfg.minSalary ? cfg : { ...cfg, minSalary: tempMinSal };
        const pool = getAvailablePool(forced);
        const solved = solveSingleLineup(
          pool, localCfg, groupsNow, forced, prevKeySets, rng,
          generated.length === 0 ? 0 : curRand,
          playerCounts, targetN, generated.length
        );
        if (solved && acceptLineup(solved)) {
          built++;
          fails = 0;
          tempMinSal = cfg.minSalary;
          curRand = cfg.randomness;
        } else {
          fails++;
          if (fails % 3 === 0) curRand = Math.min(0.65, curRand + 0.06);
          if (fails % 6 === 0 && tempMinSal > 0) tempMinSal = Math.max(0, tempMinSal - 1500);
        }
      }
      if (label) log.push(label + ": " + built + "/" + countNeeded + " lineups.");
      return built;
    }

    // 1) Partial groups
    for (let i = 0; i < partialGroups.length; i++) {
      partialGroups[i].generated = buildBatch(partialGroups[i].num, partialGroups[i], "Group " + (i + 1));
    }

    // 2) Remaining lineups
    const remTarget = targetN - generated.length;
    if (remTarget > 0) {
      buildBatch(remTarget, null, "");
    }

    if (generated.length < targetN) {
      log.push("Generated " + generated.length + " of " + targetN + " requested lineups under current constraints.");
    }

    // Sort by primary objective metric descending
    generated.sort((a, b) => {
      if (cfg.optMode === "ceiling") return b.totalCeiling - a.totalCeiling;
      if (cfg.optMode === "floor") return b.totalFloor - a.totalFloor;
      return b.totalPoints - a.totalPoints;
    });

    return { lineups: generated, log, playerCounts };
  }

  // ═════════════════════════════ GPP Tiered Builder ═════════════════════════════

  const CLASSIC_GPP_TIERS = [
    { minSal: 10000, maxSal: 15000, minCount: 1, maxCount: 2 },
    { minSal: 8500, maxSal: 9900, minCount: 1, maxCount: 2 },
    { minSal: 7200, maxSal: 8400, minCount: 1, maxCount: 3 },
    { minSal: 5000, maxSal: 7100, minCount: 1, maxCount: 2 },
  ];

  const CHALKIEST_GPP_TIERS = [
    { minSal: 9500, maxSal: 15000, minCount: 2, maxCount: 3 },
    { minSal: 7500, maxSal: 9400, minCount: 2, maxCount: 3 },
    { minSal: 5000, maxSal: 7400, minCount: 1, maxCount: 2 },
  ];

  function generateGPPTieredLineups(players, options) {
    const opts = options || {};
    const tiers = Array.isArray(opts.tiers) && opts.tiers.length ? opts.tiers : CLASSIC_GPP_TIERS;
    const leaveMoney = Math.max(0, Number(opts.leaveMoney || 0));
    const maxSalary = Math.max(30000, DEFAULT_SALARY_CAP - leaveMoney);
    const minSalary = Math.max(30000, maxSalary - 6000);
    const eligible = (players || []).filter((p) => !p.excluded && Number(p.salary) > 0);

    // Translate salary tiers into hard 100% min & max groups!
    const tierGroups = [];
    tiers.forEach((t, idx) => {
      const inTier = eligible.filter((p) => p.salary >= Number(t.minSal) && p.salary <= Number(t.maxSal));
      const names = inTier.map((p) => p.displayName);
      if (Number(t.minCount) > 0) {
        tierGroups.push({
          type: "min",
          numPlayers: Number(t.minCount),
          players: names,
          percentage: 100,
          _tierIdx: idx,
        });
      }
      if (Number(t.maxCount) < ROSTER_SIZE) {
        tierGroups.push({
          type: "max",
          numPlayers: Number(t.maxCount),
          players: names,
          percentage: 100,
          _tierIdx: idx,
        });
      }
    });

    return generateLineups(eligible, {
      ...opts,
      maxSalary,
      minSalary: opts.minSalary != null ? opts.minSalary : minSalary,
      groups: (opts.groups || []).concat(tierGroups),
      randomness: opts.randomness != null ? opts.randomness : 0.22,
    });
  }

  // ═════════════════════════════ Custom Variations / Pivots ═════════════════════════════

  function generateVariations(baseLineup, allPlayers, options) {
    const opts = options || {};
    if (!baseLineup || baseLineup.length !== ROSTER_SIZE) {
      return { variations: [], log: ["Base lineup must have exactly 6 golfers."] };
    }
    const numVariations = Math.max(1, Math.min(300, Number(opts.numVariations || 50)));
    const numSwaps = Math.max(1, Math.min(5, Number(opts.numSwaps || 1)));
    const salaryTolerance = Math.max(200, Number(opts.salaryTolerance || 1500));
    const maxSalary = Number(opts.maxSalary || DEFAULT_SALARY_CAP);
    const pivotMap = opts.pivotMap || {}; // baseDisplayName -> Set/Array of pivot displayNames
    const pivotOnly = opts.pivotOnly !== false;
    const rng = makeRng(opts.seed != null ? opts.seed : null);

    const eligible = (allPlayers || []).filter((p) => !p.excluded && Number(p.salary) > 0);
    const byName = new Map(eligible.map((p) => [p.displayName, p]));
    const baseKey = lineupKey(baseLineup);
    const seen = new Set([baseKey]);
    const variations = [];

    // Build swap pool for each base slot
    const slotPools = baseLineup.map((bg) => {
      const configured = pivotMap[bg.displayName];
      const configuredArr = configured ? Array.from(configured) : [];
      if (configuredArr.length > 0) {
        return configuredArr.map((n) => byName.get(n)).filter(Boolean);
      }
      if (pivotOnly && Object.keys(pivotMap).some((k) => (pivotMap[k] && Array.from(pivotMap[k]).length > 0))) {
        return []; // user chose pivot-only and didn't configure pivots for this slot
      }
      return eligible.filter((p) =>
        p.displayName !== bg.displayName &&
        Math.abs(p.salary - bg.salary) <= salaryTolerance
      );
    });

    const swappableSlots = [];
    slotPools.forEach((pool, idx) => { if (pool.length > 0) swappableSlots.push(idx); });
    if (swappableSlots.length < numSwaps) {
      return {
        variations: [],
        log: ["Only " + swappableSlots.length + " base slot(s) have eligible pivots (need " + numSwaps + "). Add more pivots or increase salary tolerance."],
      };
    }

    // For 1-swap, enumerate all valid combinations deterministically first for full coverage
    if (numSwaps === 1) {
      const allCands = [];
      for (let si = 0; si < swappableSlots.length; si++) {
        const slot = swappableSlots[si];
        const baseNames = new Set(baseLineup.map((g, i) => (i === slot ? "" : g.displayName)));
        const pool = slotPools[slot];
        for (let pi = 0; pi < pool.length; pi++) {
          const repl = pool[pi];
          if (baseNames.has(repl.displayName)) continue;
          const cand = baseLineup.slice();
          cand[slot] = repl;
          const sal = cand.reduce((s, g) => s + g.salary, 0);
          if (sal > maxSalary) continue;
          const k = lineupKey(cand);
          if (seen.has(k)) continue;
          seen.add(k);
          const sc = scoreLineup(cand, opts);
          sc.swapped = [{ out: baseLineup[slot].displayName, in: repl.displayName }];
          allCands.push(sc);
        }
      }
      allCands.sort((a, b) => b.totalPoints - a.totalPoints);
      return { variations: allCands.slice(0, numVariations), log: [] };
    }

    // For multi-swap (2..5), sample randomized multi-slot swaps
    const maxAttempts = numVariations * 60;
    let attempts = 0;
    while (variations.length < numVariations && attempts < maxAttempts) {
      attempts++;
      // Pick numSwaps distinct slots from swappableSlots
      const pickedSlots = [];
      const avail = swappableSlots.slice();
      for (let k = 0; k < numSwaps && avail.length; k++) {
        const idx = Math.floor(rng() * avail.length);
        pickedSlots.push(avail.splice(idx, 1)[0]);
      }
      const cand = baseLineup.slice();
      const used = new Set(cand.map((g, i) => (pickedSlots.includes(i) ? "" : g.displayName)));
      const swapped = [];
      let ok = true;
      for (let k = 0; k < pickedSlots.length; k++) {
        const slot = pickedSlots[k];
        const pool = slotPools[slot].filter((p) => !used.has(p.displayName));
        if (!pool.length) { ok = false; break; }
        const repl = pool[Math.floor(rng() * pool.length)];
        cand[slot] = repl;
        used.add(repl.displayName);
        swapped.push({ out: baseLineup[slot].displayName, in: repl.displayName });
      }
      if (!ok) continue;
      const sal = cand.reduce((s, g) => s + g.salary, 0);
      if (sal > maxSalary) continue;
      const key = lineupKey(cand);
      if (seen.has(key)) continue;
      seen.add(key);
      const sc = scoreLineup(cand, opts);
      sc.swapped = swapped;
      variations.push(sc);
    }

    variations.sort((a, b) => b.totalPoints - a.totalPoints);
    return { variations, log: variations.length < numVariations ? ["Found " + variations.length + " unique valid variations."] : [] };
  }

  // ═════════════════════════════ Portfolio Exposure Summary ═════════════════════════════

  function computeExposureSummary(lineups, players) {
    const total = (lineups || []).length;
    if (!total) {
      return { totalLineups: 0, rows: [], avgSalary: 0, avgPoints: 0, avgCeiling: 0, avgFloor: 0, avgOwnership: 0, amPct: 0, pmPct: 0 };
    }
    const counts = new Map();
    const byName = new Map((players || []).map((p) => [p.displayName, p]));
    let sumSal = 0, sumPts = 0, sumCeil = 0, sumFlr = 0, sumOwn = 0, amSlots = 0, pmSlots = 0;

    lineups.forEach((lu) => {
      sumSal += lu.totalSalary || 0;
      sumPts += lu.totalPoints || 0;
      sumCeil += lu.totalCeiling || 0;
      sumFlr += lu.totalFloor || 0;
      sumOwn += lu.totalOwnership || 0;
      (lu.golfers || []).forEach((g) => {
        counts.set(g.displayName, (counts.get(g.displayName) || 0) + 1);
        if (g.wave === "AM") amSlots++;
        else if (g.wave === "PM") pmSlots++;
      });
    });

    const rows = [];
    counts.forEach((cnt, name) => {
      const p = byName.get(name) || {};
      const expPct = Math.round((cnt / total) * 1000) / 10;
      const fieldOwn = Number(p.ownership || 0);
      rows.push({
        displayName: name,
        baseName: p.baseName || name,
        salary: p.salary || 0,
        wave: p.wave || "",
        varianceTier: p.varianceTier || "Med",
        count: cnt,
        exposurePct: expPct,
        fieldOwnership: Math.round(fieldOwn * 10) / 10,
        leverageDelta: Math.round((expPct - fieldOwn) * 10) / 10,
        minExposure: Number(p.minExposure || 0),
        maxExposure: p.maxExposure != null ? Number(p.maxExposure) : 100,
      });
    });
    rows.sort((a, b) => b.exposurePct - a.exposurePct || b.leverageDelta - a.leverageDelta);

    const totalWaveSlots = amSlots + pmSlots;
    return {
      totalLineups: total,
      rows,
      avgSalary: Math.round(sumSal / total),
      avgPoints: Math.round((sumPts / total) * 10) / 10,
      avgCeiling: Math.round((sumCeil / total) * 10) / 10,
      avgFloor: Math.round((sumFlr / total) * 10) / 10,
      avgOwnership: Math.round((sumOwn / total) * 10) / 10,
      amPct: totalWaveSlots > 0 ? Math.round((amSlots / totalWaveSlots) * 1000) / 10 : 0,
      pmPct: totalWaveSlots > 0 ? Math.round((pmSlots / totalWaveSlots) * 1000) / 10 : 0,
    };
  }

  // ═════════════════════════════ DraftKings CSV Exports ═════════════════════════════

  function csvCell(v) {
    const s = String(v == null ? "" : v);
    return /[",\r\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
  }

  function formatDkPlayerCell(g) {
    if (g.siteNameId && /\(\d+\)$/.test(String(g.siteNameId).trim())) {
      return String(g.siteNameId).trim();
    }
    const id = g.draftableId || g.playerId || "";
    const nm = g.baseName || displayName(g.displayName);
    return id && /^\d+$/.test(String(id).trim()) ? nm + " (" + String(id).trim() + ")" : nm;
  }

  function buildDkUploadCsv(lineups) {
    const lines = ["G,G,G,G,G,G"];
    (lineups || []).forEach((lu) => {
      const cells = (lu.golfers || []).slice(0, 6).map((g) => csvCell(formatDkPlayerCell(g)));
      while (cells.length < 6) cells.push("");
      lines.push(cells.join(","));
    });
    return lines.join("\n");
  }

  function buildLateSwapCsv(lineups) {
    const lines = ["Entry ID,Contest Name,Contest ID,Entry Fee,G,G,G,G,G,G,Waves,R1 Tee Times,Salary,Proj FP"];
    (lineups || []).forEach((lu, idx) => {
      const gs = (lu.golfers || []).slice(0, 6);
      const dkCells = gs.map((g) => csvCell(formatDkPlayerCell(g)));
      while (dkCells.length < 6) dkCells.push("");
      const tees = gs.map((g) => (g.baseName || g.displayName) + ": " + (g.teetime || "TBD")).join(" | ");
      lines.push([
        "", "", "", "",
        ...dkCells,
        csvCell(lu.waveSplit || ""),
        csvCell(tees),
        lu.totalSalary || 0,
        (lu.totalPoints || 0).toFixed(2),
      ].join(","));
    });
    return lines.join("\n");
  }

  function buildDetailedLineupsCsv(lineups) {
    const lines = ["Lineup #,G1,G2,G3,G4,G5,G6,Salary,Proj FP,Ceiling,Floor,Ownership %,Avg Cut %,Waves"];
    (lineups || []).forEach((lu, idx) => {
      const gs = (lu.golfers || []).slice(0, 6).map((g) => csvCell(formatDkPlayerCell(g)));
      while (gs.length < 6) gs.push("");
      lines.push([
        idx + 1,
        ...gs,
        lu.totalSalary || 0,
        (lu.totalPoints || 0).toFixed(2),
        (lu.totalCeiling || 0).toFixed(2),
        (lu.totalFloor || 0).toFixed(2),
        (lu.totalOwnership || 0).toFixed(1),
        (lu.avgMadeCutPct || 0).toFixed(1),
        csvCell(lu.waveSplit || ""),
      ].join(","));
    });
    return lines.join("\n");
  }

  return {
    ROSTER_SIZE,
    DEFAULT_SALARY_CAP,
    CLASSIC_GPP_TIERS,
    CHALKIEST_GPP_TIERS,
    cmStripDiacritics,
    cmNameKey,
    displayName,
    cmLastFirstKeys,
    buildSlateNameIndex,
    matchImportNameToSlate,
    pickRowField,
    stripCmMetaLines,
    parseCmNumeric,
    extractProjectionFromRow,
    parseTeeTimeMinutes,
    inferWave,
    layoffMultiplier,
    streakMultiplier,
    computeVarianceProfile,
    playerObjective,
    checkGroupRule,
    checkWaveRule,
    checkLineupConstraints,
    scoreLineup,
    exposureMaxAllowed,
    generateLineups,
    generateGPPTieredLineups,
    generateVariations,
    computeExposureSummary,
    formatDkPlayerCell,
    buildDkUploadCsv,
    buildLateSwapCsv,
    buildDetailedLineupsCsv,
  };
});
