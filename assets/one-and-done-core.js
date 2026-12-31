/* NineToFive Fantasy Golf Hub — One and Done core math & Hungarian solver.
 * Pure, dependency-free, lazy-loaded only when the One & Done tab is opened.
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.HubOadCore = factory();
  }
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  function solveAssignmentMax(scoreMatrix) {
    var nRows = scoreMatrix.length;
    if (!nRows) return [];
    var nCols = scoreMatrix[0].length;
    if (!nCols) return [];

    var transposed = false;
    var mat = scoreMatrix;
    if (nRows > nCols) {
      mat = [];
      for (var c = 0; c < nCols; c++) {
        var row = new Array(nRows);
        for (var r = 0; r < nRows; r++) row[r] = scoreMatrix[r][c];
        mat.push(row);
      }
      var tmp = nRows;
      nRows = nCols;
      nCols = tmp;
      transposed = true;
    }

    var maxVal = 0;
    for (var i = 0; i < nRows; i++) {
      for (var j = 0; j < nCols; j++) {
        if (mat[i][j] > maxVal) maxVal = mat[i][j];
      }
    }

    var cost = new Array(nRows);
    for (var i2 = 0; i2 < nRows; i2++) {
      var crow = new Array(nCols);
      for (var j2 = 0; j2 < nCols; j2++) crow[j2] = maxVal - mat[i2][j2];
      cost[i2] = crow;
    }

    var u = new Array(nRows + 1).fill(0);
    var v = new Array(nCols + 1).fill(0);
    var p = new Array(nCols + 1).fill(0);
    var way = new Array(nCols + 1).fill(0);

    for (var r1 = 1; r1 <= nRows; r1++) {
      p[0] = r1;
      var j0 = 0;
      var minv = new Array(nCols + 1).fill(Infinity);
      var used = new Array(nCols + 1).fill(false);
      do {
        used[j0] = true;
        var i0 = p[j0];
        var delta = Infinity;
        var j1 = 0;
        var rc = cost[i0 - 1];
        var ui0 = u[i0];
        for (var j3 = 1; j3 <= nCols; j3++) {
          if (!used[j3]) {
            var cur = rc[j3 - 1] - ui0 - v[j3];
            if (cur < minv[j3]) {
              minv[j3] = cur;
              way[j3] = j0;
            }
            if (minv[j3] < delta) {
              delta = minv[j3];
              j1 = j3;
            }
          }
        }
        for (var j4 = 0; j4 <= nCols; j4++) {
          if (used[j4]) {
            u[p[j4]] += delta;
            v[j4] -= delta;
          } else {
            minv[j4] -= delta;
          }
        }
        j0 = j1;
      } while (p[j0] !== 0);

      do {
        var jNext = way[j0];
        p[j0] = p[jNext];
        j0 = jNext;
      } while (j0 !== 0);
    }

    var pairs = [];
    for (var j5 = 1; j5 <= nCols; j5++) {
      if (p[j5] > 0) {
        var rr = p[j5] - 1;
        var cc = j5 - 1;
        pairs.push(transposed ? [cc, rr] : [rr, cc]);
      }
    }
    pairs.sort(function (a, b) { return a[0] - b[0]; });
    return pairs;
  }

  function eventMultiplier(ev, opts) {
    return opts && opts.majorsDouble && ev.is_major ? 2 : 1;
  }

  function cellValue(golfer, evIdx, ev, opts) {
    var mult = eventMultiplier(ev, opts);
    if (opts && opts.format === "points") {
      return ((golfer.pts && golfer.pts[evIdx]) || 0) * 0.1 * mult;
    }
    return ((golfer.ev && golfer.ev[evIdx]) || 0) * 100 * mult;
  }

  function cellVarMult(golfer, evIdx) {
    if (golfer.vm && golfer.vm[evIdx] != null) return golfer.vm[evIdx] / 100;
    if (evIdx === 0 && golfer.now && golfer.now.vm != null) return Number(golfer.now.vm);
    return 1.0;
  }

  function varLabel(vm) {
    if (vm <= 0.965) return "Low";
    if (vm >= 1.045) return "High";
    return "Med";
  }

  function cellFloor(golfer, evIdx, ev, opts) {
    var mult = eventMultiplier(ev, opts);
    if (opts && opts.format === "points") {
      if (evIdx === 0 && golfer.now && golfer.now.fl_pts != null) return Number(golfer.now.fl_pts) * mult;
      var evUsd = ((golfer.ev && golfer.ev[evIdx]) || 0) * 100;
      var flUsd = ((golfer.fl && golfer.fl[evIdx]) || 0) * 1000;
      var ptsVal = ((golfer.pts && golfer.pts[evIdx]) || 0) * 0.1;
      return evUsd > 0 ? (ptsVal * (flUsd / evUsd) * mult) : 0;
    }
    if (evIdx === 0 && golfer.now && golfer.now.fl != null) return Number(golfer.now.fl) * mult;
    return ((golfer.fl && golfer.fl[evIdx]) || 0) * 1000 * mult;
  }

  function cellCeil(golfer, evIdx, ev, opts) {
    var mult = eventMultiplier(ev, opts);
    if (opts && opts.format === "points") {
      if (evIdx === 0 && golfer.now && golfer.now.ce_pts != null) return Number(golfer.now.ce_pts) * mult;
      var evUsd = ((golfer.ev && golfer.ev[evIdx]) || 0) * 100;
      var ceUsd = ((golfer.ce && golfer.ce[evIdx]) || 0) * 1000;
      var ptsVal = ((golfer.pts && golfer.pts[evIdx]) || 0) * 0.1;
      return evUsd > 0 ? (ptsVal * (ceUsd / evUsd) * mult) : ptsVal * 3.0 * mult;
    }
    if (evIdx === 0 && golfer.now && golfer.now.ce != null) return Number(golfer.now.ce) * mult;
    return ((golfer.ce && golfer.ce[evIdx]) || 0) * 1000 * mult;
  }

  function cellStrategyValue(golfer, evIdx, ev, opts) {
    var baseVal = cellValue(golfer, evIdx, ev, opts);
    var strat = (opts && opts.strategy) || "ev";
    if (strat === "safer") {
      var fl = cellFloor(golfer, evIdx, ev, opts);
      var vm = Math.max(0.75, cellVarMult(golfer, evIdx));
      var cutBonus = (evIdx === 0 && golfer.now && golfer.now.cut != null)
        ? (0.70 + 0.30 * (Number(golfer.now.cut) / 100))
        : 1.0;
      return ((0.72 * baseVal + 0.28 * fl) / Math.pow(vm, 1.85)) * cutBonus;
    }
    if (strat === "upside") {
      var ce = cellCeil(golfer, evIdx, ev, opts);
      var vmU = Math.max(0.75, cellVarMult(golfer, evIdx));
      return (0.45 * baseVal + 0.55 * ce) * Math.pow(vmU, 0.35);
    }
    return baseVal;
  }

  function cellPlayProb(golfer, evIdx) {
    return ((golfer.p && golfer.p[evIdx]) || 0) / 1000;
  }

  function computePlan(data, rawOpts) {
    var opts = Object.assign(
      {
        usedKeys: {},
        majorsDouble: false,
        format: "earnings",
        strategy: "ev", // "ev" | "safer" | "upside"
        includePlayoffs: true,
        includeOppositeTeam: false,
      },
      rawOpts || {}
    );

    var events = (data && data.events) || [];
    var golfers = (data && data.golfers) || [];
    var usedKeys = opts.usedKeys || {};

    // Filter active events according to contest settings (always keep index 0 as current/next event)
    var activeEventIndices = [];
    for (var ei = 0; ei < events.length; ei++) {
      var ev = events[ei];
      if (ei > 0) {
        if (!opts.includePlayoffs && ev.tier === "playoff") continue;
        if (!opts.includeOppositeTeam && (ev.is_opposite || ev.is_team)) continue;
      }
      activeEventIndices.push(ei);
    }

    // Available golfers (not marked as used)
    var availGolferIndices = [];
    for (var gi = 0; gi < golfers.length; gi++) {
      if (!usedKeys[golfers[gi].key]) availGolferIndices.push(gi);
    }

    // Solve optimal season path over activeEventIndices x availGolferIndices
    var scoreMatrix = activeEventIndices.map(function (evIdx) {
      var ev = events[evIdx];
      return availGolferIndices.map(function (gIdx) {
        var g = golfers[gIdx];
        var p = cellPlayProb(g, evIdx);
        var val = cellStrategyValue(g, evIdx, ev, opts);
        return p * val;
      });
    });

    var pairs = solveAssignmentMax(scoreMatrix);
    var optimalByEvent = {};
    var optimalEventByGolfer = {};
    var seasonPath = [];
    var totalWeightedVal = 0;
    var totalRawVal = 0;

    for (var k = 0; k < pairs.length; k++) {
      var aRow = pairs[k][0];
      var aCol = pairs[k][1];
      var realEvIdx = activeEventIndices[aRow];
      var realGIdx = availGolferIndices[aCol];
      var evObj = events[realEvIdx];
      var gObj = golfers[realGIdx];
      var pVal = cellPlayProb(gObj, realEvIdx);
      var rawVal = cellValue(gObj, realEvIdx, evObj, opts);
      var wVal = pVal * rawVal;
      totalWeightedVal += wVal;
      totalRawVal += rawVal;

      var step = {
        event_idx: realEvIdx,
        event: evObj,
        golfer_idx: realGIdx,
        golfer: gObj,
        play_prob: pVal,
        val: rawVal,
        weighted_val: wVal,
        win_pct: ((gObj.w && gObj.w[realEvIdx]) || 0) / 100,
        top10_pct: ((gObj.t10 && gObj.t10[realEvIdx]) || 0) / 10,
        floor_val: cellFloor(gObj, realEvIdx, evObj, opts),
        ceil_val: cellCeil(gObj, realEvIdx, evObj, opts),
        var_mult: cellVarMult(gObj, realEvIdx),
        var_label: varLabel(cellVarMult(gObj, realEvIdx)),
        wks_off: (gObj.wk && gObj.wk[realEvIdx] != null) ? gObj.wk[realEvIdx] : (realEvIdx === 0 && gObj.now ? gObj.now.wks_off : 0),
        streak: (gObj.st && gObj.st[realEvIdx] != null) ? gObj.st[realEvIdx] : (realEvIdx === 0 && gObj.now ? gObj.now.streak : 1),
      };
      seasonPath.push(step);
      optimalByEvent[realEvIdx] = step;
      optimalEventByGolfer[realGIdx] = realEvIdx;
    }

    // Compute dynamic This Week metrics for all golfers under current settings
    var currEvIdx = activeEventIndices.length ? activeEventIndices[0] : 0;
    var currEv = events[currEvIdx];
    var thisWeekRows = golfers.map(function (g, gi) {
      var isUsed = !!usedKeys[g.key];
      var pNow = currEv ? cellPlayProb(g, currEvIdx) : 0;
      var currVal = currEv ? cellValue(g, currEvIdx, currEv, opts) : 0;
      var currStratVal = currEv ? cellStrategyValue(g, currEvIdx, currEv, opts) : 0;
      var currFloor = currEv ? cellFloor(g, currEvIdx, currEv, opts) : 0;
      var currCeil = currEv ? cellCeil(g, currEvIdx, currEv, opts) : 0;
      var currVm = currEv ? cellVarMult(g, currEvIdx) : 1.0;

      var futureSpots = [];
      var futureWeightedSum = 0;
      var probNoBetter = 1.0;
      var highValSpots = 0;

      for (var ai = 1; ai < activeEventIndices.length; ai++) {
        var fIdx = activeEventIndices[ai];
        var fEv = events[fIdx];
        var fp = cellPlayProb(g, fIdx);
        var fVal = cellValue(g, fIdx, fEv, opts);
        var fStrat = cellStrategyValue(g, fIdx, fEv, opts);
        var fw = fp * fStrat;
        futureWeightedSum += fw;
        if (fp >= 0.15) {
          futureSpots.push({
            event_idx: fIdx,
            short_name: fEv.short_name,
            tier: fEv.tier,
            is_major: fEv.is_major,
            play_prob: fp,
            val: fVal,
            weighted_val: fw,
          });
        }
        if (fw >= currStratVal * 1.10 && fp >= 0.25) {
          probNoBetter *= (1 - fp);
        }
        if (fp >= 0.40 && fw >= Math.max(currStratVal * 0.90, 1)) {
          highValSpots += 1;
        }
      }

      futureSpots.sort(function (a, b) { return b.weighted_val - a.weighted_val; });
      var bestFutureVal = futureSpots.length ? futureSpots[0].weighted_val : 0;
      var ratio = bestFutureVal > 1 ? currStratVal / bestFutureVal : 9.99;
      var tag = ratio >= 0.85 || bestFutureVal <= 1 ? "Use Now" : ratio >= 0.50 ? "Consider" : "Save";
      var denom = currStratVal + futureWeightedSum;
      var futureShare = denom > 0 ? (100 * futureWeightedSum) / denom : 0;
      var betterProb = 100 * (1 - probNoBetter);
      var oadScore = currStratVal * pNow * (0.40 + 0.60 * Math.min(ratio, 1.25));

      return {
        golfer_idx: gi,
        golfer: g,
        is_used: isUsed,
        is_optimal_now: optimalEventByGolfer[gi] === currEvIdx,
        optimal_event_idx: optimalEventByGolfer[gi] != null ? optimalEventByGolfer[gi] : null,
        play_prob: pNow,
        val: currVal,
        strat_val: currStratVal,
        floor_val: currFloor,
        ceil_val: currCeil,
        var_mult: currVm,
        var_label: (g.now && g.now.v_lbl) || varLabel(currVm),
        var_tip: (g.now && g.now.v_tip) || "",
        wks_off: g.now && g.now.wks_off != null ? g.now.wks_off : ((g.wk && g.wk[currEvIdx]) || 0),
        streak: g.now && g.now.streak != null ? g.now.streak : ((g.st && g.st[currEvIdx]) || 1),
        oad_score: oadScore,
        ratio: Math.min(ratio, 9.99),
        tag: tag,
        future_share: Math.round(futureShare * 10) / 10,
        better_prob: Math.round(betterProb * 10) / 10,
        future_spots_n: highValSpots,
        best_future: futureSpots.slice(0, 3),
        win_pct: g.now ? g.now.win : (((g.w && g.w[currEvIdx]) || 0) / 100),
        t5_pct: g.now ? g.now.t5 : 0,
        t10_pct: g.now ? g.now.t10 : (((g.t10 && g.t10[currEvIdx]) || 0) / 10),
        t20_pct: g.now ? g.now.t20 : 0,
        cut_pct: g.now ? g.now.cut : 0,
        fit: g.now ? g.now.fit : null,
        hist: g.now ? g.now.hist : "",
        reason: g.now ? g.now.reason : "",
      };
    });

    return {
      opts: opts,
      currentEvent: currEv || null,
      activeEventIndices: activeEventIndices,
      seasonPath: seasonPath,
      optimalByEvent: optimalByEvent,
      optimalEventByGolfer: optimalEventByGolfer,
      thisWeekRows: thisWeekRows,
      totalWeightedVal: totalWeightedVal,
      totalRawVal: totalRawVal,
    };
  }

  function fmtMoney(n) {
    if (n == null || isNaN(n)) return "—";
    var v = Math.round(Number(n));
    if (v >= 1000000) return "$" + (v / 1000000).toFixed(2) + "M";
    return "$" + v.toLocaleString("en-US");
  }

  function fmtCompactMoney(n) {
    if (n == null || isNaN(n)) return "—";
    var v = Number(n);
    if (v >= 1000000) return "$" + (v / 1000000).toFixed(2) + "M";
    if (v >= 1000) return "$" + Math.round(v / 1000) + "k";
    return "$" + Math.round(v);
  }

  function fmtPts(n) {
    if (n == null || isNaN(n)) return "—";
    return Number(n).toFixed(1) + " pts";
  }

  function fmtVal(n, format) {
    return format === "points" ? fmtPts(n) : fmtMoney(n);
  }

  function fmtCompactVal(n, format) {
    return format === "points" ? Math.round(Number(n)) + " pts" : fmtCompactMoney(n);
  }

  function fmtPct(n, d) {
    if (n == null || isNaN(n)) return "—";
    return Number(n).toFixed(d == null ? 1 : d) + "%";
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

  return {
    solveAssignmentMax: solveAssignmentMax,
    computePlan: computePlan,
    eventMultiplier: eventMultiplier,
    cellValue: cellValue,
    cellStrategyValue: cellStrategyValue,
    cellFloor: cellFloor,
    cellCeil: cellCeil,
    cellVarMult: cellVarMult,
    varLabel: varLabel,
    cellPlayProb: cellPlayProb,
    fmtMoney: fmtMoney,
    fmtCompactMoney: fmtCompactMoney,
    fmtPts: fmtPts,
    fmtVal: fmtVal,
    fmtCompactVal: fmtCompactVal,
    fmtPct: fmtPct,
    tierLabel: tierLabel,
  };
});
