#!/usr/bin/env python3
"""Unit tests for scripts/generate_event_previews.py (Upcoming Preview + Majors JSON)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import generate_event_previews as gep  # noqa: E402


class TestHelpers(unittest.TestCase):
    def test_name_key_normalizes_order_accents_and_suffixes(self):
        self.assertEqual(gep.name_key("Scheffler, Scottie"), "scottiescheffler")
        self.assertEqual(gep.name_key("Scottie Scheffler"), "scottiescheffler")
        self.assertEqual(gep.name_key("Åberg, Ludvig"), "ludvigaberg")
        self.assertEqual(gep.name_key("Højgaard, Rasmus"), gep.name_key("Rasmus Hojgaard"))
        self.assertEqual(gep.name_key(""), "")
        self.assertEqual(gep.name_key(None), "")

    def test_events_match_strict(self):
        self.assertTrue(gep.events_match("THE AMERICAN EXPRESS", "The American Express"))
        self.assertTrue(gep.events_match("Cognizant Classic", "Cognizant Classic in The Palm Beaches"))
        self.assertTrue(gep.events_match("Masters Tournament", "Masters Tournament"))
        # Weak-token collisions must not match
        self.assertFalse(gep.events_match("Qatar Masters", "Masters Tournament"))
        self.assertFalse(gep.events_match("Tulum Championship at PGA Riviera Maya", "PGA Championship"))
        self.assertFalse(gep.events_match("WM Phoenix Open", "Valero Texas Open"))

    def test_courses_match_variants(self):
        self.assertTrue(gep.courses_match("Augusta National", "Augusta National Golf Club"))
        self.assertTrue(gep.courses_match("AUGUSTA NATIONAL", "Augusta National GC"))
        self.assertTrue(gep.courses_match("Pebble Beach Golf Links", "Pebble Beach GL"))
        self.assertFalse(gep.courses_match("Riviera Country Club", "Harbour Town Golf Links"))

    def test_parse_finish(self):
        self.assertEqual(gep.parse_finish("T12"), ("T12", 12, True))
        self.assertEqual(gep.parse_finish("1"), ("1", 1, True))
        self.assertEqual(gep.parse_finish("CUT")[2], False)
        self.assertIsNone(gep.parse_finish("WD")[1])

    def test_to_date_formats_including_excel_serial(self):
        self.assertEqual(gep.to_date("2026-01-15"), date(2026, 1, 15))
        self.assertEqual(gep.to_date("1/15/2026"), date(2026, 1, 15))
        self.assertEqual(gep.to_date("45298"), date(2024, 1, 7))
        self.assertEqual(gep.to_date(45396), date(2024, 4, 14))
        self.assertIsNone(gep.to_date(""))
        self.assertIsNone(gep.to_date(None))

    def test_num_parses_percent_and_feet_inches(self):
        self.assertEqual(gep.num("27.49%"), 27.49)
        self.assertEqual(gep.num("23' 0\""), 276.0)
        self.assertEqual(gep.num("1.5"), 1.5)
        self.assertIsNone(gep.num("NA"))
        self.assertIsNone(gep.num(float("nan")))

    def test_key_stat_metric_mapping(self):
        self.assertEqual(gep.key_stat_metric("STROKES GAINED APPROACH")[0], "sg_app")
        self.assertEqual(gep.key_stat_metric("BALL STRIKING")[0], "ball_striking")
        self.assertEqual(gep.key_stat_metric("TOTAL DRIVING")[0], "total_driving")
        self.assertEqual(gep.key_stat_metric("BIRDIE OR BETTER %")[0], "birdie_or_better")
        self.assertEqual(gep.key_stat_metric("PAR 5 SCORING"), ("par_5", True))
        self.assertIsNone(gep.key_stat_metric(""))

    def test_upcoming_weights_sum_to_one_and_long_courses_boost_driving(self):
        labels = list(gep.DEFAULT_KEY_STATS)
        normal = gep.upcoming_weights(labels, {"length": "Normal"})
        longc = gep.upcoming_weights(labels, {"length": "Long"})
        self.assertAlmostEqual(sum(w["w"] for w in normal), 1.0, places=6)
        self.assertAlmostEqual(sum(w["w"] for w in longc), 1.0, places=6)
        td_n = [w["w"] for w in normal if w["metric"] == "total_driving"][0]
        td_l = [w["w"] for w in longc if w["metric"] == "total_driving"][0]
        self.assertGreater(td_l, td_n)
        # rank-style stats are lower-is-better
        self.assertTrue([w for w in normal if w["metric"] == "ball_striking"][0]["lower_better"])

    def test_percentile_scores(self):
        p = gep.percentile_scores({"a": 3.0, "b": 1.0, "c": 2.0, "d": None})
        self.assertEqual(p["a"], 100.0)
        self.assertEqual(p["b"], 0.0)
        self.assertEqual(p["c"], 50.0)
        self.assertIsNone(p["d"])

    def test_display_names(self):
        self.assertEqual(gep.display_name("AT&T PEBBLE BEACH PRO-AM"), "AT&T Pebble Beach Pro-Am")
        self.assertEqual(gep.display_name("WM PHOENIX OPEN"), "WM Phoenix Open")
        self.assertEqual(gep.display_name("TEXAS CHILDREN'S HOUSTON OPEN"), "Texas Children's Houston Open")
        self.assertEqual(gep.display_location("SAN DIEGO, CA"), "San Diego, CA")

    def test_atomic_write_is_compact_and_drops_none(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.json"
            n = gep.write_json_atomic(p, {"a": 1, "b": None, "c": {"d": None, "e": 2}})
            txt = p.read_text()
            self.assertEqual(json.loads(txt), {"a": 1, "c": {"e": 2}})
            self.assertNotIn(" ", txt)
            self.assertEqual(n, len(txt.encode()))
            self.assertEqual([f.name for f in Path(d).iterdir()], ["x.json"])


def _write_fixture(d: Path, with_future_schedule: bool = False, official_field: bool = False) -> None:
    players = [
        (1, "Scheffler, Scottie", 1, 2.9), (2, "McIlroy, Rory", 2, 2.1), (3, "Burns, Sam", 3, 1.8),
        (4, "Åberg, Ludvig", 4, 1.7), (5, "Lowry, Shane", 5, 1.2), (6, "Kim, Tom", 6, 1.0),
    ]
    pd.DataFrame([
        {"dg_id": i, "player_name": n, "datagolf_rank": r, "country": "USA", "owgr_rank": r, "primary_tour": "PGA"}
        for i, n, r, _ in players
    ]).to_csv(d / "dg_rankings.csv", index=False)
    pd.DataFrame([
        {"dg_id": i, "player_name": n, "sg_total": sg, "sg_ott": sg / 4, "sg_app": sg / 3, "sg_arg": 0.1,
         "sg_putt": sg / 5, "driving_dist": 5.0, "driving_acc": 0.01}
        for i, n, r, sg in players
    ]).to_csv(d / "dg_skill_ratings.csv", index=False)
    pd.DataFrame([
        {"player": "Scottie Scheffler", "Ball_Striking": 20, "Total_Driving": 100, "Birdie_or_Better_Percentage": "27%",
         "Bogey_Avoidance": "10%", "Par_5_Scoring": "23' 0\""},
        {"player": "Rory McIlroy", "Ball_Striking": 140, "Total_Driving": 170, "Birdie_or_Better_Percentage": "24%",
         "Bogey_Avoidance": "14%", "Par_5_Scoring": "25' 9\""},
    ]).to_csv(d / "pga_season_stats.csv", index=False)

    sched = [
        {"tour": "pga", "event_id": 6, "event_name": "Sony Open in Hawaii", "course": "Waialae Country Club",
         "location": "Honolulu, HI", "start_date": "2026-01-15", "status": "completed", "season": 2026},
        {"tour": "pga", "event_id": 2, "event_name": "The American Express", "course": "Pete Dye Stadium Course",
         "location": "La Quinta, CA", "start_date": "2026-01-22", "status": "completed", "season": 2026},
        {"tour": "pga", "event_id": 14, "event_name": "Masters Tournament", "course": "Augusta National Golf Club",
         "location": "Augusta, GA", "start_date": "2026-04-09", "status": "completed", "season": 2026},
    ]
    if with_future_schedule:
        sched.append({"tour": "pga", "event_id": 2, "event_name": "The American Express",
                      "course": "Pete Dye Stadium Course", "location": "La Quinta, CA",
                      "start_date": "2027-01-21", "status": "upcoming", "season": 2027})
    pd.DataFrame(sched).to_csv(d / "dg_schedule.csv", index=False)

    pd.DataFrame([
        {"SEASON": 2027, "TOURNAMENT": "THE AMERICAN EXPRESS", "COURSE NAME": "PETE DYE STADIUM COURSE",
         "LOCATION": "LA QUINTA, CA", "TOURNAMENT FINISHING DATE": "1/24/2027", "STYLE": "Seaside",
         "KEY STAT 1": "STROKES GAINED APPROACH", "KEY STAT 2": "BALL STRIKING"},
        {"SEASON": 2027, "TOURNAMENT": "QATAR MASTERS", "COURSE NAME": "DOHA GC", "LOCATION": "DOHA",
         "TOURNAMENT FINISHING DATE": "2/6/2027"},
        {"SEASON": 2027, "TOURNAMENT": "MASTERS TOURNAMENT", "COURSE NAME": "AUGUSTA NATIONAL",
         "LOCATION": "AUGUSTA, GA", "TOURNAMENT FINISHING DATE": "4/11/2027", "STYLE": "Parkland"},
        {"SEASON": 2027, "TOURNAMENT": "PGA CHAMPIONSHIP", "COURSE NAME": "PGA FRISCO",
         "LOCATION": "FRISCO, TX", "TOURNAMENT FINISHING DATE": "5/23/2027"},
        {"SEASON": 2027, "TOURNAMENT": "U.S. OPEN", "COURSE NAME": "PEBBLE BEACH GOLF LINKS",
         "LOCATION": "PEBBLE BEACH, CA", "TOURNAMENT FINISHING DATE": "6/20/2027"},
        {"SEASON": 2027, "TOURNAMENT": "THE OPEN CHAMPIONSHIP", "COURSE NAME": "ST ANDREWS (OLD COURSE)",
         "LOCATION": "FIFE, SCOTLAND", "TOURNAMENT FINISHING DATE": "7/18/2027"},
    ]).to_csv(d / "pre_tournament_preview.csv", index=False)

    pd.DataFrame([
        {"course_name": "Augusta National Golf Club", "event_name": "Masters Tournament", "STYLE": "PARKLAND",
         "GREENS": "BENT", "YARDAGE": 7475, "PAR": 72},
    ]).to_csv(d / "course_metadata.csv", index=False)

    rows = []
    events = [
        ("pga", "The American Express", "Pete Dye Stadium Course", "1/26/2025", 2025),
        ("pga", "Masters Tournament", "Augusta National Golf Club", "4/13/2025", 2025),
        ("pga", "PGA Championship", "Quail Hollow-PGA Championship", "45700", 2025),  # Excel serial
        ("pga", "U.S. Open", "Oakmont Country Club", "6/15/2025", 2025),
        ("pga", "The Open Championship", "Royal Portrush Golf Club", "7/20/2025", 2025),
        ("pga", "Sony Open in Hawaii", "Waialae Country Club", "1/18/2026", 2026),
        ("euro", "Qatar Masters", "doha gc", "2/8/2026", 2026),
    ]
    for tour, ev, course, dt, season in events:
        for idx, (i, n, r, sg) in enumerate(players):
            for rnd_ in (1, 2, 3, 4):
                rows.append({"tour": tour, "season": season, "event_completed": dt, "event_name": ev,
                             "event_id": 1, "player_name": n, "dg_id": i,
                             "fin_text": "CUT" if idx == 5 else str(idx + 1),
                             "course_name": course, "sg_total": sg - idx * 0.4, "driving_dist": 300})
    pd.DataFrame(rows).to_csv(d / "pga_tour_player_logs_2025_PGA.csv", index=False)

    if official_field:
        pd.DataFrame([
            {"tour": "pga", "event_name": "The American Express", "date_start": "2027-01-21",
             "dg_id": i, "player_name": n}
            for i, n, r, _ in players
        ] + [
            {"tour": "pga", "event_name": "The American Express", "date_start": "2027-01-21",
             "dg_id": 100 + j, "player_name": f"Extra, Player{j}"}
            for j in range(16)
        ]).to_csv(d / "dg_field.csv", index=False)
        pd.DataFrame([
            {"tour": "pga", "event_name": "The American Express", "dg_id": i, "player_name": n,
             "win": 0.1, "top_10": 0.4, "make_cut": 0.8}
            for i, n, r, _ in players
        ]).to_csv(d / "dg_pre_tournament.csv", index=False)


class TestBuild(unittest.TestCase):
    def test_offseason_fallback_to_preview_and_pga_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            _write_fixture(d)
            self.assertEqual(gep.main(["--data-dir", str(d), "--today", "2026-12-26"]), 0)
            up = json.loads((d / gep.UPCOMING_OUT).read_text())
            self.assertEqual(up["schedule_source"], "pre_tournament_preview")
            names = [e["event_name"] for e in up["events"]]
            self.assertIn("The American Express", names)
            self.assertNotIn("Qatar Masters", names)
            ev = up["events"][0]
            self.assertEqual(ev["field_status"], "projected")
            self.assertEqual(ev["course"], "Pete Dye Stadium Course")
            self.assertTrue(ev["key_stats"])
            g = ev["golfers"]
            self.assertEqual(len(g), 6)
            fits = [x["fit_score"] for x in g]
            self.assertEqual(fits, sorted(fits, reverse=True))
            for x in g:
                self.assertGreaterEqual(x["fit_score"], 0)
                self.assertLessEqual(x["fit_score"], 100)
                for key in ("name", "dg_rank", "fit_score", "course_history", "stat_fit_score", "recent_form",
                            "sg_total", "sg_ott", "sg_app", "sg_arg", "sg_putt"):
                    self.assertIn(key, x)
            scheff = [x for x in g if x["name"] == "Scheffler, Scottie"][0]
            self.assertGreaterEqual(scheff["course_history"]["starts"], 1)
            self.assertEqual(scheff["course_history"]["best_finish"], 1)

    def test_future_schedule_and_official_field_with_probs(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            _write_fixture(d, with_future_schedule=True, official_field=True)
            gep.main(["--data-dir", str(d), "--today", "2026-12-26"])
            up = json.loads((d / gep.UPCOMING_OUT).read_text())
            self.assertEqual(up["schedule_source"], "dg_schedule")
            ev = up["events"][0]
            self.assertEqual(ev["event_name"], "The American Express")
            self.assertEqual(ev["start_date"], "2027-01-21")
            self.assertEqual(ev["field_status"], "official")
            self.assertTrue(ev["has_probs"])
            self.assertIn("win_prob", ev["golfers"][0])

    def test_majors_preset(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            _write_fixture(d)
            gep.main(["--data-dir", str(d), "--today", "2026-12-26"])
            mj = json.loads((d / gep.MAJORS_OUT).read_text())
            self.assertEqual([m["key"] for m in mj["majors"]], ["masters", "pga", "us_open", "open"])
            venues = {m["key"]: m["course"] for m in mj["majors"]}
            self.assertEqual(venues["masters"], "Augusta National")
            self.assertEqual(venues["pga"], "PGA Frisco")
            self.assertEqual(venues["us_open"], "Pebble Beach Golf Links")
            self.assertEqual(venues["open"], "St Andrews (Old Course)")
            for m in mj["majors"]:
                self.assertAlmostEqual(sum(k["weight"] for k in m["key_stats"]), 1.0, places=2)
                for g in m["golfers"]:
                    for key in ("fit_score", "dg_rank", "major_course_history", "all_majors_history",
                                "key_stat_fit", "recent_form"):
                        self.assertIn(key, g)
            masters = mj["majors"][0]
            sch = [g for g in masters["golfers"] if g["name"] == "Scheffler, Scottie"][0]
            self.assertEqual(sch["major_course_history"]["starts"], 1)
            self.assertEqual(sch["all_majors_history"]["starts"], 4)
            # Excel serial date in the PGA Championship logs was parsed (history counted)
            pga = mj["majors"][1]
            sch = [g for g in pga["golfers"] if g["name"] == "Scheffler, Scottie"][0]
            self.assertEqual(sch["major_course_history"]["starts"], 1)

    def test_missing_files_do_not_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            self.assertEqual(gep.main(["--data-dir", str(d), "--today", "2026-12-26"]), 0)
            up = json.loads((d / gep.UPCOMING_OUT).read_text())
            mj = json.loads((d / gep.MAJORS_OUT).read_text())
            self.assertEqual(up["events"], [])
            self.assertEqual(len(mj["majors"]), 4)

    def test_real_repo_outputs_are_compact(self):
        up_p = ROOT / "data" / gep.UPCOMING_OUT
        mj_p = ROOT / "data" / gep.MAJORS_OUT
        if not up_p.exists() or not mj_p.exists():
            self.skipTest("generated preview JSON not present")
        self.assertLess(up_p.stat().st_size, 500 * 1024)
        self.assertLess(mj_p.stat().st_size, 500 * 1024)
        up = json.loads(up_p.read_text())
        self.assertGreater(len(up["events"]), 0)
        for e in up["events"]:
            self.assertGreaterEqual(len(e["golfers"]), 50)
            self.assertIn(e["field_status"], ("official", "projected"))


if __name__ == "__main__":
    unittest.main()
