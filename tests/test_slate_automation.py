"""Tests for Data Golf / pga-props-data slate + upcoming field automation."""
from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import generate_slate_data as slate  # noqa: E402
import generate_upcoming_field as uf  # noqa: E402


def write_csv(path: Path, rows, fields=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = fields or list(rows[0].keys())
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow(r)


def read_csv(path: Path):
    with path.open(newline="", encoding="utf-8-sig") as f:
        rd = csv.DictReader(f)
        return rd.fieldnames, list(rd)


TEETIMES = json.dumps([
    {"course_name": "Albany", "round_num": 1, "start_hole": 1, "teetime": "2027-01-07 08:24", "wave": "early"},
    {"course_name": "Albany", "round_num": 2, "start_hole": 10, "teetime": "2027-01-08 12:10", "wave": "late"},
])


def dg_field_rows(event="Sony Open", start="2027-01-07", tour="pga"):
    return [
        {"tour": tour, "event_name": event, "course_name": "Albany", "date_start": start, "current_round": "1",
         "am": "0", "country": "USA", "dg_id": "18417", "dg_rank": "1", "owgr_rank": "1",
         "player_name": "Scheffler, Scottie", "player_num": "46046", "pre_tourn_pageviews": "10",
         "teetimes": TEETIMES, "tour_rank": "1"},
        {"tour": tour, "event_name": event, "course_name": "Albany", "date_start": start, "current_round": "1",
         "am": "0", "country": "USA", "dg_id": "19895", "dg_rank": "", "owgr_rank": "3",
         "player_name": "Schauffele, Xander", "player_num": "48081", "pre_tourn_pageviews": "8",
         "teetimes": TEETIMES, "tour_rank": "2"},
    ]


class UpcomingFieldTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        write_csv(self.d / "dg_schedule.csv", [
            {"event_name": "Sony Open in Hawaii", "event_id": "6", "start_date": "2027-01-07", "course": "Waialae"},
        ])
        write_csv(self.d / "dg_rankings.csv", [
            {"dg_id": "19895", "datagolf_rank": "2", "owgr_rank": "3", "country": "USA"},
        ])
        write_csv(self.d / "upcoming_field.csv", [
            {c: "" for c in uf.UPCOMING_FIELD_COLUMNS} | {"tour": "pga", "event_name": "Old Event", "player_name": "Doe, John"},
        ], uf.UPCOMING_FIELD_COLUMNS)

    def tearDown(self):
        self.tmp.cleanup()

    def test_in_season_builds_exact_schema(self):
        rows = dg_field_rows() + dg_field_rows(event="Next Event", start="2027-01-14", tour="upcoming_pga")
        write_csv(self.d / "dg_field.csv", rows)
        status = uf.generate(self.d, today=datetime(2027, 1, 5))
        self.assertEqual(status, "written")
        header, out = read_csv(self.d / "upcoming_field.csv")
        self.assertEqual(header, uf.UPCOMING_FIELD_COLUMNS)
        self.assertEqual(len(out), 4)
        first = out[0]
        self.assertEqual(first["player_name"], "Scheffler, Scottie")
        self.assertEqual(first["event_id"], "6")  # matched schedule by start date + token
        self.assertEqual(first["date_end"], "2027-01-10")
        self.assertEqual(first["r1_teetime"], "08:24")
        self.assertEqual(first["r1_start_hole"], "1")
        self.assertEqual(first["r1_wave"], "early")
        self.assertEqual(json.loads(first["teetimes_json"])[1]["round_num"], 2)
        self.assertEqual(out[1]["dg_rank"], "2")  # filled from rankings
        self.assertEqual({r["tour"] for r in out}, {"pga", "upcoming_pga"})

    def test_empty_feed_keeps_existing(self):
        before = (self.d / "upcoming_field.csv").read_text()
        write_csv(self.d / "dg_field.csv", [], ["tour", "event_name", "player_name"])
        status = uf.generate(self.d, today=datetime(2027, 1, 5))
        self.assertEqual(status, "kept-empty")
        self.assertEqual((self.d / "upcoming_field.csv").read_text(), before)

    def test_missing_dg_field_file_keeps_existing(self):
        before = (self.d / "upcoming_field.csv").read_text()
        self.assertEqual(uf.generate(self.d), "kept-empty")
        self.assertEqual((self.d / "upcoming_field.csv").read_text(), before)

    def test_finished_event_offseason_keeps_existing(self):
        before = (self.d / "upcoming_field.csv").read_text()
        write_csv(self.d / "dg_field.csv", dg_field_rows(start="2026-12-10"))
        status = uf.generate(self.d, today=datetime(2026, 12, 27))
        self.assertEqual(status, "kept-offseason")
        self.assertEqual((self.d / "upcoming_field.csv").read_text(), before)

    def test_finished_event_written_when_no_existing_file(self):
        (self.d / "upcoming_field.csv").unlink()
        write_csv(self.d / "dg_field.csv", dg_field_rows(start="2026-12-10"))
        self.assertEqual(uf.generate(self.d, today=datetime(2026, 12, 27)), "written")

    def test_fallback_sheets_only_when_empty(self):
        write_csv(self.d / "dg_field.csv", dg_field_rows())
        with mock.patch.object(uf, "_fallback_sheet", return_value=True) as fb:
            self.assertEqual(uf.generate(self.d, fallback_sheets=True, today=datetime(2027, 1, 5)), "written")
            fb.assert_not_called()
        (self.d / "dg_field.csv").unlink()
        with mock.patch.object(uf, "_fallback_sheet", return_value=True) as fb:
            self.assertEqual(uf.generate(self.d, fallback_sheets=True), "sheet-fallback")
            fb.assert_called_once()

    def test_repo_committed_field_schema_matches(self):
        header, _ = read_csv(ROOT / "data" / "upcoming_field.csv")
        self.assertEqual(header, uf.UPCOMING_FIELD_COLUMNS)


DFS_FIELDS = ["tour", "event_name", "site", "slate", "dg_id", "player_name", "proj_ownership",
              "proj_points_total", "r1_teetime", "salary", "site_name_id"]
OUT_FIELDS = ["tour", "event_name", "market", "dg_id", "player_name", "draftkings", "fanduel", "bet365",
              "betmgm", "dg_baseline", "dg_baseline_history_fit"]


class SlateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name) / "data"
        self.props = Path(self.tmp.name) / "props"
        self.d.mkdir()
        write_csv(self.d / "dg_field.csv", dg_field_rows())
        write_csv(self.d / "dg_dfs_projections.csv", [
            {"tour": "pga", "event_name": "Sony Open", "site": "draftkings", "slate": "main", "dg_id": "18417",
             "player_name": "Scheffler, Scottie", "proj_ownership": "25.5", "proj_points_total": "90.1",
             "r1_teetime": "08:24 am", "salary": "14000", "site_name_id": "Scottie Scheffler (45162893)"},
            {"tour": "pga", "event_name": "Sony Open", "site": "draftkings", "slate": "main", "dg_id": "19895",
             "player_name": "Schauffele, Xander", "proj_ownership": "18", "proj_points_total": "85",
             "r1_teetime": "08:35 am", "salary": "11000", "site_name_id": "Xander Schauffele (45162894)"},
        ], DFS_FIELDS)
        write_csv(self.d / "dg_outrights.csv", [
            {"tour": "pga", "event_name": "Sony Open", "market": m, "dg_id": "18417", "player_name": "Scheffler, Scottie",
             "draftkings": "+450", "fanduel": "+500", "bet365": "+475", "betmgm": "", "dg_baseline": "",
             "dg_baseline_history_fit": "+460"}
            for m in ("win", "top_5", "top_10")
        ] + [
            {"tour": "pga", "event_name": "Sony Open", "market": "win", "dg_id": "19895", "player_name": "Schauffele, Xander",
             "draftkings": "+900", "fanduel": "", "bet365": "+850", "betmgm": "", "dg_baseline": "",
             "dg_baseline_history_fit": "+880"},
        ], OUT_FIELDS)
        write_csv(self.d / "dg_pre_tournament.csv", [
            {"event_name": "Sony Open", "player_name": "Scheffler, Scottie", "win": "0.18", "top_5": "0.45",
             "top_10": "0.6", "top_20": "0.75", "make_cut": "0.95"},
        ])
        write_csv(self.d / "player_info.csv", [
            {"Player's Name": "Scottie Scheffler", "Headshot Link": "https://img.example/scottie.png"},
        ])
        # Existing committed slate files (schemas must be preserved)
        write_csv(self.d / "dk_salaries.csv", [{c: "x" for c in slate.DK_SALARIES_FIELDS}], slate.DK_SALARIES_FIELDS)
        write_csv(self.d / "betting_odds.csv", [{c: "x" for c in slate.BETTING_FIELDS}], slate.BETTING_FIELDS)
        write_csv(self.d / "fantasy_points.csv", [{c: "x" for c in slate.FANTASY_FIELDS}], slate.FANTASY_FIELDS)
        write_csv(self.d / "props_combined.csv", [{c: "old" for c in slate.PROPS_COMBINED_FIELDS}], slate.PROPS_COMBINED_FIELDS)
        write_csv(self.d / "underdog.csv", [{c: "old" for c in slate.UNDERDOG_FIELDS}], slate.UNDERDOG_FIELDS)
        write_csv(self.d / "prizepicks.csv", [{c: "old" for c in slate.PRIZEPICKS_FIELDS}], slate.PRIZEPICKS_FIELDS)
        self.today = datetime(2027, 1, 5)

    def tearDown(self):
        self.tmp.cleanup()

    def _props(self, underdog=True, prizepicks=True, status="ok"):
        if underdog:
            write_csv(self.props / "underdog" / "underdog_lines.csv", [
                {"source": "Underdog", "id": "u1", "player_id": "1", "player_name": "Scottie Scheffler",
                 "stat_type": "Birdies Or Better", "line": "4.5", "over_odds": "-120", "under_odds": "-110",
                 "sport_id": "PGA", "match_title": "Sony Open R1", "scheduled_at": "2027-01-07T18:00:00Z"},
                {"source": "Underdog", "id": "u2", "player_id": "2", "player_name": "Xander Schauffele",
                 "stat_type": "round_strokes", "line": "68.5", "over_odds": "-115", "under_odds": "",
                 "sport_id": "PGA", "match_title": "Sony Open R1", "scheduled_at": "2027-01-07T18:00:00Z"},
            ])
        if prizepicks:
            write_csv(self.props / "prizepicks" / "prizepicks_golf.csv", [
                {"source": "PrizePicks", "league": "PGA", "player_id": "9", "player_name": "Scottie Scheffler",
                 "position": "G", "team": "", "stat_type": "Birdies or Better", "line_score": "5.5",
                 "start_time": "2027-01-07T13:00:00.000-05:00", "status": "pre_game", "data_id": "77"},
            ])
        self.props.mkdir(parents=True, exist_ok=True)
        (self.props / "source_status.json").write_text(json.dumps({"sources": {
            "underdog": {"status": status if underdog else "off_season_empty"},
            "prizepicks": {"status": status if prizepicks else "off_season_empty"},
        }}))

    def test_in_season_synthesis_schemas_and_values(self):
        self._props()
        st = slate.generate(self.d, props_dir=self.props, today=self.today)
        self.assertEqual(st, {"dk_salaries": "datagolf", "betting_odds": "datagolf",
                              "fantasy_points": "datagolf", "props": "pga-props-data"})

        header, sal = read_csv(self.d / "dk_salaries.csv")
        self.assertEqual(header, slate.DK_SALARIES_FIELDS)
        self.assertEqual(sal[0]["player_name"], "Scottie Scheffler")
        self.assertEqual(sal[0]["salary"], "14000")
        self.assertEqual(sal[0]["slate_type"], "Classic")
        self.assertEqual(sal[0]["tournament"], "Sony Open")
        self.assertEqual(sal[0]["draftable_id"], "45162893")
        self.assertEqual(sal[0]["player_image"], "https://img.example/scottie.png")

        header, odds = read_csv(self.d / "betting_odds.csv")
        self.assertEqual(header, slate.BETTING_FIELDS)
        win = next(r for r in odds if r["market"] == "win" and r["player_name"] == "Scottie Scheffler")
        self.assertEqual(win["tour"], "PGA")
        self.assertEqual(win["player_name_raw"], "Scheffler, Scottie")
        self.assertEqual(float(win["average_odds"]), 475.0)
        self.assertEqual(win["odds_draftkings"], "+450")
        self.assertEqual(win["odds_datagolf_baseline"], "+460")
        self.assertAlmostEqual(float(win["implied_probability"].rstrip("%")), 17.39, places=2)
        self.assertEqual(win["true_implied_probability"], "18.00%")
        self.assertEqual({r["market"] for r in odds}, {"win", "top_5", "top_10"})

        header, fp = read_csv(self.d / "fantasy_points.csv")
        self.assertEqual(header, slate.FANTASY_FIELDS)
        row = fp[0]
        self.assertEqual(row["Slate-Tournament"], "Classic: Sony Open")
        self.assertEqual(row["Fantasy Points"], "90.1")
        self.assertEqual(row["Ownership"], "25.5")
        self.assertEqual(row["Game Start Time"], "1/7/2027")
        self.assertEqual(row["Made Cut"], "0.95")
        self.assertEqual(row["Win"], "475.0 (0.17)")

        header, ud = read_csv(self.d / "underdog.csv")
        self.assertEqual(header, slate.UNDERDOG_FIELDS)
        self.assertEqual(ud[1]["Stat Description"], "Round Strokes")
        header, pp = read_csv(self.d / "prizepicks.csv")
        self.assertEqual(header, slate.PRIZEPICKS_FIELDS)

        header, comb = read_csv(self.d / "props_combined.csv")
        self.assertEqual(header, slate.PROPS_COMBINED_FIELDS)
        scottie = next(r for r in comb if r["player_name"] == "Scottie Scheffler")
        self.assertEqual(scottie["stat_type"], "Birdies Or Better")
        self.assertEqual(scottie["prizepicks_line"], "5.5")
        self.assertEqual(scottie["underdog_line"], "4.5")
        self.assertEqual(scottie["average_line"], "5.0")
        self.assertEqual(scottie["higher_price_ud"], "-120")
        self.assertEqual(scottie["date"], "2027-01-07")
        self.assertEqual(len(comb), 2)

    def test_one_book_empty_keeps_other_book_previous_rows(self):
        self._props(prizepicks=False)
        slate.generate(self.d, props_dir=self.props, today=self.today)
        _, pp = read_csv(self.d / "prizepicks.csv")
        self.assertEqual(pp[0]["Source"], "old")
        _, ud = read_csv(self.d / "underdog.csv")
        self.assertEqual(ud[0]["Player Name"], "Scottie Scheffler")

    def test_offseason_empty_feeds_preserve_everything(self):
        for f in ("dg_dfs_projections.csv", "dg_outrights.csv"):
            (self.d / f).unlink()
        self._props(underdog=False, prizepicks=False)
        write_csv(self.props / "underdog" / "underdog_lines.csv",
                  [{"source": "Underdog", "id": "x", "player_id": "", "stat_type": "", "line": ""}],
                  ["source", "id", "player_id", "stat_type", "line"])
        before = {p.name: p.read_text() for p in self.d.glob("*.csv")}
        st = slate.generate(self.d, props_dir=self.props, today=self.today)
        self.assertEqual(st["dk_salaries"], "kept-empty")
        self.assertEqual(st["betting_odds"], "kept-empty")
        self.assertEqual(st["fantasy_points"], "kept-empty")
        self.assertEqual(st["props"], "kept-empty")
        for name, text in before.items():
            self.assertEqual((self.d / name).read_text(), text, name)

    def test_offseason_finished_event_preserves_slate(self):
        write_csv(self.d / "dg_field.csv", dg_field_rows(event="Hero World Challenge", start="2026-12-03"))
        for f in ("dg_dfs_projections.csv", "dg_outrights.csv"):
            rows = slate.read_csv(self.d / f)
            for r in rows:
                r["event_name"] = "Hero World Challenge"
            write_csv(self.d / f, rows)
        self._props(underdog=False, prizepicks=False)
        before = {n: (self.d / n).read_text() for n in ("dk_salaries.csv", "betting_odds.csv", "fantasy_points.csv", "props_combined.csv")}
        st = slate.generate(self.d, props_dir=self.props, today=datetime(2026, 12, 27))
        self.assertEqual(st["dk_salaries"], "kept-offseason")
        self.assertEqual(st["betting_odds"], "kept-offseason")
        self.assertEqual(st["fantasy_points"], "kept-offseason")
        for n, t in before.items():
            self.assertEqual((self.d / n).read_text(), t, n)

    def test_stale_props_snapshot_marked_offseason_is_ignored(self):
        self._props(status="off_season_empty")
        before = (self.d / "props_combined.csv").read_text()
        st = slate.generate(self.d, props_dir=self.props, today=self.today)
        self.assertEqual(st["props"], "kept-empty")
        self.assertEqual((self.d / "props_combined.csv").read_text(), before)

    def test_fallback_sheets_not_called_when_datagolf_present(self):
        self._props()
        with mock.patch.object(slate, "_legacy_sheet_salaries") as a, \
             mock.patch.object(slate, "_legacy_sheet_betting") as b, \
             mock.patch.object(slate, "_legacy_sheet_fantasy") as c, \
             mock.patch.object(slate, "_legacy_sheet_props") as d:
            slate.generate(self.d, props_dir=self.props, fallback_sheets=True, today=self.today)
            for m in (a, b, c, d):
                m.assert_not_called()

    def test_fallback_sheets_used_only_when_empty(self):
        (self.d / "dg_dfs_projections.csv").unlink()
        self._props(underdog=False, prizepicks=False)
        with mock.patch.object(slate, "_legacy_sheet_salaries", return_value=True) as a, \
             mock.patch.object(slate, "_legacy_sheet_fantasy", return_value=True) as c, \
             mock.patch.object(slate, "_legacy_sheet_props", return_value=True) as d:
            st = slate.generate(self.d, props_dir=self.props, fallback_sheets=True, today=self.today)
        self.assertEqual(st["dk_salaries"], "sheet-fallback")
        self.assertEqual(st["fantasy_points"], "sheet-fallback")
        self.assertEqual(st["props"], "sheet-fallback")
        self.assertEqual(st["betting_odds"], "datagolf")
        a.assert_called_once(); c.assert_called_once(); d.assert_called_once()

    def test_committed_schemas_unchanged(self):
        for name, fields in (("dk_salaries.csv", slate.DK_SALARIES_FIELDS),
                             ("betting_odds.csv", slate.BETTING_FIELDS),
                             ("props_combined.csv", slate.PROPS_COMBINED_FIELDS),
                             ("fantasy_points.csv", slate.FANTASY_FIELDS)):
            header, _ = read_csv(ROOT / "data" / name)
            self.assertEqual(header, fields, name)

    def test_workflows_no_longer_pull_google_sheet_for_field_or_slate(self):
        for wf in ("update-upcoming-field.yml", "update-all.yml", "update-slate-data.yml"):
            text = (ROOT / ".github" / "workflows" / wf).read_text()
            self.assertNotIn("docs.google.com", text, wf)
        self.assertIn("generate_upcoming_field.py", (ROOT / ".github" / "workflows" / "update-all.yml").read_text())


if __name__ == "__main__":
    unittest.main()
