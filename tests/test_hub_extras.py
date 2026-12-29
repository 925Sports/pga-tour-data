"""Tests for the Pick'em Slip Builder, DFS Leverage & Weather-Wave Stacks and Creator Export.

The browser math lives in assets/hub-extras-core.js; these tests run it in Node so the
payout tables, EV math, correlation flags, ownership model and optimal-% enumeration are
checked against known values. Static checks cover lazy loading, white-label and scope.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "assets" / "hub-extras-core.js"
UI = ROOT / "assets" / "hub-extras.js"
INDEX = ROOT / "index.html"

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node not installed")


def run_js(expr: str):
    script = (
        "const C = require(%s);\n"
        "const out = (function(){ %s })();\n"
        "process.stdout.write(JSON.stringify(out === undefined ? null : out));\n"
    ) % (json.dumps(str(CORE)), expr)
    res = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=120)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def test_files_exist_and_parse():
    assert CORE.exists() and UI.exists()
    if NODE:
        for f in (CORE, UI):
            res = subprocess.run([NODE, "--check", str(f)], capture_output=True, text=True)
            assert res.returncode == 0, res.stderr


def test_lazy_loader_in_index():
    html = INDEX.read_text(encoding="utf-8")
    assert 'id="hub-extras-loader"' in html
    # Not loaded eagerly via a static script tag
    assert '<script src="assets/hub-extras' not in html
    assert "hub-extras-core.js" in html and "assets/hub-extras.js" in html
    # index.html diff is only the loader block
    assert html.count("hub-extras") >= 3


@needs_node
def test_payout_tables_documented_values():
    p = run_js("return C.PAYOUTS;")
    assert p["PrizePicks"]["power"] == {"2": 3, "3": 6, "4": 10, "5": 20, "6": 37.5}
    assert p["PrizePicks"]["flex"]["6"] == {"0": 25, "1": 2, "2": 0.4}
    assert p["PrizePicks"]["flex"]["3"] == {"0": 3, "1": 1}
    assert p["Underdog"]["power"] == {"2": 3.5, "3": 6.5, "4": 12, "5": 20, "6": 35}
    assert p["Underdog"]["flex"]["6"] == {"0": 25, "1": 2.6, "2": 0.25}
    assert p["Underdog"]["flex"]["4"] == {"0": 7.2, "1": 1.2}
    ui = UI.read_text(encoding="utf-8")
    assert "Payout tables used" in ui


@needs_node
def test_power_slip_ev_and_combined():
    r = run_js("return C.evaluateSlip([{hit:.58},{hit:.58},{hit:.58}], 'PrizePicks', 'power');")
    assert r["combined"] == pytest.approx(0.58 ** 3)
    assert r["ev"] == pytest.approx((0.58 ** 3 * 6 - 1) * 100)
    r2 = run_js("return C.evaluateSlip([{hit:.5},{hit:.5}], 'Underdog', 'power');")
    assert r2["ev"] == pytest.approx((0.25 * 3.5 - 1) * 100)


@needs_node
def test_flex_slip_ev_uses_consolation_rungs():
    r = run_js("return C.evaluateSlip([{hit:.6},{hit:.6},{hit:.6}], 'PrizePicks', 'flex');")
    p = 0.6
    expected = (p ** 3 * 3 + 3 * p ** 2 * (1 - p) * 1 - 1) * 100
    assert r["ev"] == pytest.approx(expected)
    # Underdog has no 2-pick flex
    r2 = run_js("return C.evaluateSlip([{hit:.6},{hit:.6}], 'Underdog', 'flex');")
    assert r2["ev"] is None
    # distribution sums to 1
    d = run_js("return C.hitsDistribution([.3,.7,.55,.9]);")
    assert sum(d) == pytest.approx(1)
    assert d[4] == pytest.approx(0.3 * 0.7 * 0.55 * 0.9)


@needs_node
def test_correlation_flags():
    legs = [
        {"player": "Scottie Scheffler", "stat": "Round Strokes", "wave": "PM", "teeMin": 728},
        {"player": "Scheffler, Scottie", "stat": "Birdies Or Better", "wave": "PM", "teeMin": 728},
        {"player": "Cameron Young", "stat": "Bogeys or Worse", "wave": "PM", "teeMin": 750},
        {"player": "Ryan Gerard", "stat": "Fairways Hit", "wave": "AM", "teeMin": 662},
    ]
    flags = run_js("return C.correlationFlags(%s);" % json.dumps(legs))
    types = sorted(f["type"] for f in flags)
    assert "player" in types
    assert "window" in types  # Scheffler / Young PM within 60 min
    assert all("Gerard" not in f["text"] for f in flags)


@needs_node
def test_auto_build_returns_best_ev_first_and_no_same_player():
    cands = []
    players = ["A One", "B Two", "C Three", "D Four", "E Five", "F Six", "G Seven"]
    for i, p in enumerate(players):
        cands.append({"player": p, "stat": "Round Strokes", "platform": "Underdog", "line": 69.5, "side": "UNDER", "hit": 0.62 - i * 0.01})
    # second stat for A One should not be paired with A One
    cands.append({"player": "A One", "stat": "Birdies Or Better", "platform": "Underdog", "line": 3.5, "side": "OVER", "hit": 0.61})
    res = run_js("return C.autoBuildSlips(%s, 'Underdog', 'flex', {topN: 5});" % json.dumps(cands))
    assert 1 <= len(res) <= 5
    evs = [r["eval"]["ev"] for r in res]
    assert evs == sorted(evs, reverse=True)
    for r in res:
        names = [l["player"] for l in r["legs"]]
        assert len(names) == len(set(names))
        assert 2 <= len(names) <= 6


@needs_node
def test_hit_probability_from_projection():
    r = run_js("return C.overProb(67.0, 69.5, 'Round Strokes');")
    assert r["over"] < 0.5 and r["under"] > 0.5
    r2 = run_js("return C.overProb(5.0, 4.5, 'Birdies Or Better');")
    assert r2["over"] > 0.5
    r3 = run_js("return C.overProb(4.5, 4.5, 'Birdies Or Better');")
    assert r3["over"] == pytest.approx(0.5)


@needs_node
def test_ownership_model_sums_to_600_and_prefers_popular():
    pool = [{"salary": 6000 + i * 400, "rank925": 20 - i, "form": i} for i in range(20)]
    own = run_js("return C.modelOwnership(%s);" % json.dumps(pool))
    assert sum(own) == pytest.approx(600)
    assert own[-1] > own[0]
    assert all(o > 0 for o in own)


@needs_node
def test_optimal_pct_and_leverage_on_current_projection_field():
    import pandas as pd

    df = pd.read_csv(ROOT / "data" / "dg_dfs_projections.csv")
    if len(df) < 6:
        pytest.skip("no projections field")
    pool = [
        {"name": r.player_name, "salary": float(r.salary), "points": float(r.proj_points_total), "ownFeed": float(r.proj_ownership)}
        for r in df.itertuples()
    ]
    opt = run_js("return C.optimalPct(%s);" % json.dumps(pool))
    assert opt["method"] == "exact"
    # six roster spots -> optimal % sums to ~600
    assert sum(opt["pct"]) == pytest.approx(600, rel=1e-6)
    rows = run_js("return C.leverageRows(%s);" % json.dumps(pool))
    for r in rows:
        assert r["ownSource"] == "feed"
        assert r["leverage"] == pytest.approx(r["optimal"] - r["own"])


@needs_node
def test_weather_wave_edge():
    rows = []
    for h, wind in [(8, 5), (9, 5), (10, 6), (13, 14), (14, 15), (15, 16)]:
        rows.append({"date": "Thu", "time": f"{h if h <= 12 else h - 12}:00 {'AM' if h < 12 else 'PM'}", "temp": 70, "rain": 0, "wind": wind, "gust": wind + 4})
    w = run_js("return C.waveWeather(%s);" % json.dumps(rows))
    assert len(w) == 1
    assert w[0]["advantage"] == "AM"
    assert C_strokes_monotone(w[0])


def C_strokes_monotone(day):
    return day["PM"]["strokes"] > day["AM"]["strokes"]


def test_white_label_new_assets():
    banned = re.compile(r"data\s*golf|datagolf|open-?meteo|espn|wikipedia|\bdg_", re.I)
    for f in (CORE, UI):
        text = f.read_text(encoding="utf-8")
        # file names used only as fetch paths are allowed; user-facing strings are not.
        for i, line in enumerate(text.splitlines(), 1):
            if banned.search(line):
                assert re.search(r"loadCsv\(|fetchText\(|\.csv", line), f"{f.name}:{i}: {line.strip()}"
    html = INDEX.read_text(encoding="utf-8")
    m = re.search(r'<script id="hub-extras-loader">.*?<\/script>', html, re.S)
    assert m and not banned.search(m.group(0))


def test_features_present_in_ui_script():
    ui = UI.read_text(encoding="utf-8")
    for needle in [
        "Auto-build best slips", "ntf_props_slip_v1", "Leverage & Waves", "Top Leverage plays",
        "Overowned chalk", "wave stack", "pgaLbAdd", "1920", "1080", "1350", "ninetofive-logo.png",
        "NineToFive Fantasy Golf Hub", "bb-spotlight", "pv-upcoming-body", "Copy table",
    ]:
        assert needle in ui, needle
    assert "dfs-sub-5" in ui
