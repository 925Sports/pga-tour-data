
"""Tests for course-constraint specialist + day/wave weather props adjustments."""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import props_context_adjustments as pca  # noqa: E402

STATS = pca.STATS
ORIGINAL_COLS = [
    "player_name", "course_name", "event_name",
    "birdies_plus", "strokes", "bogeys", "pars", "fw_pct", "gir_pct",
    "n_rounds", "n_starts", "window", "trait_sig",
    "by_designer", "by_style", "by_greens",
    "birdies_plus_rank", "strokes_rank",
    "course_hist_birdies", "course_hist_strokes", "course_hist_bogeys",
    "course_hist_pars", "course_hist_fw", "course_hist_gir",
    "course_hit_rate",
]


# ───────────────────────── fixtures ─────────────────────────
def _history_rows():
    """Synthetic round logs: 3 golfers, several events with different course traits."""
    rows = []
    events = [
        # (event_id, course, greens, style, fw width, yardage, par, scoring, weather, field shift)
        (1, "Sedgefield Country Club", "BERMUDA", "PARKLAND", "SMALL", 7131, 70, "EASY", "GOOD", -1.0),
        (2, "Pebble Beach", "POA", "LINKS", "WIDE", 7075, 72, "HARD", "BAD", 1.2),
        (3, "Torrey Pines", "POA", "SEASIDE", "SMALL", 7698, 72, "NORMAL", "WORST", 1.5),
        (4, "TPC Sawgrass", "BERMUDA", "TPC", "SMALL", 7352, 72, "HARD", "FAIR", 0.6),
        (5, "Riviera", "POA", "PARKLAND", "NORMAL", 7322, 71, "HARD", "GOOD", 0.2),
        (6, "Bay Hill", "BERMUDA", "PARKLAND", "NORMAL", 7466, 72, "HARD", "BAD", 0.9),
    ]
    players = {
        # name: (bermuda birdie bonus, tough-conditions skill)
        "Alpha, Ann": (1.2, 0.8),
        "Beta, Bob": (-0.8, -0.7),
        "Gamma, Gus": (0.0, 0.0),
    }
    for yr in (2024, 2025, 2026):
        for eid, course, greens, style, fw, yds, par, scoring, wx, shift in events:
            for rnd in (1, 2, 3, 4):
                for pname, (berm, tough) in players.items():
                    field_score = par + shift
                    bonus = berm if greens == "BERMUDA" else 0.0
                    tsk = tough if shift >= 0.4 else 0.0
                    birdies = 3.5 + bonus + tsk - 0.3 * shift
                    score = field_score - 0.5 * bonus - 0.6 * tsk
                    rows.append({
                        "tour": "pga", "year": yr, "season": yr,
                        "event_completed": f"{yr}-0{eid}-10", "event_name": f"Event {eid}", "event_id": eid,
                        "player_name": pname, "round_num": rnd, "course_name": course, "course_par": par,
                        "round_score": score, "birdies": birdies, "eagles_or_better": 0.1,
                        "bogies": 2.5 - 0.3 * bonus - 0.3 * tsk + 0.2 * shift, "doubles_or_worse": 0.3,
                        "pars": 11.5, "driving_acc": 0.60 + 0.01 * bonus, "gir": 0.65 + 0.01 * bonus,
                        "dfs_total_pts": 75 + 3 * bonus + 3 * tsk - shift, "sg_total": 0.5 * bonus + 0.5 * tsk,
                        "GREENS": greens, "STYLE": style, "FAIRWAY WIDTH": fw, "YARDAGE": yds,
                        "PAR": par, "SCORING": scoring, "WEATHER": wx, "LOCATION": "X", "LENGTH": "NORMAL",
                        "ROUGH LENGTH": "NORMAL", "GREEN SPEEDS": 12,
                    })
    return pd.DataFrame(rows)


@pytest.fixture(scope="module")
def history():
    return pca.prepare_history(_history_rows())


def _write_weather(path: Path, title: str, day_label: str, wind_am: float, wind_pm: float, gust_extra=6.0, rain=0.0):
    lines = [f"{title} Weather Forecast" + "," * 11,
             f'"Location: Test | Updated: 1/1/2027"', "," * 11, "",
             "Date,Time,Temp (°F),Feels Like (°F),Precip %,Precip (in),Conditions,Wind (mph),Gusts (mph),Wind Dir,Cloud Cover %,Humidity %"]
    for h in range(24):
        ampm = "AM" if h < 12 else "PM"
        hh = h % 12 or 12
        w = wind_am if h < 12 else wind_pm
        lines.append(f"{day_label},{hh}:00 {ampm},70,70,10,{rain},Clear,{w},{w + gust_extra},N,10,50")
    path.write_text("\n".join(lines) + "\n")


def _make_data_dir(tmp_path: Path, event="Wyndham Championship", course="SEDGEFIELD", start="2027-08-05",
                   weather_title="Wyndham Championship", weather_day="Thu Aug 5", wind_am=4.0, wind_pm=4.0,
                   teetimes=True):
    d = tmp_path / "data"
    d.mkdir(parents=True)
    pd.DataFrame([
        {"course_name": "Sedgefield Country Club", "event_name": "Wyndham Championship", "LOCATION": "NORTH CAROLINA",
         "STYLE": "PARKLAND", "GREENS": "BERMUDA", "GREEN SPEEDS": "NA", "GREEN SPEEDS_2": "", "FAIRWAY WIDTH": "SMALL",
         "YARDAGE": 7131, "LENGTH": "NORMAL", "PAR": 70, "SCORING": "EASY", "ROUGH LENGTH": "NORMAL"},
        {"course_name": "Pebble Beach Golf Links", "event_name": "AT&T Pebble Beach Pro-Am", "LOCATION": "CALIFORNIA",
         "STYLE": "LINKS", "GREENS": "POA", "GREEN SPEEDS": 12.5, "FAIRWAY WIDTH": "WIDE",
         "YARDAGE": 7075, "LENGTH": "NORMAL", "PAR": 72, "SCORING": "HARD", "ROUGH LENGTH": "NORMAL"},
    ]).to_csv(d / "course_metadata.csv", index=False)
    board = pd.DataFrame([
        {**{c: "" for c in ORIGINAL_COLS}, "player_name": p, "course_name": course, "event_name": event, "birdies_plus": "4.5"}
        for p in ("Alpha, Ann", "Beta, Bob", "Gamma, Gus", "Nobody, New")
    ])
    board.to_csv(d / "props_specialist.csv", index=False)
    board.to_csv(d / "props_specialist_upcoming.csv", index=False)
    (d / "props_specialist_baselines.json").write_text(json.dumps({"course_name": course, "event_name": event, "traits": []}))
    (d / "props_specialist_baselines_upcoming.json").write_text(json.dumps({"course_name": course, "event_name": event}))
    tees = {
        "Alpha, Ann": [{"round_num": 1, "teetime": f"{start} 08:10", "wave": "early"}],
        "Beta, Bob": [{"round_num": 1, "teetime": f"{start} 13:05", "wave": "late"}],
    } if teetimes else {}
    pd.DataFrame([
        {"tour": "pga", "event_name": event, "course_name": course, "date_start": start, "current_round": 1,
         "player_name": p, "teetimes": json.dumps(tees.get(p, []))}
        for p in ("Alpha, Ann", "Beta, Bob", "Gamma, Gus")
    ]).to_csv(d / "dg_field.csv", index=False)
    pd.DataFrame([
        {"tour": "pga", "event_name": event, "date_start": start, "date_end": "2027-08-08", "course_name": course,
         "player_name": p, "r1_teetime": "", "r1_wave": "", "teetimes_json": "[]"}
        for p in ("Alpha, Ann",)
    ]).to_csv(d / "upcoming_field.csv", index=False)
    _history_rows().to_csv(d / "pga_tour_player_logs_2026_PGA.csv", index=False)
    if weather_title is not None:
        _write_weather(d / "weather.csv", weather_title, weather_day, wind_am, wind_pm)
    return d


# ───────────────────────── course constraints ─────────────────────────
def test_course_constraints_from_metadata(tmp_path):
    d = _make_data_dir(tmp_path)
    cons, src = pca.resolve_course_constraints(d, "SEDGEFIELD", "Wyndham Championship")
    labels = [c["label"] for c in cons]
    assert src == "course_metadata.csv"
    for want in ("Bermuda Greens", "Parkland", "Narrow Fairways", "7,000-7,199 yds", "Par 70", "Easy Scoring Setup"):
        assert want in labels, labels


def test_course_constraints_links_long_fast(tmp_path):
    d = _make_data_dir(tmp_path)
    cons, _ = pca.resolve_course_constraints(d, "Pebble Beach", "AT&T Pebble Beach Pro-Am")
    labels = [c["label"] for c in cons]
    assert "Links" in labels and "Wide Fairways" in labels and "Fast Greens" in labels and "Poa Greens" in labels


def test_unknown_course_has_no_constraints(tmp_path):
    d = _make_data_dir(tmp_path)
    cons, src = pca.resolve_course_constraints(d, "Albany GC", "Hero World Challenge")
    assert cons == [] and src == "none"


def test_constraint_matching_on_history(history):
    assert (history["c_greens"] == "BERMUDA").sum() > 0
    assert set(history["c_yardage"]) >= {"7000-7199", "7200-7399", "7400+"}
    assert history["tough"].sum() > 0


# ───────────────────────── shrinkage / caps ─────────────────────────
def test_shrinkage_formula_and_monotonic():
    assert pca._shrink(0, 30) == 0
    assert pca._shrink(30, 30) == pytest.approx(0.5)
    assert pca._shrink(10, 30) < pca._shrink(60, 30) < 1


def test_small_samples_shrink_more(history):
    cons = [{"key": "greens", "value": "BERMUDA", "label": "Bermuda Greens", "weight": 1.0}]
    p = history[history["player_key"] == pca.name_key("Alpha, Ann")]
    full = pca.course_specialist_for_player(p, cons)["adj"]["birdies_plus"]
    small = pca.course_specialist_for_player(p.head(12), cons)["adj"]["birdies_plus"]
    assert full > 0  # Bermuda specialist
    assert abs(small) < abs(full)


def test_course_adjustments_capped_and_directional(history):
    cons = [{"key": "greens", "value": "BERMUDA", "label": "Bermuda Greens", "weight": 1.0}]
    a = pca.course_specialist_for_player(history[history["player_key"] == pca.name_key("Alpha, Ann")], cons)
    b = pca.course_specialist_for_player(history[history["player_key"] == pca.name_key("Beta, Bob")], cons)
    assert a["adj"]["birdies_plus"] > 0 > b["adj"]["birdies_plus"]
    assert a["adj"]["strokes"] < 0 < b["adj"]["strokes"]
    for res in (a, b):
        for st in STATS:
            assert abs(res["adj"][st]) <= pca.COURSE_CAP[st] + 1e-9
    assert a["drivers"] == ["Bermuda Greens"]


def test_extreme_delta_is_capped():
    rows = _history_rows()
    m = (rows["player_name"] == "Alpha, Ann") & (rows["GREENS"] == "BERMUDA")
    rows.loc[m, "birdies"] = 17.0  # absurd
    h = pca.prepare_history(rows)
    cons = [{"key": "greens", "value": "BERMUDA", "label": "Bermuda Greens", "weight": 1.0}]
    res = pca.course_specialist_for_player(h[h["player_key"] == pca.name_key("Alpha, Ann")], cons)
    assert res["adj"]["birdies_plus"] <= pca.COURSE_CAP["birdies_plus"] + 1e-9


def test_no_history_player_gets_zero(history):
    cons = [{"key": "greens", "value": "BERMUDA", "label": "Bermuda Greens", "weight": 1.0}]
    res = pca.course_specialist_for_player(history.iloc[0:0], cons)
    assert all(v == 0 for v in res["adj"].values())


# ───────────────────────── weather ─────────────────────────
def test_weather_parsing_and_waves(tmp_path):
    d = _make_data_dir(tmp_path, wind_am=5.0, wind_pm=18.0)
    wx = pca.parse_weather_csv(d / "weather.csv")
    assert wx["title"].startswith("Wyndham")
    assert len(wx["rows"]) == 24
    ctx = pca.build_weather_context(d, "Wyndham Championship", "SEDGEFIELD", today=date(2027, 8, 5))
    assert ctx["status"] == "live forecast"
    assert ctx["round"] == 1 and ctx["day"] == "2027-08-05"
    assert ctx["windows"]["AM"]["wind"] == pytest.approx(5.0)
    assert ctx["windows"]["PM"]["wind"] == pytest.approx(18.0)


def test_weather_direction_high_wind():
    calm = pca.weather_environment({"wind": 5, "gust": 8, "precip_in": 0, "temp": 72})["env"]
    windy = pca.weather_environment({"wind": 21, "gust": 30, "precip_in": 0, "temp": 65})["env"]
    assert abs(calm["strokes"]) <= 0.1
    assert 0.8 <= windy["strokes"] <= 1.6
    assert -0.6 <= windy["birdies_plus"] <= -0.3
    assert windy["bogeys"] > 0 > windy["gir"]
    assert windy["fantasy"] < 0
    breezy = pca.weather_environment({"wind": 13, "gust": 18, "precip_in": 0, "temp": 70})["env"]
    assert calm["strokes"] < breezy["strokes"] < windy["strokes"]


def test_weather_rain_and_cold_raise_scoring():
    base = pca.weather_environment({"wind": 6, "gust": 8, "precip_in": 0, "temp": 70})["env"]["strokes"]
    rainy = pca.weather_environment({"wind": 6, "gust": 8, "precip_in": 0.4, "temp": 70})["env"]["strokes"]
    cold = pca.weather_environment({"wind": 6, "gust": 8, "precip_in": 0, "temp": 40})["env"]["strokes"]
    assert rainy > base and cold > base


def test_wave_assignment():
    tees = [{"round": 1, "teetime": "2027-08-05 08:10", "wave": "early"},
            {"round": 2, "teetime": "2027-08-06 13:05", "wave": "late"}]
    assert pca.player_wave(tees, 1)[0] == "AM"
    assert pca.player_wave(tees, 2)[0] == "PM"
    assert pca.player_wave(tees, 3)[0] == ""  # not posted -> full day
    assert pca.player_wave([{"round": 1, "teetime": "", "wave": "late"}], 1)[0] == "PM"


def test_wave_weather_applied_per_player(tmp_path, history):
    d = _make_data_dir(tmp_path, wind_am=4.0, wind_pm=20.0)
    pca.apply_context_adjustments("current", data_dir=d, history=history, today=date(2027, 8, 5))
    out = pd.read_csv(d / "props_specialist.csv")
    a = out[out["player_name"] == "Alpha, Ann"].iloc[0]
    b = out[out["player_name"] == "Beta, Bob"].iloc[0]
    g = out[out["player_name"] == "Gamma, Gus"].iloc[0]
    assert a["tee_wave"] == "AM" and b["tee_wave"] == "PM"
    assert a["weather_env_adj_strokes"] < 0.05
    assert b["weather_env_adj_strokes"] >= 0.8
    assert b["weather_env_adj_birdies_plus"] < a["weather_env_adj_birdies_plus"]
    assert b["weather_env_adj_bogeys"] > 0
    # no tee time posted -> full-day window (between AM and PM)
    assert g["tee_wave"] in ("", None) or pd.isna(g["tee_wave"])
    assert a["weather_env_adj_strokes"] <= g["weather_env_adj_strokes"] <= b["weather_env_adj_strokes"]
    assert str(a["weather_status"]).startswith("live forecast")


def test_tough_weather_split_blending(history):
    a = pca.tough_split_for_player(history[history["player_key"] == pca.name_key("Alpha, Ann")])
    b = pca.tough_split_for_player(history[history["player_key"] == pca.name_key("Beta, Bob")])
    assert a["n_tough"] > 0
    assert a["adj"]["birdies_plus"] > 0 > b["adj"]["birdies_plus"]
    assert a["adj"]["strokes"] < 0 < b["adj"]["strokes"]
    for st in STATS:
        assert abs(a["adj"][st]) <= pca.TOUGH_CAP[st] + 1e-9


def test_tough_split_only_blends_when_tough(tmp_path, history):
    calm_dir = _make_data_dir(tmp_path / "c", wind_am=3.0, wind_pm=3.0)
    wind_dir = _make_data_dir(tmp_path / "w", wind_am=22.0, wind_pm=22.0)
    pca.apply_context_adjustments("current", data_dir=calm_dir, history=history, today=date(2027, 8, 5))
    pca.apply_context_adjustments("current", data_dir=wind_dir, history=history, today=date(2027, 8, 5))
    c = pd.read_csv(calm_dir / "props_specialist.csv").set_index("player_name")
    w = pd.read_csv(wind_dir / "props_specialist.csv").set_index("player_name")
    # calm: player split not blended (severity 0)
    for p in ("Alpha, Ann", "Beta, Bob"):
        assert c.loc[p, "weather_adj_birdies_plus"] == pytest.approx(c.loc[p, "weather_env_adj_birdies_plus"], abs=1e-6)
    # windy: tough-conditions specialist (Alpha) gains vs environment; Beta loses
    assert w.loc["Alpha, Ann", "weather_adj_birdies_plus"] > w.loc["Alpha, Ann", "weather_env_adj_birdies_plus"]
    assert w.loc["Beta, Bob", "weather_adj_birdies_plus"] < w.loc["Beta, Bob", "weather_env_adj_birdies_plus"]
    assert w.loc["Beta, Bob", "weather_adj_strokes"] > w.loc["Alpha, Ann", "weather_adj_strokes"]


# ───────────────────────── neutral fallbacks ─────────────────────────
def test_missing_weather_is_neutral(tmp_path, history):
    d = _make_data_dir(tmp_path, weather_title=None)
    ctx = pca.apply_context_adjustments("current", data_dir=d, history=history, today=date(2027, 8, 5))
    out = pd.read_csv(d / "props_specialist.csv")
    assert ctx["weather_status"] == "neutral / no live forecast"
    assert (out["weather_status"] == "neutral / no live forecast").all()
    for st in STATS:
        assert (out["weather_adj_" + st] == 0).all()


def test_offseason_other_event_forecast_is_neutral(tmp_path, history):
    d = _make_data_dir(tmp_path, weather_title="PGA Tour Q-School", wind_am=20, wind_pm=20)
    ctx = pca.apply_context_adjustments("current", data_dir=d, history=history, today=date(2027, 8, 5))
    out = pd.read_csv(d / "props_specialist.csv")
    assert ctx["weather_status"] == "neutral / no live forecast"
    assert (out["weather_adj_strokes"] == 0).all()


def test_forecast_outside_event_dates_is_neutral(tmp_path, history):
    d = _make_data_dir(tmp_path, start="2027-08-05", weather_day="Thu Aug 19", wind_pm=20)
    ctx = pca.build_weather_context(d, "Wyndham Championship", "SEDGEFIELD", today=date(2027, 8, 19))
    assert ctx["status"] == "neutral / no live forecast"


# ───────────────────────── backward compatibility ─────────────────────────
def test_existing_columns_preserved_and_new_fields_added(tmp_path, history):
    d = _make_data_dir(tmp_path, wind_pm=15)
    before = pd.read_csv(d / "props_specialist.csv", dtype=str, keep_default_na=False)
    pca.apply_context_adjustments("current", data_dir=d, history=history, today=date(2027, 8, 5))
    after = pd.read_csv(d / "props_specialist.csv", dtype=str, keep_default_na=False)
    assert list(after.columns)[: len(ORIGINAL_COLS)] == ORIGINAL_COLS
    assert before.equals(after[ORIGINAL_COLS])
    for col in ("base_projection", "course_specialist_adj", "weather_adj", "adjusted_projection",
                "course_constraints", "weather_summary", "weather_status"):
        assert col in after.columns
    row = after[after["player_name"] == "Alpha, Ann"].iloc[0]
    base = json.loads(row["base_projection"])
    cadj = json.loads(row["course_specialist_adj"])
    wadj = json.loads(row["weather_adj"])
    adj = json.loads(row["adjusted_projection"])
    for st in STATS:
        if base[st] is not None:
            assert adj[st] == pytest.approx(base[st] + cadj[st] + wadj[st], abs=2e-3)
    assert "Bermuda Greens" in row["course_constraints_active"]
    payload = json.loads((d / "props_specialist_baselines.json").read_text())
    assert payload["traits"] == [] and "context" in payload
    assert payload["context"]["course_constraints"]


def test_rerun_is_idempotent(tmp_path, history):
    d = _make_data_dir(tmp_path)
    pca.apply_context_adjustments("upcoming", data_dir=d, history=history, today=date(2027, 8, 5))
    first = (d / "props_specialist_upcoming.csv").read_text()
    pca.apply_context_adjustments("upcoming", data_dir=d, history=history, today=date(2027, 8, 5))
    assert (d / "props_specialist_upcoming.csv").read_text() == first
    cols = pd.read_csv(d / "props_specialist_upcoming.csv").columns
    assert len(cols) == len(set(cols))


# ───────────────────────── repo outputs ─────────────────────────
def test_repo_outputs_have_context_columns():
    for name in ("props_specialist.csv", "props_specialist_upcoming.csv"):
        p = ROOT / "data" / name
        if not p.exists():
            continue
        df = pd.read_csv(p, nrows=5)
        for c in ORIGINAL_COLS:
            assert c in df.columns
        if "course_specialist_adj" in df.columns:
            for c in ("weather_adj", "adjusted_projection", "weather_status", "course_constraints"):
                assert c in df.columns


def test_index_props_ui_hooks_present():
    html = (ROOT / "index.html").read_text()
    assert 'id="props-context-bar"' in html
    assert "function propsContextAdjustment(" in html
    assert "courseSpecialistAdj" in html
