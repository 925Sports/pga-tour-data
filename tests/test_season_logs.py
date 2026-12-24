#!/usr/bin/env python3
"""Unit tests for the automated Data Golf historical season-logs & preview pipelines."""
from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_season_logs as bsl  # noqa: E402
import generate_pre_tournament_preview as gptp  # noqa: E402


class TestSeasonLogsPipeline(unittest.TestCase):
    def test_headers_exact_142_and_duplicate_green_speeds(self):
        self.assertEqual(len(bsl.HEADERS), 142)
        self.assertEqual(bsl.HEADERS[0], "tour")
        self.assertEqual(bsl.HEADERS[35], "outright_season")
        self.assertEqual(bsl.HEADERS[46], "dfs_season")
        self.assertEqual(bsl.HEADERS[59], "Birdie Or Better %")
        self.assertEqual(bsl.HEADERS[90], "Name Adjusted")
        self.assertEqual(bsl.HEADERS[97], "GREEN SPEEDS")
        self.assertEqual(bsl.HEADERS[136], "GREEN SPEEDS")
        self.assertEqual(bsl.HEADERS[141], "RAIN")

    def test_name_adjusted_formatting(self):
        self.assertEqual(bsl.format_name_adjusted("Gotterup, Chris"), "Chris Gotterup")
        self.assertEqual(bsl.format_name_adjusted("Potter, Jr., Ted"), "Ted Potter, Jr.")
        self.assertEqual(bsl.format_name_adjusted("Tiger Woods"), "Tiger Woods")

    def test_join_and_calculated_columns(self):
        rounds = [
            {
                "tour": "pga",
                "year": "2026",
                "season": "2026",
                "event_completed": "1/18/2026",
                "event_name": "Sony Open in Hawaii",
                "event_id": "6",
                "player_name": "Gotterup, Chris",
                "dg_id": "27774",
                "fin_text": "1",
                "round_num": "1",
                "course_name": "Waialae Country Club",
                "course_num": "6",
                "course_par": "70",
                "round_score": "63",
                "driving_dist": "310",
                "driving_acc": "0.70",
                "gir": "0.80",
                "prox_fw": "20.0",
                "eagles_or_better": "0",
                "birdies": "8",
                "pars": "9",
                "bogies": "1",
                "doubles_or_worse": "0",
            },
            {
                "tour": "pga",
                "year": "2026",
                "season": "2026",
                "event_completed": "1/18/2026",
                "event_name": "Sony Open in Hawaii",
                "event_id": "6",
                "player_name": "Dunlap, Nick",
                "dg_id": "28270",
                "fin_text": "T20",
                "round_num": "1",
                "course_name": "Waialae Country Club",
                "course_num": "6",
                "course_par": "70",
                "round_score": "68",
                "driving_dist": "290",
                "driving_acc": "0.50",
                "gir": "0.60",
                "prox_fw": "30.0",
                "eagles_or_better": "0",
                "birdies": "4",
                "pars": "14",
                "bogies": "0",
                "doubles_or_worse": "0",
            },
            {
                "tour": "pga",
                "year": "2026",
                "season": "2026",
                "event_completed": "1/18/2026",
                "event_name": "Sony Open in Hawaii",
                "event_id": "6",
                "player_name": "Missed, Cut",
                "dg_id": "99999",
                "fin_text": "CUT",
                "round_num": "1",
                "course_name": "Waialae Country Club",
                "course_num": "6",
                "course_par": "70",
                "round_score": "74",
                "driving_dist": "280",
                "driving_acc": "0.45",
                "gir": "0.55",
                "prox_fw": "35.0",
                "eagles_or_better": "0",
                "birdies": "2",
                "pars": "10",
                "bogies": "5",
                "doubles_or_worse": "1",
            },
        ]
        outrights = [
            {
                "dg_id": "27774",
                "event_id": "6",
                "season": "2026",
                "book": "draftkings",
                "market": "win",
                "open_odds": "45/1",
                "close_odds": "50/1",
                "outcome": "1",
                "bet_outcome_numeric": "1",
            }
        ]
        dfs_rows = [
            {
                "dg_id": "27774",
                "event_id": "6",
                "season": "2026",
                "site": "draftkings",
                "salary": "8500",
                "ownership": "0.069",
                "total_pts": "120",
            }
        ]

        joined = bsl.join_raw_sources("pga", rounds, outrights, dfs_rows)
        self.assertEqual(len(joined), 3)
        self.assertEqual(joined[0][39], "45/1")   # outright_open_odds
        self.assertEqual(joined[0][49], "8500")   # dfs_salary
        self.assertEqual(joined[0][58], "120")    # dfs_total_pts
        self.assertEqual(joined[1][49], "")       # no DFS match for Dunlap

        lookup = bsl.CourseMetadataLookup()
        computed = bsl.compute_calculated_columns(joined, course_lookup=lookup, fill_course_meta=True)
        got = computed[0]
        dun = computed[1]

        # Birdie Or Better % = (8/18)*100
        self.assertAlmostEqual(float(got[59]), 44.444444444, places=5)
        # Birdie to Bogey Ratio = 8/1 = 8; Dunlap has 0 bogeys -> blank
        self.assertEqual(got[60], "8")
        self.assertEqual(dun[60], "")
        # Bogey Avoidance % = (17/18)*100; Dunlap = 100
        self.assertAlmostEqual(float(got[61]), 94.444444444, places=5)
        self.assertEqual(dun[61], "100")
        # Field Num Players = 3, Field Sum Birdies = 14
        self.assertEqual(got[66], "3")
        self.assertEqual(got[63], "14")
        # Field Avg Dist = (310+290+280)/3 = 293.333333...
        self.assertAlmostEqual(float(got[78]), 293.333333333, places=5)
        # Clean sg_driving_dist = 310 - 293.333333 = +16.666667
        self.assertAlmostEqual(float(got[73]), 16.666666667, places=5)
        # Clean SG Prox FW = Field Prox FW (28.333333) - 20.0 = +8.333333 (closer to hole = positive)
        self.assertAlmostEqual(float(got[88]), 8.333333333, places=5)
        # Name Adjusted, WINNER, WINNING SCORE, course metadata (Waialae -> HAWAII)
        self.assertEqual(got[90], "Chris Gotterup")
        self.assertEqual(got[116], "CHRIS GOTTERUP")
        self.assertEqual(got[115], "-7")
        self.assertEqual(got[91], "HAWAII")
        self.assertEqual(got[131], "1")

    def test_incremental_merge_preserves_prior_events(self):
        prior_row = [""] * len(bsl.HEADERS)
        prior_row[0] = "pga"
        prior_row[4] = "Prior Event"
        prior_row[5] = "1"
        prior_row[6] = "Woods, Tiger"
        prior_row[7] = "100"
        prior_row[9] = "1"
        prior_row[117] = "CUSTOM_SENTINEL_VALUE"  # must be preserved untouched

        fresh_same = list(prior_row)
        fresh_same[117] = ""  # fresh pull wouldn't have external sentinel

        new_ev_row = [""] * len(bsl.HEADERS)
        new_ev_row[0] = "pga"
        new_ev_row[4] = "New Event"
        new_ev_row[5] = "2"
        new_ev_row[6] = "Scheffler, Scottie"
        new_ev_row[7] = "200"
        new_ev_row[9] = "1"
        new_ev_row[12] = "72"
        new_ev_row[15] = "66"
        new_ev_row[30] = "0"
        new_ev_row[31] = "6"
        new_ev_row[33] = "0"
        new_ev_row[34] = "0"

        merged, info = bsl.merge_incremental(
            existing_rows=[prior_row],
            fresh_rows=[fresh_same, new_ev_row],
            tours_fetched={"pga"},
            rebuild=False,
        )
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0][117], "CUSTOM_SENTINEL_VALUE")
        self.assertEqual(merged[1][90], "Scottie Scheffler")
        self.assertEqual(len(info["events_added"]), 1)
        self.assertEqual(len(info["events_updated"]), 0)

    def test_preview_helpers_and_upsert(self):
        self.assertEqual(gptp.fix_date_typo("8/9/22026"), "8/9/2026")
        self.assertEqual(gptp.fix_date_typo("8/2/2026"), "8/2/2026")
        self.assertAlmostEqual(gptp.parse_coord("36.014° N"), 36.014, places=3)
        self.assertAlmostEqual(gptp.parse_coord("79.887° W"), -79.887, places=3)

        sched = [
            {"event_name": "Past Event", "start_date": "2026-01-01"},
            {"event_name": "Current Event", "start_date": "2026-05-07"},
            {"event_name": "Future Event", "start_date": "2026-06-01"},
        ]
        picked = gptp.pick_upcoming_event(sched, date(2026, 5, 8))
        self.assertIsNotNone(picked)
        self.assertEqual(picked["event_name"], "Current Event")

        meta = gptp.load_course_metadata()
        row = gptp.build_preview_row(
            "pga",
            {
                "event_name": "Sony Open in Hawaii",
                "course": "Waialae Country Club",
                "start_date": "2027-01-14",
                "season": 2027,
            },
            meta,
            fetch_weather=False,
        )
        self.assertEqual(len(row), len(gptp.PREVIEW_HEADERS))
        self.assertEqual(row[0], "1/17/2027")
        self.assertEqual(row[4], "HAWAII")
        self.assertTrue(row[37])  # KEY STAT 1 populated

        updated = gptp.upsert_preview_row([], row)
        self.assertEqual(len(updated), 1)
        row2 = list(row)
        row2[24] = "GOOD"
        updated2 = gptp.upsert_preview_row(updated, row2)
        self.assertEqual(len(updated2), 1)
        self.assertEqual(updated2[0][24], "GOOD")


if __name__ == "__main__":
    unittest.main()
