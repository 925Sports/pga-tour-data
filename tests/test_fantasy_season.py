"""Tests for Season-Long Fantasy Golf planner (data script, min-cost flow, JS core, white-label, wiring)."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import generate_fantasy_season as fs_mod  # noqa: E402


def test_expected_fantasy_points_monotonic_and_scoring_responsive():
    scoring = fs_mod.SCORING_PRESETS["default_925"]["scoring"]
    rp_elite = fs_mod.build_round_profile(2.5, {"birdies_r": 4.8, "eagles_r": 0.13, "bogey_plus_r": 1.8})
    rp_avg = fs_mod.build_round_profile(0.0, {"birdies_r": 3.6, "eagles_r": 0.08, "bogey_plus_r": 2.8})

    pts_elite = fs_mod.expected_fantasy_points(rp_elite, 0.12, 0.35, 0.55, 0.72, 0.88, scoring, sc_mult=1.0)
    pts_avg = fs_mod.expected_fantasy_points(rp_avg, 0.01, 0.05, 0.12, 0.25, 0.55, scoring, sc_mult=1.0)
    assert pts_elite > pts_avg > 15.0

    # Easier birdie-fest setup produces more fantasy points than tough major setup
    pts_easy = fs_mod.expected_fantasy_points(rp_elite, 0.12, 0.35, 0.55, 0.72, 0.88, scoring, sc_mult=1.07)
    pts_hard = fs_mod.expected_fantasy_points(rp_elite, 0.12, 0.35, 0.55, 0.72, 0.88, scoring, sc_mult=0.88)
    assert pts_easy > pts_elite > pts_hard

    # Raising win bonus increases expected points strictly for positive win prob
    higher_win = dict(scoring, win=60.0)
    pts_hi = fs_mod.expected_fantasy_points(rp_elite, 0.12, 0.35, 0.55, 0.72, 0.88, higher_win, sc_mult=1.0)
    assert abs((pts_hi - pts_elite) - 0.12 * 30.0) < 1e-6


def test_capacitated_assignment_exact_optimum_and_caps():
    # 3 events, 4 golfers, K=2 starters/event, caps=[2, 2, 1, 2]
    mat = [
        [100.0, 90.0, 80.0, 10.0],
        [95.0,  85.0, 40.0, 30.0],
        [90.0,  60.0, 50.0, 55.0],
    ]
    caps = [2, 2, 1, 2]
    sol = fs_mod.solve_capacitated_assignment_max(mat, starters_per_event=2, golfer_caps=caps)
    assert len(sol) == 3
    use_counts = [0, 0, 0, 0]
    total = 0.0
    for e, starters in enumerate(sol):
        assert len(starters) == 2
        assert len(set(starters)) == 2
        for g in starters:
            use_counts[g] += 1
            total += mat[e][g]
    for g, c in enumerate(caps):
        assert use_counts[g] <= c
    # Optimal: e0->{1,2}(170), e1->{0,1}(180), e2->{0,3}(145) = 495
    assert abs(total - 495.0) < 1e-6


def test_prob_at_least_k_events_exact():
    assert abs(fs_mod.prob_at_least_k_events([0.5, 0.5], 2) - 0.25) < 1e-9
    assert abs(fs_mod.prob_at_least_k_events([0.5, 0.5], 1) - 0.75) < 1e-9
    assert fs_mod.prob_at_least_k_events([0.9], 2) == 0.0
    assert fs_mod.prob_at_least_k_events([], 0) == 1.0


def test_generated_fantasy_season_json_structure_and_size():
    p = ROOT / "data" / "fantasy_season.json"
    assert p.exists(), "data/fantasy_season.json must exist"
    size_kb = p.stat().st_size / 1024.0
    assert size_kb < 300.0, f"fantasy_season.json exceeds 300 KB budget: {size_kb:.1f} KB"

    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["meta"]["event_count"] >= 20
    assert data["meta"]["golfer_count"] >= 100
    assert len(data["events"]) == data["meta"]["event_count"]
    assert len(data["golfers"]) == data["meta"]["golfer_count"]

    # Presets documented and platform presets labeled approximate
    presets = data["presets"]
    assert "default_925" in presets and presets["default_925"]["approx"] is False
    assert "yahoo_approx" in presets and presets["yahoo_approx"]["approx"] is True
    assert "pga_tour_approx" in presets and presets["pga_tour_approx"]["approx"] is True

    # Default plan respects K=4 starters/event and cap=3/segment
    seg_uses: dict[tuple[int, int], int] = {}
    for item in data["default_plan"]:
        ei = item["event_idx"]
        seg = data["events"][ei]["seg3"]
        starters = item["starters"]
        assert len(starters) == 4
        assert len(set(starters)) == 4
        for gi in starters:
            seg_uses[(seg, gi)] = seg_uses.get((seg, gi), 0) + 1
            assert seg_uses[(seg, gi)] <= 3

    # Compact golfer arrays match event count and probabilities stay ordered
    n_ev = len(data["events"])
    for g in data["golfers"]:
        assert len(g["rp"]) == 7
        for key in ("p", "w", "t5", "t10", "t20", "mc", "fpts"):
            assert len(g[key]) == n_ev
        assert 0 <= g["w"][0] / 10 <= g["t5"][0] <= g["t10"][0] <= g["t20"][0] <= g["mc"][0] <= 1000


def test_js_core_parity_presets_roster_and_used_starts():
    node_script = r"""
const fs = require("fs");
const C = require("./assets/fantasy-season-core.js");
const d = JSON.parse(fs.readFileSync("./data/fantasy_season.json", "utf8"));

// 1. Exact capacitated solver check
const mat = [
  [100, 90, 80, 10],
  [95,  85, 40, 30],
  [90,  60, 50, 55],
];
const sol = C.solveCapacitatedAssignmentMax(mat, 2, [2, 2, 1, 2]);
const tot = sol.reduce((s, row, e) => s + row.reduce((rs, g) => rs + mat[e][g], 0), 0);
if (Math.abs(tot - 495) > 1e-6) throw new Error("JS MCMF mismatch: " + tot);

// 2. Python-JS parity on full 33-event default plan
const fullPlan = C.computeFantasyPlan(d, { presetId: "default_925", includeOppositeTeam: true });
const diff = Math.abs(fullPlan.totalWeightedPts - d.meta.default_total_weighted_pts);
if (diff > 1.0) throw new Error("Python/JS parity diff too large: " + diff);

// 3. Presets run cleanly with expected starter counts
const yahoo = C.computeFantasyPlan(d, { presetId: "yahoo_approx" });
const pgat = C.computeFantasyPlan(d, { presetId: "pga_tour_approx" });
if (yahoo.thisWeekStarters.length !== 4) throw new Error("Yahoo starters != 4");
if (pgat.thisWeekStarters.length !== 6) throw new Error("PGA Tour starters != 6");

// 4. Exhausting a starter's cap removes him from optimal lineup and tags Cap Used
const topStarter = yahoo.thisWeekStarters[0].golfer;
const used = {};
used[topStarter.key] = 3;
const cappedPlan = C.computeFantasyPlan(d, { presetId: "yahoo_approx", usedCounts: used });
if (cappedPlan.thisWeekStarters.some(r => r.golfer.key === topStarter.key)) {
  throw new Error("Capped golfer remained in optimal starters");
}
const rowTop = cappedPlan.thisWeekRows.find(r => r.golfer.key === topStarter.key);
if (!rowTop || rowTop.tag !== "Cap Used" || rowTop.usesLeft !== 0) {
  throw new Error("Expected Cap Used tag for exhausted golfer");
}

// 5. Roster mode restricts starters strictly to user's roster
const rosterKeys = {};
for (let i = 0; i < 8; i++) rosterKeys[d.golfers[i].key] = true;
const rPlan = C.computeFantasyPlan(d, { presetId: "default_925", rosterMode: "roster", rosterKeys });
for (const s of rPlan.thisWeekStarters) {
  if (!rosterKeys[s.golfer.key]) throw new Error("Non-roster golfer leaked: " + s.golfer.name);
}

// 6. Majors 2x strictly increases total weighted points
const m2 = C.computeFantasyPlan(d, { presetId: "default_925", majorsMultiplier: 2.0 });
const m1 = C.computeFantasyPlan(d, { presetId: "default_925", majorsMultiplier: 1.0 });
if (!(m2.totalWeightedPts > m1.totalWeightedPts)) {
  throw new Error("Majors 2x did not increase totalWeightedPts");
}

console.log("FANTASY_JS_CORE_OK");
"""
    res = subprocess.run(
        ["node", "-e", node_script],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    assert "FANTASY_JS_CORE_OK" in res.stdout


def test_white_label_and_workflow_wiring():
    forbidden = re.compile(r"(datas*golf|datagolf|open-meteo|opens*meteo|espn|wikipedia)", re.I)
    for rel in (
        "assets/fantasy-season-core.js",
        "assets/fantasy-season.js",
        "assets/one-and-done.js",
        "data/fantasy_season.json",
    ):
        txt = (ROOT / rel).read_text(encoding="utf-8")
        m = forbidden.search(txt)
        assert m is None, f"White-label violation in {rel}: {m.group(0)!r}"

    oad_ui = (ROOT / "assets/one-and-done.js").read_text(encoding="utf-8")
    assert 'data-oad-mode="fantasy"' in oad_ui
    assert "assets/fantasy-season-core.js" in oad_ui

    wf = (ROOT / ".github" / "workflows" / "update-all.yml").read_text(encoding="utf-8")
    assert "scripts/generate_fantasy_season.py" in wf
