#!/usr/bin/env python3
"""Tests for empirical variance modeling across One & Done and Season-Long Fantasy."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import generate_one_and_done as oad  # noqa: E402
import variance_model as vm  # noqa: E402


def test_layoff_multiplier_monotonicity():
    """Longer layoff must never decrease variance multiplier (and never increase mean decay)."""
    days_grid = [5, 7, 10, 14, 21, 28, 35, 45, 56, 70, 90, 140]
    mults = [vm.gap_sd_multiplier(d, is_season_opener=False) for d in days_grid]
    decays = [vm.layoff_mean_decay(d, is_season_opener=False) for d in days_grid]

    for i in range(1, len(mults)):
        assert mults[i] >= mults[i - 1], f"Non-monotone gap mult at {days_grid[i]}d: {mults}"
        assert decays[i] <= decays[i - 1], f"Non-monotone mean decay at {days_grid[i]}d: {decays}"

    assert mults[-1] > mults[0], "Extended layoff must have strictly higher variance than 1-week turnaround"
    assert decays[-1] < 0.0, "Extended layoff should apply a mild negative mean rust adjustment"


def test_season_opener_counts_as_long_layoff():
    """Season openers after the winter break (>= 28d) get at least SEASON_OPENER_MIN_SD_MULT."""
    opener_mult = vm.gap_sd_multiplier(35, is_season_opener=True)
    in_season_mult = vm.gap_sd_multiplier(35, is_season_opener=False)
    assert opener_mult >= vm.SEASON_OPENER_MIN_SD_MULT
    assert opener_mult >= in_season_mult


def test_streak_multiplier_monotonicity():
    """More consecutive events in a row must never increase variance multiplier."""
    streaks = [1, 2, 3, 4, 5, 6]
    mults = [vm.streak_sd_multiplier(s) for s in streaks]
    for i in range(1, len(mults)):
        assert mults[i] <= mults[i - 1], f"Non-monotone streak mult at {streaks[i]}: {mults}"
    assert mults[2] < mults[0], "3rd straight start must have strictly lower variance than 1st start back"


def test_golfer_volatility_bayesian_shrinkage():
    """Small samples shrink toward tour average; large samples move toward golfer SD within clamps."""
    m_none, sd_none = vm.golfer_volatility_multiplier(None, 0)
    assert m_none == 1.0 and sd_none == vm.TOUR_AVG_ROUND_SD

    m_small, _ = vm.golfer_volatility_multiplier(3.40, 5)
    m_large, _ = vm.golfer_volatility_multiplier(3.40, 120)
    assert 1.0 < m_small < m_large <= vm.PERSONAL_MULT_MAX

    m_steady, _ = vm.golfer_volatility_multiplier(2.20, 120)
    assert vm.PERSONAL_MULT_MIN <= m_steady < 1.0


def test_calibrate_event_probs_with_heterogeneous_variance():
    """Higher variance widens tails: favorite loses cut certainty, longshot gains upside, monotonicity holds."""
    mus = [2.2, 1.2, 0.5, 0.0, -0.4, -0.9]
    play_probs = [1.0] * len(mus)

    base_probs, base_th = oad.calibrate_event_probs_and_thresholds(
        mus, play_probs, field_size=144, cut_size=65, no_cut=False, var_mults=[1.0] * len(mus)
    )
    # Give favorite (idx 0) and longshot (idx 5) higher variance
    hi_var = [1.20, 1.0, 1.0, 1.0, 1.0, 1.20]
    adj_probs, adj_th = oad.calibrate_event_probs_and_thresholds(
        mus, play_probs, field_size=144, cut_size=65, no_cut=False, var_mults=hi_var
    )

    for w, t5, t10, t20, mc in adj_probs:
        assert 0.0 <= w <= t5 <= t10 <= t20 <= mc <= 1.0

    # Favorite (mu=2.2 > t_cut) has lower make-cut probability when variance widens
    assert adj_probs[0][4] < base_probs[0][4]
    # Longshot (mu=-0.9 < t_win, t_10) gains win & top-10 probability when variance widens
    assert adj_probs[5][0] > base_probs[5][0]
    assert adj_probs[5][2] > base_probs[5][2]

    # Ceiling widens with higher variance
    fl_base, ce_base = vm.earnings_percentiles(
        mus[0], base_th["sigma_4rd"], base_th["t_win"], base_th["t_5"],
        base_th["t_10"], base_th["t_20"], base_th["t_cut"], base_probs[0][4],
        10_000_000, 65, False, 1.0
    )
    fl_hi, ce_hi = vm.earnings_percentiles(
        mus[0], adj_th["sigma_4rd"], adj_th["t_win"], adj_th["t_5"],
        adj_th["t_10"], adj_th["t_20"], adj_th["t_cut"], adj_probs[0][4],
        10_000_000, 65, False, 1.20
    )
    assert ce_hi >= ce_base
    assert fl_hi <= fl_base


def test_schedule_dp_streak_tightens_and_layoff_widens():
    """Projecting 3 consecutive weekly starts tightens variance; a 6-week gap widens it."""
    events = [
        {"start_date": "2027-02-04"},
        {"start_date": "2027-02-11"},
        {"start_date": "2027-02-18"},
        {"start_date": "2027-04-01"},  # 6-week gap
    ]
    golfers = [{"dg_id": 1, "key": "test golfer", "name": "Test Golfer"}]
    p_mat = [[1.0, 1.0, 1.0, 1.0]]
    act_by_id = {
        1: {
            "dg_id": 1,
            "last_start_date": date(2026, 12, 1),
            "last_event_name": "Prior Event",
            "last_streak": 1,
            "n_rounds": 80,
            "raw_sd": 2.75,
            "shrunk_sd": 2.75,
            "personal_mult": 1.0,
        }
    }
    proj = vm.project_schedule_variance(events, golfers, p_mat, act_by_id, {})
    vms = proj["var_mult_mat"][0]
    sts = proj["streak_mat"][0]

    assert sts == [1, 2, 3, 1], f"Unexpected streaks: {sts}"
    # Event 0 (9-wk layoff) > Event 1 (2nd straight) > Event 2 (3rd straight)
    assert vms[0] > vms[1] > vms[2], f"Expected streak tightening: {vms}"
    # Event 3 (6-wk layoff) > Event 2 (3rd straight)
    assert vms[3] > vms[2], f"Expected layoff widening at event 3: {vms}"


def test_generated_json_variance_schema_and_size_budget():
    """Both JSON files stay under 350 KB and expose variance fields cleanly."""
    for fname in ("one_and_done.json", "fantasy_season.json"):
        p = ROOT / "data" / fname
        assert p.exists(), f"Missing {p}"
        size_kb = p.stat().st_size / 1024.0
        assert size_kb < 350.0, f"{fname} is {size_kb:.1f} KB (limit 350 KB)"
        data = json.loads(p.read_text(encoding="utf-8"))
        assert "variance_model" in data["meta"]
        g0 = data["golfers"][0]
        assert len(g0["vm"]) == len(data["events"])
        assert len(g0["fl"]) == len(data["events"])
        assert len(g0["ce"]) == len(data["events"])
        assert len(g0["wk"]) == len(data["events"])
        assert len(g0["st"]) == len(data["events"])


def test_js_strategy_toggles_recompute_cleanly():
    """Client-side EV / Safer / Upside toggles run cleanly and alter strategy scores."""
    js_code = """
    const fs = require("fs");
    const O = require("./assets/one-and-done-core.js");
    const F = require("./assets/fantasy-season-core.js");
    const oData = JSON.parse(fs.readFileSync("./data/one_and_done.json", "utf8"));
    const fData = JSON.parse(fs.readFileSync("./data/fantasy_season.json", "utf8"));
    const oEv = O.computePlan(oData, { strategy: "ev" });
    const oSafe = O.computePlan(oData, { strategy: "safer" });
    const oUp = O.computePlan(oData, { strategy: "upside" });
    if (!oEv.optimalByEvent[0] || !oSafe.optimalByEvent[0] || !oUp.optimalByEvent[0]) process.exit(2);
    const fEv = F.computeFantasyPlan(fData, { strategy: "ev" });
    const fSafe = F.computeFantasyPlan(fData, { strategy: "safer" });
    const fUp = F.computeFantasyPlan(fData, { strategy: "upside" });
    if (fEv.thisWeekStarters.length !== 4 || fSafe.thisWeekStarters.length !== 4 || fUp.thisWeekStarters.length !== 4) process.exit(3);
    // Safer and Upside must produce distinct strategy scores from EV
    if (Math.abs(oEv.thisWeekRows[0].strat_val - oSafe.thisWeekRows[0].strat_val) < 1) process.exit(4);
    if (Math.abs(oEv.thisWeekRows[0].strat_val - oUp.thisWeekRows[0].strat_val) < 1) process.exit(5);
    console.log("OK");
    """
    res = subprocess.run(["node", "-e", js_code], cwd=str(ROOT), capture_output=True, text=True)
    assert res.returncode == 0, f"JS strategy test failed: {res.stderr}"
    assert "OK" in res.stdout


def test_white_label_variance_assets():
    """Zero provider names in user-facing variance JS or generated JSON."""
    banned = ["data golf", "datagolf", "open-meteo", "espn", "wikipedia"]
    targets = [
        ROOT / "assets" / "one-and-done-core.js",
        ROOT / "assets" / "one-and-done.js",
        ROOT / "assets" / "fantasy-season-core.js",
        ROOT / "assets" / "fantasy-season.js",
        ROOT / "data" / "one_and_done.json",
        ROOT / "data" / "fantasy_season.json",
    ]
    for path in targets:
        txt = path.read_text(encoding="utf-8").lower()
        for word in banned:
            assert word not in txt, f"White-label violation: '{word}' found in {path.name}"
