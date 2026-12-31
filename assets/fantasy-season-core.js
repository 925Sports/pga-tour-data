/* NineToFive Fantasy Golf Hub — Season-Long Fantasy Core Engine (UMD).
 * Exact capacitated assignment (Min-Cost Max-Flow with DAG Johnson potentials)
 * and browser-side scoring recomputation. Zero external dependencies.
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.HubFantasySeasonCore = factory();
  }
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  function assignSegments(nEvents, segCount) {
    var out = [];
    if (nEvents <= 0) return out;
    var k = Math.max(1, Math.min(Number(segCount) || 3, nEvents));
    for (var i = 0; i < nEvents; i++) {
      out.push(Math.min(k - 1, Math.floor((i * k) / nEvents)));
    }
    return out;
  }

  function segmentLabel(segIdx, segCount) {
    if (segCount <= 1) return "Full Season";
    if (segCount === 2) return segIdx === 0 ? "Segment 1 · First Half" : "Segment 2 · Second Half";
    if (segCount === 3) {
      return ["Segment 1 · Winter", "Segment 2 · Spring", "Segment 3 · Summer & Playoffs"][segIdx] || ("Segment " + (segIdx + 1));
    }
    if (segCount === 4) {
      return ["Segment 1 · Q1", "Segment 2 · Q2", "Segment 3 · Q3", "Segment 4 · Q4 & Playoffs"][segIdx] || ("Segment " + (segIdx + 1));
    }
    return "Segment " + (segIdx + 1);
  }

  function expectedFantasyPoints(golfer, event, eventIdx, scoring) {
    var rp = golfer.rp || [0.09, 3.68, 11.45, 2.38, 0.40, 0.06, 0.13];
    var scMult = event && event.sc_mult != null ? Number(event.sc_mult) : 1.0;
    var invMult = 2.0 - scMult;

    var eAdj = rp[0] * scMult;
    var bAdj = rp[1] * scMult;
    var bgAdj = rp[3] * invMult;
    var dbAdj = rp[4] * invMult;
    var pAdj = Math.max(8.0, 18.0 - eAdj - bAdj - bgAdj - dbAdj);
    var bfAdj = rp[5] * Math.pow(scMult, 1.4);
    var stAdj = rp[6] * Math.pow(scMult, 2.0);

    var s = scoring || {};
    var ptsPerRound =
      eAdj * (Number(s.eagle) || 0) +
      bAdj * (Number(s.birdie) || 0) +
      pAdj * (Number(s.par) || 0) +
      bgAdj * (Number(s.bogey) || 0) +
      dbAdj * (Number(s.double_bogey) || 0) +
      bfAdj * (Number(s.bogey_free_round) || 0) +
      stAdj * (Number(s.birdie_streak_3) || 0);

    var w = (golfer.w && golfer.w[eventIdx] != null ? golfer.w[eventIdx] : 0) / 10000.0;
    var t5 = (golfer.t5 && golfer.t5[eventIdx] != null ? golfer.t5[eventIdx] : 0) / 1000.0;
    var t10 = (golfer.t10 && golfer.t10[eventIdx] != null ? golfer.t10[eventIdx] : 0) / 1000.0;
    var t20 = (golfer.t20 && golfer.t20[eventIdx] != null ? golfer.t20[eventIdx] : 0) / 1000.0;
    var mc = (golfer.mc && golfer.mc[eventIdx] != null ? golfer.mc[eventIdx] : 0) / 1000.0;

    var expRounds = 2.0 + 2.0 * mc;
    var pWin = Math.max(0.0, w);
    var p25 = Math.max(0.0, t5 - w);
    var p610 = Math.max(0.0, t10 - t5);
    var p1120 = Math.max(0.0, t20 - t10);
    var p21Cut = Math.max(0.0, mc - t20);

    var finishPts =
      mc * (Number(s.made_cut) || 0) +
      pWin * (Number(s.win) || 0) +
      p25 * (Number(s.top2_5) || 0) +
      p610 * (Number(s.top6_10) || 0) +
      p1120 * (Number(s.top11_20) || 0) +
      p21Cut * (Number(s.top21_cut) || 0);

    return Math.max(0.0, expRounds * ptsPerRound + finishPts);
  }

  function probAtLeastK(probs, k) {
    if (k <= 0) return 1.0;
    if (!probs || probs.length < k) return 0.0;
    var dp = new Array(k + 1).fill(0.0);
    dp[0] = 1.0;
    for (var i = 0; i < probs.length; i++) {
      var p = Math.max(0.0, Math.min(1.0, Number(probs[i]) || 0));
      var next = new Array(k + 1).fill(0.0);
      next[k] = dp[k] + dp[k - 1] * p;
      for (var j = k - 1; j >= 1; j--) {
        next[j] = dp[j] * (1.0 - p) + dp[j - 1] * p;
      }
      next[0] = dp[0] * (1.0 - p);
      dp = next;
    }
    return Math.max(0.0, Math.min(1.0, dp[k]));
  }

  /**
   * Exact maximum-weight capacitated assignment via Min-Cost Max-Flow.
   * scoreMatrix: E x G array of non-negative weights.
   * startersPerEvent: K starters needed per event.
   * golferCaps: length-G array of integer max starts per golfer.
   * Returns length-E array of golfer index arrays (sorted by score desc).
   */
  function solveCapacitatedAssignmentMax(scoreMatrix, startersPerEvent, golferCaps) {
    var nEvents = scoreMatrix.length;
    var out = [];
    for (var e0 = 0; e0 < nEvents; e0++) out.push([]);
    if (nEvents === 0 || startersPerEvent <= 0) return out;
    var nGolfers = scoreMatrix[0].length;
    if (nGolfers === 0) return out;

    var S = 0;
    var G_OFF = 1;
    var E_OFF = 1 + nGolfers;
    var T = 1 + nGolfers + nEvents;
    var N = T + 1;

    // Adjacency list: each edge is [to, revIdx, cap, cost]
    var adj = new Array(N);
    for (var i = 0; i < N; i++) adj[i] = [];

    function addEdge(u, v, cap, cost) {
      var fwd = adj[u].length;
      var rev = adj[v].length;
      adj[u].push([v, rev, cap, cost]);
      adj[v].push([u, fwd, 0, -cost]);
      return fwd;
    }

    for (var g = 0; g < nGolfers; g++) {
      var c = Math.max(0, Math.floor(Number(golferCaps[g]) || 0));
      if (c > 0) addEdge(S, G_OFF + g, c, 0.0);
    }

    var geEdges = new Array(nEvents);
    var colMin = new Array(nEvents).fill(0.0);
    for (var e = 0; e < nEvents; e++) {
      geEdges[e] = [];
      var bestCost = 0.0;
      for (var g2 = 0; g2 < nGolfers; g2++) {
        if ((golferCaps[g2] || 0) <= 0) continue;
        var val = Number(scoreMatrix[e][g2]) || 0.0;
        var cost = -val;
        if (cost < bestCost) bestCost = cost;
        var idx = addEdge(G_OFF + g2, E_OFF + e, 1, cost);
        geEdges[e].push([g2, idx]);
      }
      colMin[e] = bestCost;
      addEdge(E_OFF + e, T, startersPerEvent, 0.0);
    }

    // Exact DAG Johnson potentials
    var pi = new Float64Array(N);
    var minEPi = 0.0;
    for (var e1 = 0; e1 < nEvents; e1++) {
      pi[E_OFF + e1] = colMin[e1];
      if (colMin[e1] < minEPi) minEPi = colMin[e1];
    }
    pi[T] = minEPi;

    var targetFlow = nEvents * startersPerEvent;
    var flow = 0;
    var INF = 1e18;
    var dist = new Float64Array(N);
    var parentV = new Int32Array(N);
    var parentE = new Int32Array(N);

    // Binary min-heap for Dijkstra
    var heapD = [];
    var heapU = [];
    function heapPush(d, u) {
      heapD.push(d);
      heapU.push(u);
      var k = heapD.length - 1;
      while (k > 0) {
        var p = (k - 1) >> 1;
        if (heapD[p] <= heapD[k]) break;
        var td = heapD[p]; heapD[p] = heapD[k]; heapD[k] = td;
        var tu = heapU[p]; heapU[p] = heapU[k]; heapU[k] = tu;
        k = p;
      }
    }
    function heapPop() {
      var topD = heapD[0];
      var topU = heapU[0];
      var lastD = heapD.pop();
      var lastU = heapU.pop();
      if (heapD.length > 0) {
        heapD[0] = lastD;
        heapU[0] = lastU;
        var k = 0;
        var len = heapD.length;
        while (true) {
          var l = (k << 1) + 1;
          var r = l + 1;
          var sm = k;
          if (l < len && heapD[l] < heapD[sm]) sm = l;
          if (r < len && heapD[r] < heapD[sm]) sm = r;
          if (sm === k) break;
          var td = heapD[k]; heapD[k] = heapD[sm]; heapD[sm] = td;
          var tu = heapU[k]; heapU[k] = heapU[sm]; heapU[sm] = tu;
          k = sm;
        }
      }
      return [topD, topU];
    }

    while (flow < targetFlow) {
      for (var ii = 0; ii < N; ii++) {
        dist[ii] = INF;
        parentV[ii] = -1;
        parentE[ii] = -1;
      }
      dist[S] = 0.0;
      heapD.length = 0;
      heapU.length = 0;
      heapPush(0.0, S);

      while (heapD.length > 0) {
        var popped = heapPop();
        var d = popped[0];
        var u = popped[1];
        if (d > dist[u] + 1e-12) continue;
        var pu = pi[u];
        var edges = adj[u];
        for (var ei = 0; ei < edges.length; ei++) {
          var edge = edges[ei];
          if (edge[2] <= 0) continue;
          var v = edge[0];
          var rc = edge[3] + pu - pi[v];
          if (rc < 0.0 && rc > -1e-9) rc = 0.0;
          var nd = d + rc;
          if (nd + 1e-12 < dist[v]) {
            dist[v] = nd;
            parentV[v] = u;
            parentE[v] = ei;
            heapPush(nd, v);
          }
        }
      }

      if (dist[T] >= INF * 0.5) break;

      for (var jj = 0; jj < N; jj++) {
        if (dist[jj] < INF * 0.5) pi[jj] += dist[jj];
      }

      var cur = T;
      while (cur !== S) {
        var prev = parentV[cur];
        var eIdx = parentE[cur];
        var fe = adj[prev][eIdx];
        fe[2] -= 1;
        adj[cur][fe[1]][2] += 1;
        cur = prev;
      }
      flow += 1;
    }

    for (var e2 = 0; e2 < nEvents; e2++) {
      var chosen = [];
      var list = geEdges[e2];
      for (var m = 0; m < list.length; m++) {
        var gIdx = list[m][0];
        var edgeIdx = list[m][1];
        if (adj[G_OFF + gIdx][edgeIdx][2] === 0) chosen.push(gIdx);
      }
      chosen.sort(function (a, b) {
        return (scoreMatrix[e2][b] || 0) - (scoreMatrix[e2][a] || 0);
      });
      out[e2] = chosen;
    }
    return out;
  }

  function computeFantasyPlan(data, options) {
    var opts = options || {};
    var presets = (data && data.presets) || {};
    var presetId = opts.presetId || "default_925";
    var basePreset = presets[presetId] || presets.default_925 || {};

    var startersPerWeek = Math.max(1, Math.min(10, Math.floor(Number(opts.startersPerWeek != null ? opts.startersPerWeek : basePreset.starters_per_week || 4))));
    var usageCap = Math.max(1, Math.min(20, Math.floor(Number(opts.usageCap != null ? opts.usageCap : basePreset.usage_cap || 3))));
    var capScope = opts.capScope === "season" ? "season" : (opts.capScope === "segment" ? "segment" : (basePreset.cap_scope || "segment"));
    var segmentCount = capScope === "season" ? 1 : Math.max(2, Math.min(4, Math.floor(Number(opts.segmentCount != null ? opts.segmentCount : basePreset.segment_count || 3))));
    var majorsMultiplier = Math.max(1.0, Math.min(3.0, Number(opts.majorsMultiplier != null ? opts.majorsMultiplier : basePreset.majors_multiplier || 1.0)));
    var scoring = Object.assign({}, basePreset.scoring || {}, opts.scoring || {});
    var rosterMode = opts.rosterMode === "roster" ? "roster" : "all";
    var rosterKeys = opts.rosterKeys || {};
    var usedCounts = opts.usedCounts || {};
    var includePlayoffs = opts.includePlayoffs !== false;
    var includeOppositeTeam = !!opts.includeOppositeTeam;
    var strategy = opts.strategy === "safer" || opts.strategy === "upside" ? opts.strategy : "ev";

    var events = (data && data.events) || [];
    var golfers = (data && data.golfers) || [];

    // Filter active events
    var activeEventIndices = [];
    for (var ei = 0; ei < events.length; ei++) {
      var ev = events[ei];
      if (!includePlayoffs && ev.tier === "playoff") continue;
      if (!includeOppositeTeam && (ev.is_opposite || ev.is_team)) continue;
      activeEventIndices.push(ei);
    }
    if (activeEventIndices.length === 0 && events.length > 0) activeEventIndices.push(0);

    var segIds = assignSegments(activeEventIndices.length, segmentCount);
    var evToSeg = {};
    for (var ai = 0; ai < activeEventIndices.length; ai++) {
      evToSeg[activeEventIndices[ai]] = segIds[ai];
    }

    // Eligible golfers
    var rosterKeyList = Object.keys(rosterKeys).filter(function (k) { return !!rosterKeys[k]; });
    var useRosterFilter = rosterMode === "roster" && rosterKeyList.length > 0;
    var eligibleIndices = [];
    for (var gi = 0; gi < golfers.length; gi++) {
      if (useRosterFilter && !rosterKeys[golfers[gi].key]) continue;
      eligibleIndices.push(gi);
    }
    if (eligibleIndices.length === 0) {
      for (var gi2 = 0; gi2 < golfers.length; gi2++) eligibleIndices.push(gi2);
    }

    // Precompute conditional, floor/ceiling, & strategy-weighted fantasy points
    var condMat = new Array(golfers.length);
    var wtdMat = new Array(golfers.length);
    var stratWtdMat = new Array(golfers.length);
    var floorMat = new Array(golfers.length);
    var ceilMat = new Array(golfers.length);
    for (var g3 = 0; g3 < golfers.length; g3++) {
      condMat[g3] = new Float64Array(events.length);
      wtdMat[g3] = new Float64Array(events.length);
      stratWtdMat[g3] = new Float64Array(events.length);
      floorMat[g3] = new Float64Array(events.length);
      ceilMat[g3] = new Float64Array(events.length);
      var gObj = golfers[g3];
      for (var a2 = 0; a2 < activeEventIndices.length; a2++) {
        var eIdx = activeEventIndices[a2];
        var eObj = events[eIdx];
        var mult = eObj.is_major ? majorsMultiplier : 1.0;
        var cp = expectedFantasyPoints(gObj, eObj, eIdx, scoring);
        var baseFp = (gObj.fpts && gObj.fpts[eIdx] != null) ? (gObj.fpts[eIdx] / 10.0) : cp;
        var scale = baseFp > 0.1 ? (cp / baseFp) : 1.0;
        var rawFl = (gObj.fl && gObj.fl[eIdx] != null) ? (gObj.fl[eIdx] / 10.0) * scale : cp * 0.65;
        var rawCe = (gObj.ce && gObj.ce[eIdx] != null) ? (gObj.ce[eIdx] / 10.0) * scale : cp * 1.45;
        var vm = (gObj.vm && gObj.vm[eIdx] != null) ? (gObj.vm[eIdx] / 100.0) : 1.0;
        var pp = (gObj.p && gObj.p[eIdx] != null ? gObj.p[eIdx] : 0) / 1000.0;

        var cScaled = cp * mult;
        var flScaled = rawFl * mult;
        var ceScaled = rawCe * mult;
        var sVal = cScaled;
        if (strategy === "safer") {
          sVal = (0.58 * cScaled + 0.42 * flScaled) / Math.pow(Math.max(0.75, vm), 1.45);
        } else if (strategy === "upside") {
          sVal = (0.45 * cScaled + 0.55 * ceScaled) * Math.pow(Math.max(0.75, vm), 0.25);
        }

        condMat[g3][eIdx] = cScaled;
        wtdMat[g3][eIdx] = pp * cScaled;
        stratWtdMat[g3][eIdx] = pp * sVal;
        floorMat[g3][eIdx] = flScaled;
        ceilMat[g3][eIdx] = ceScaled;
      }
    }

    // Solve capacitated assignment independently per scope (segment or whole season)
    var currentEvIdx = activeEventIndices[0];
    var currentSeg = evToSeg[currentEvIdx] || 0;
    var startersByEvent = {};
    var golferStartsBySeg = {}; // { segId: { golferIdx: [eventIdx, ...] } }
    var segmentsOut = [];
    var totalWeightedPts = 0.0;
    var rosterShortfall = false;

    for (var seg = 0; seg < segmentCount; seg++) {
      var segEvIndices = [];
      for (var a3 = 0; a3 < activeEventIndices.length; a3++) {
        if (segIds[a3] === seg) segEvIndices.push(activeEventIndices[a3]);
      }
      if (segEvIndices.length === 0) continue;

      var caps = eligibleIndices.map(function (gIdx) {
        var gKey = golfers[gIdx].key;
        // Apply user's already-used starts to the current scope (current segment, or whole season)
        var usedAlready = (capScope === "season" || seg === currentSeg)
          ? Math.max(0, Math.floor(Number(usedCounts[gKey]) || 0))
          : 0;
        return Math.max(0, usageCap - usedAlready);
      });

      var mat = segEvIndices.map(function (eIdx) {
        return eligibleIndices.map(function (gIdx) {
          return stratWtdMat[gIdx][eIdx];
        });
      });

      var sol = solveCapacitatedAssignmentMax(mat, startersPerWeek, caps);
      golferStartsBySeg[seg] = {};
      var segTotal = 0.0;

      for (var le = 0; le < segEvIndices.length; le++) {
        var realEvIdx = segEvIndices[le];
        var chosenLocal = sol[le] || [];
        if (chosenLocal.length < startersPerWeek) rosterShortfall = true;
        var chosenGlobal = chosenLocal.map(function (lg) { return eligibleIndices[lg]; });
        startersByEvent[realEvIdx] = chosenGlobal;
        for (var ci = 0; ci < chosenGlobal.length; ci++) {
          var gg = chosenGlobal[ci];
          if (!golferStartsBySeg[seg][gg]) golferStartsBySeg[seg][gg] = [];
          golferStartsBySeg[seg][gg].push(realEvIdx);
          segTotal += wtdMat[gg][realEvIdx];
        }
      }

      totalWeightedPts += segTotal;
      segmentsOut.push({
        id: seg,
        label: segmentLabel(seg, segmentCount),
        eventIndices: segEvIndices,
        totalWeightedPts: Math.round(segTotal * 10) / 10,
      });
    }

    // Build seasonPlan with running usage counter per segment
    var runningUses = {}; // { "seg:gIdx": count }
    var seasonPlan = [];
    for (var a4 = 0; a4 < activeEventIndices.length; a4++) {
      var eIdx4 = activeEventIndices[a4];
      var seg4 = evToSeg[eIdx4];
      var ev4 = events[eIdx4];
      var gList = startersByEvent[eIdx4] || [];
      var evSum = 0.0;
      var starterObjs = gList.map(function (gIdx) {
        var g4 = golfers[gIdx];
        var rk = seg4 + ":" + gIdx;
        if (runningUses[rk] == null) {
          runningUses[rk] = (capScope === "season" || seg4 === currentSeg)
            ? Math.max(0, Math.floor(Number(usedCounts[g4.key]) || 0))
            : 0;
        }
        runningUses[rk] += 1;
        var wp = wtdMat[gIdx][eIdx4];
        evSum += wp;
        return {
          golferIdx: gIdx,
          golfer: g4,
          playProb: (g4.p[eIdx4] || 0) / 1000.0,
          condPts: Math.round(condMat[gIdx][eIdx4] * 10) / 10,
          weightedPts: Math.round(wp * 10) / 10,
          useNum: runningUses[rk],
          cap: usageCap,
        };
      });
      seasonPlan.push({
        eventIdx: eIdx4,
        event: ev4,
        segId: seg4,
        segLabel: segmentLabel(seg4, segmentCount),
        starters: starterObjs,
        totalWeightedPts: Math.round(evSum * 10) / 10,
      });
    }

    // Current-week future-value analysis
    var currSegEvs = [];
    for (var a5 = 0; a5 < activeEventIndices.length; a5++) {
      if (segIds[a5] === currentSeg) currSegEvs.push(activeEventIndices[a5]);
    }
    var futureScopeEvs = currSegEvs.filter(function (eIdx) { return eIdx !== currentEvIdx; });
    var currStartersSet = {};
    var currStarterIds = startersByEvent[currentEvIdx] || [];
    for (var s0 = 0; s0 < currStarterIds.length; s0++) currStartersSet[currStarterIds[s0]] = true;

    var thisWeekRows = [];
    for (var eiG = 0; eiG < eligibleIndices.length; eiG++) {
      var gIdx5 = eligibleIndices[eiG];
      var g5 = golfers[gIdx5];
      var usedNow = Math.max(0, Math.floor(Number(usedCounts[g5.key]) || 0));
      var usesLeft = Math.max(0, usageCap - usedNow);
      var playProb0 = (g5.p[currentEvIdx] || 0) / 1000.0;
      var condPts0 = condMat[gIdx5][currentEvIdx];
      var wtdPts0 = wtdMat[gIdx5][currentEvIdx];
      var inOptimal = !!currStartersSet[gIdx5];

      // Future spots in current cap scope
      var futureSpots = [];
      for (var fi = 0; fi < futureScopeEvs.length; fi++) {
        var feIdx = futureScopeEvs[fi];
        var fp = (g5.p[feIdx] || 0) / 1000.0;
        if (fp <= 0) continue;
        futureSpots.push({
          eventIdx: feIdx,
          shortName: events[feIdx].short_name,
          tier: events[feIdx].tier,
          playProb: fp,
          condPts: Math.round(condMat[gIdx5][feIdx] * 10) / 10,
          weightedPts: Math.round(wtdMat[gIdx5][feIdx] * 10) / 10,
        });
      }
      futureSpots.sort(function (a, b) { return b.weightedPts - a.weightedPts; });

      var marginalFuture = (usesLeft > 0 && futureSpots.length >= usesLeft)
        ? futureSpots[usesLeft - 1].weightedPts
        : 0.0;

      // Future Value Share %: share of top-usesLeft remaining scope spots that are in the future
      var topFutureSum = 0.0;
      for (var ti = 0; ti < Math.min(usesLeft, futureSpots.length); ti++) {
        topFutureSum += futureSpots[ti].weightedPts;
      }
      var futureShare = (wtdPts0 + topFutureSum) > 0
        ? (100.0 * topFutureSum) / (wtdPts0 + topFutureSum)
        : 0.0;

      // Better Future Spot Prob %: P(at least usesLeft future events in scope have higher weighted pts & he plays)
      var betterProbs = [];
      for (var bi = 0; bi < futureSpots.length; bi++) {
        if (futureSpots[bi].weightedPts > wtdPts0 + 0.05) {
          betterProbs.push(futureSpots[bi].playProb);
        }
      }
      var betterProb = usesLeft > 0 ? 100.0 * probAtLeastK(betterProbs, usesLeft) : 0.0;

      var scheduledInScope = (golferStartsBySeg[currentSeg] && golferStartsBySeg[currentSeg][gIdx5]) || [];

      var tag = "Bench";
      if (usesLeft <= 0) {
        tag = "Cap Used";
      } else if (inOptimal) {
        tag = "Start";
      } else if (
        playProb0 >= 0.35 &&
        scheduledInScope.length >= usesLeft &&
        marginalFuture > wtdPts0 * 0.92
      ) {
        tag = "Save Use";
      }

      thisWeekRows.push({
        golferIdx: gIdx5,
        golfer: g5,
        playProb: playProb0,
        condPts: Math.round(condPts0 * 10) / 10,
        weightedPts: Math.round(wtdPts0 * 10) / 10,
        stratPts: Math.round(stratWtdMat[gIdx5][currentEvIdx] * 10) / 10,
        floorPts: Math.round(floorMat[gIdx5][currentEvIdx] * 10) / 10,
        ceilPts: Math.round(ceilMat[gIdx5][currentEvIdx] * 10) / 10,
        varMult: (g5.vm && g5.vm[currentEvIdx] != null) ? (g5.vm[currentEvIdx] / 100.0) : (g5.vm_now || 1.0),
        varLabel: g5.v_lbl || "Med",
        varTip: g5.v_tip || "",
        wksOff: g5.wks_off != null ? g5.wks_off : ((g5.wk && g5.wk[currentEvIdx]) || 0),
        streak: g5.streak != null ? g5.streak : ((g5.st && g5.st[currentEvIdx]) || 1),
        usesUsed: usedNow,
        usesLeft: usesLeft,
        cap: usageCap,
        inOptimalNow: inOptimal,
        tag: tag,
        marginalFuturePts: Math.round(marginalFuture * 10) / 10,
        futureShare: Math.round(futureShare * 10) / 10,
        betterProb: Math.round(betterProb * 10) / 10,
        scheduledEventsInScope: scheduledInScope,
        bestFutureSpots: futureSpots.slice(0, 4),
      });
    }

    var thisWeekStarters = thisWeekRows
      .filter(function (r) { return r.inOptimalNow; })
      .sort(function (a, b) { return b.weightedPts - a.weightedPts; });

    var thisWeekTotalPts = thisWeekStarters.reduce(function (s, r) { return s + r.weightedPts; }, 0);

    return {
      config: {
        presetId: presetId,
        startersPerWeek: startersPerWeek,
        usageCap: usageCap,
        capScope: capScope,
        segmentCount: segmentCount,
        majorsMultiplier: majorsMultiplier,
        scoring: scoring,
        rosterMode: rosterMode,
        useRosterFilter: useRosterFilter,
        rosterCount: rosterKeyList.length,
        includePlayoffs: includePlayoffs,
        includeOppositeTeam: includeOppositeTeam,
        strategy: strategy,
      },
      currentEvent: events[currentEvIdx] || null,
      currentEventIdx: currentEvIdx,
      currentSeg: currentSeg,
      currentSegLabel: segmentLabel(currentSeg, segmentCount),
      activeEventIndices: activeEventIndices,
      segments: segmentsOut,
      seasonPlan: seasonPlan,
      thisWeekStarters: thisWeekStarters,
      thisWeekRows: thisWeekRows,
      thisWeekTotalPts: Math.round(thisWeekTotalPts * 10) / 10,
      totalWeightedPts: Math.round(totalWeightedPts * 10) / 10,
      rosterShortfall: rosterShortfall,
      condMat: condMat,
      wtdMat: wtdMat,
      startersByEvent: startersByEvent,
      evToSeg: evToSeg,
    };
  }

  return {
    assignSegments: assignSegments,
    segmentLabel: segmentLabel,
    expectedFantasyPoints: expectedFantasyPoints,
    probAtLeastK: probAtLeastK,
    solveCapacitatedAssignmentMax: solveCapacitatedAssignmentMax,
    computeFantasyPlan: computeFantasyPlan,
  };
});
