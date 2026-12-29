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

  function cellPlayProb(golfer, evIdx) {
    return ((golfer.p && golfer.p[evIdx]) || 0) / 1000;
  }

  function computePlan(data, rawOpts) {
    var opts = Object.assign(
      {
        usedKeys: {},
        majorsDouble: false,
        format: "earnings",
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
        var val = cellValue(g, evIdx, ev, opts);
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

      var futureSpots = [];
      var futureWeightedSum = 0;
      var probNoBetter = 1.0;
      var highValSpots = 0;

      for (var ai = 1; ai < activeEventIndices.length; ai++) {
        var fIdx = activeEventIndices[ai];
        var fEv = events[fIdx];
        var fp = cellPlayProb(g, fIdx);
        var fVal = cellValue(g, fIdx, fEv, opts);
        var fw = fp * fVal;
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
        if (fw >= currVal * 1.10 && fp >= 0.25) {
          probNoBetter *= (1 - fp);
        }
        if (fp >= 0.40 && fw >= Math.max(currVal * 0.90, 1)) {
          highValSpots += 1;
        }
      }

      futureSpots.sort(function (a, b) { return b.weighted_val - a.weighted_val; });
      var bestFutureVal = futureSpots.length ? futureSpots[0].weighted_val : 0;
      var ratio = bestFutureVal > 1 ? currVal / bestFutureVal : 9.99;
      var tag = ratio >= 0.85 || bestFutureVal <= 1 ? "Use Now" : ratio >= 0.50 ? "Consider" : "Save";
      var denom = currVal + futureWeightedSum;
      var futureShare = denom > 0 ? (100 * futureWeightedSum) / denom : 0;
      var betterProb = 100 * (1 - probNoBetter);
      var oadScore = currVal * pNow * (0.40 + 0.60 * Math.min(ratio, 1.25));

      return {
        golfer_idx: gi,
        golfer: g,
        is_used: isUsed,
        is_optimal_now: optimalEventByGolfer[gi] === currEvIdx,
        optimal_event_idx: optimalEventByGolfer[gi] != null ? optimalEventByGolfer[gi] : null,
        play_prob: pNow,
        val: currVal,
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
