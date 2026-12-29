"""Tests for One and Done season planner (data script, JS core, white-label, and UI wiring)."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import generate_one_and_done as oad  # noqa: E402


def test_expected_earnings_monotonic_and_calibrated():
    # A guaranteed winner gets 18% of purse
    ev_win = oad.expected_earnings(1.0, 1.0, 1.0, 1.0, 1.0, 10_000_000, 68)
    assert abs(ev_win - 1_800_000) < 1.0

    # Missed cut gets $0
    ev_mc = oad.expected_earnings(0.0, 0.0, 0.0, 0.0, 0.0, 10_000_000, 68)
    assert ev_mc == 0.0

    # Better finish probabilities strictly yield higher EV
    ev_low = oad.expected_earnings(0.01, 0.05, 0.12, 0.25, 0.60, 10_000_000, 68)
    ev_high = oad.expected_earnings(0.05, 0.18, 0.32, 0.50, 0.85, 10_000_000, 68)
    assert ev_high > ev_low

    # Field total expected earnings sums to 100% of purse
    # Suppose 1 winner, 4 in 2-5, 5 in 6-10, 10 in 11-20, 48 in 21-68
    total = (
        1 * oad.expected_earnings(1, 1, 1, 1, 1, 20_000_000, 68)
        + 4 * oad.expected_earnings(0, 1, 1, 1, 1, 20_000_000, 68)
        + 5 * oad.expected_earnings(0, 0, 1, 1, 1, 20_000_000, 68)
        + 10 * oad.expected_earnings(0, 0, 0, 1, 1, 20_000_000, 68)
        + 48 * oad.expected_earnings(0, 0, 0, 0, 1, 20_000_000, 68)
    )
    assert abs(total - 20_000_000) < 500.0


def test_calibrate_event_probs_monotonic_and_sum():
    mus = [2.8, 1.8, 1.5, 1.2, 0.9, 0.7, 0.5, 0.3, 0.1, 0.0] + [-0.2] * 70
    play_probs = [0.95] * 10 + [0.80] * 70
    probs = oad.calibrate_event_probs(mus, play_probs, field_size=144, cut_size=68, no_cut=False)
    assert len(probs) == len(mus)
    for w, t5, t10, t20, mc in probs:
        assert 0.0 <= w <= t5 <= t10 <= t20 <= mc <= 1.0
    # Top player strictly higher win prob than average player
    assert probs[0][0] > probs[5][0] > probs[-1][0]

    # No-cut event forces make_cut == 1.0
    nc_probs = oad.calibrate_event_probs(mus[:20], [1.0] * 20, field_size=72, cut_size=72, no_cut=True)
    assert all(p[4] == 1.0 for p in nc_probs)


def test_hungarian_solver_exact_optimum():
    # 3 events x 4 golfers
    mat = [
        [100.0, 90.0, 50.0, 10.0],
        [95.0, 40.0, 30.0, 20.0],
        [80.0, 70.0, 65.0, 60.0],
    ]
    # Optimal: row0->col1 (90), row1->col0 (95), row2->col2 (65) = 250
    pairs = oad.solve_linear_assignment_max(mat)
    assert len(pairs) == 3
    cols = [c for _, c in pairs]
    assert len(set(cols)) == 3
    total = sum(mat[r][c] for r, c in pairs)
    assert abs(total - 250.0) < 1e-6


def test_generated_one_and_done_json_structure_and_size():
    p = ROOT / "data" / "one_and_done.json"
    assert p.exists(), "data/one_and_done.json must exist"
    size_kb = p.stat().st_size / 1024.0
    assert size_kb < 500.0, f"one_and_done.json too large: {size_kb:.1f} KB"

    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["meta"]["event_count"] >= 20
    assert data["meta"]["golfer_count"] >= 100
    assert len(data["events"]) == data["meta"]["event_count"]
    assert len(data["golfers"]) == data["meta"]["golfer_count"]

    # Ensure no KFT or DP World Tour leakage
    ev_names = [e["name"].lower() for e in data["events"]]
    for bad in ("bahamas", "dubai", "bahrain", "qatar", "panama", "kenya"):
        assert not any(bad in n for n in ev_names), f"Non-PGA event leaked: {bad}"

    # Optimal season path has unique golfers
    path = data["season_path"]
    assert len(path) == len(data["events"])
    g_idxs = [s["golfer_idx"] for s in path]
    assert len(set(g_idxs)) == len(g_idxs), "Duplicate golfer in optimal season path"

    # Check probability & tag validity
    for g in data["golfers"]:
        now = g["now"]
        assert 0.0 <= now["win"] <= now["t5"] <= now["t10"] <= now["t20"] <= now["cut"] <= 100.0
        assert now["tag"] in ("Use Now", "Consider", "Save")
        assert 0.0 <= now["future_share"] <= 100.0
        assert 0.0 <= now["better_prob"] <= 100.0
        assert len(g["p"]) == len(data["events"])
        assert len(g["ev"]) == len(data["events"])


def test_js_core_solver_and_used_golfer_recompute():
    node_script = r"""
const fs = require("fs");
const core = require("./assets/one-and-done-core.js");
const data = JSON.parse(fs.readFileSync("./data/one_and_done.json", "utf8"));

// 1. Exact Hungarian check
const mat = [[100, 90, 50, 10], [95, 40, 30, 20], [80, 70, 65, 60]];
const pairs = core.solveAssignmentMax(mat);
const tot = pairs.reduce((s, [r, c]) => s + mat[r][c], 0);
if (Math.abs(tot - 250) > 1e-6) throw new Error("Hungarian mismatch: " + tot);

// 2. Plan excludes used golfers and recomputes
const basePlan = core.computePlan(data, { usedKeys: {}, majorsDouble: false, format: "earnings" });
const firstPick = basePlan.seasonPath[0].golfer;
const used = {};
used[firstPick.key] = { name: firstPick.name };
const nextPlan = core.computePlan(data, { usedKeys: used, majorsDouble: false, format: "earnings" });
if (nextPlan.seasonPath.some(s => s.golfer.key === firstPick.key)) {
  throw new Error("Used golfer remained in seasonPath");
}
const keys = nextPlan.seasonPath.map(s => s.golfer.key);
if (new Set(keys).size !== keys.length) throw new Error("Duplicate golfer in JS seasonPath");

// 3. Majors 2x increases total value
const dblPlan = core.computePlan(data, { usedKeys: {}, majorsDouble: true, format: "earnings" });
if (!(dblPlan.totalWeightedVal > basePlan.totalWeightedVal)) {
  throw new Error("Majors 2x did not increase totalWeightedVal");
}

// 4. Points format runs cleanly
const ptsPlan = core.computePlan(data, { usedKeys: {}, majorsDouble: false, format: "points" });
if (!(ptsPlan.totalWeightedVal > 0 && ptsPlan.totalWeightedVal < basePlan.totalWeightedVal)) {
  throw new Error("Points format total unexpected: " + ptsPlan.totalWeightedVal);
}
console.log("JS_CORE_OK");
"""
    res = subprocess.run(
        ["node", "-e", node_script],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    assert "JS_CORE_OK" in res.stdout


def test_white_label_and_wiring():
    forbidden = re.compile(r"(data\s*golf|datagolf|open-meteo|open\s*meteo|espn|wikipedia)", re.I)
    for rel in ("assets/one-and-done-core.js", "assets/one-and-done.js", "data/one_and_done.json"):
        txt = (ROOT / rel).read_text(encoding="utf-8")
        m = forbidden.search(txt)
        assert m is None, f"White-label violation in {rel}: {m.group(0)!r}"

    html = (ROOT / "index.html").read_text(encoding="utf-8")
    assert 'data-oad-tab="1"' in html
    assert 'id="main-section-oad"' in html
    assert 'id="hub-oad-loader"' in html

    wf = (ROOT / ".github" / "workflows" / "update-all.yml").read_text(encoding="utf-8")
    assert "scripts/generate_one_and_done.py" in wf
