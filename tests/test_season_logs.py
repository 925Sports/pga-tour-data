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


class TestPreviewOffseasonWeather(unittest.TestCase):
    def _event(self, start):
        return {
            "event_name": "Korn Ferry Tour Championship",
            "course": "The Federal Club",
            "start_date": start,
            "season": 2026,
            "latitude": "38.0",
            "longitude": "-78.0",
        }

    def test_window_helper(self):
        today = date(2026, 12, 24)
        self.assertFalse(gptp.forecast_window_applies(date(2026, 10, 11), today))
        self.assertTrue(gptp.forecast_window_applies(date(2026, 12, 21), today))
        self.assertTrue(gptp.forecast_window_applies(date(2027, 1, 7), today))
        self.assertFalse(gptp.forecast_window_applies(date(2026, 12, 20), today))
        self.assertFalse(gptp.forecast_window_applies(date(2027, 1, 8), today))
        self.assertFalse(gptp.forecast_window_applies(None, today))
        self.assertEqual(gptp.parse_finish_date("10/11/2026"), date(2026, 10, 11))

    def test_finished_offseason_event_skips_open_meteo(self):
        calls = []
        orig = gptp.fetch_weather_summary
        gptp.fetch_weather_summary = lambda lat, lon: calls.append((lat, lon)) or ("POOR", "7-day forecast: x", "YES")
        try:
            meta = gptp.load_course_metadata()
            row = gptp.build_preview_row("kft", self._event("2026-10-08"), meta, today=date(2026, 12, 24))
            self.assertEqual(calls, [])
            self.assertEqual(row[0], "10/11/2026")
            self.assertEqual(row[24], "")
            self.assertEqual(row[25], "")

            # Existing weather is preserved by the upsert when the new row leaves it blank.
            prior = list(row)
            prior[24], prior[25], prior[36] = "GOOD", "recorded during event week", "NO"
            merged = gptp.upsert_preview_row([prior], row)
            self.assertEqual(merged[0][24], "GOOD")
            self.assertEqual(merged[0][25], "recorded during event week")

            # Current/upcoming event inside the window still gets the live forecast.
            row2 = gptp.build_preview_row("kft", self._event("2026-12-24"), meta, today=date(2026, 12, 24))
            self.assertEqual(len(calls), 1)
            self.assertEqual(row2[24], "POOR")
        finally:
            gptp.fetch_weather_summary = orig


    def test_stale_offseason_forecast_is_cleared_but_notes_kept(self):
        today = date(2026, 12, 26)
        stale = "7-day forecast: highs 43-69F, lows 29-52F, max wind 15 mph, total rain 0.94 in."

        def mk(finish, weather, details):
            r = [""] * len(gptp.PREVIEW_HEADERS)
            r[0], r[24], r[25] = finish, weather, details
            return r

        finished = mk("10/11/2026", "FAIR", stale)
        far_out = mk("1/24/2027", "GOOD", stale)
        noted = mk("10/11/2026", "GOOD", "FALL CONDITIONS IN VIRGINIA - MILD TEMPS.")
        in_window = mk("12/27/2026", "POOR", stale)
        rows = [finished, far_out, noted, in_window]
        cleared = gptp.clear_stale_forecast_weather(rows, today)
        self.assertEqual(cleared, 2)
        self.assertEqual((finished[24], finished[25]), ("", ""))
        self.assertEqual((far_out[24], far_out[25]), ("", ""))
        self.assertEqual((noted[24], noted[25]), ("GOOD", "FALL CONDITIONS IN VIRGINIA - MILD TEMPS."))
        self.assertEqual((in_window[24], in_window[25]), ("POOR", stale))

        # Upsert of a finished off-season event no longer preserves the stale forecast.
        meta = gptp.load_course_metadata()
        orig = gptp.fetch_weather_summary
        gptp.fetch_weather_summary = lambda lat, lon: (_ for _ in ()).throw(AssertionError("Open-Meteo should be skipped"))
        try:
            row = gptp.build_preview_row("kft", self._event("2026-10-08"), meta, today=today)
        finally:
            gptp.fetch_weather_summary = orig
        prior = list(row)
        prior[24], prior[25] = "FAIR", stale
        merged = gptp.upsert_preview_row([prior], row)
        gptp.clear_stale_forecast_weather(merged, today)
        self.assertEqual((merged[0][24], merged[0][25]), ("", ""))


if __name__ == "__main__":
    unittest.main()

class FakeDGClient:
    """Records calls and serves canned CSV rows keyed by (path, event_id)."""

    def __init__(self, event_list=None, points=None, outrights=None, errors=None, event_list_error=None):
        self.event_list = event_list or []
        self.points = points or {}
        self.outrights = outrights or []
        self.errors = errors or {}
        self.event_list_error = event_list_error
        self.calls = []

    def fetch_csv_dicts(self, path, params):
        self.calls.append((path, dict(params)))
        if path == "/historical-dfs-data/event-list":
            if self.event_list_error:
                raise RuntimeError(self.event_list_error)
            return [dict(r) for r in self.event_list]
        if path == "/historical-dfs-data/points":
            eid = str(params.get("event_id"))
            if str(params.get("event_id")).lower() == "all":
                raise RuntimeError("HTTP 400 on /historical-dfs-data/points: Bad Request")
            if eid in self.errors:
                raise RuntimeError(self.errors[eid])
            return [dict(r) for r in self.points.get(eid, [])]
        if path == "/historical-odds/outrights":
            return [dict(r) for r in self.outrights]
        raise AssertionError(f"unexpected path {path}")

    def calls_to(self, path):
        return [p for (pp, p) in self.calls if pp == path]


DFS_EVENT_LIST = [
    {"event_id": "6", "calendar_year": "2026", "tour": "pga", "event_name": "Sony Open in Hawaii"},
    {"event_id": "2", "calendar_year": "2026", "tour": "pga", "event_name": "The American Express"},
    {"event_id": "4", "calendar_year": "2026", "tour": "pga", "event_name": "Farmers Insurance Open"},
    {"event_id": "2026105", "calendar_year": "2026", "tour": "euro", "event_name": "Dubai Invitational"},
    {"event_id": "6", "calendar_year": "2025", "tour": "pga", "event_name": "Sony Open in Hawaii"},
]


def _rounds_for(event_ids, n=2):
    return [{"event_id": e, "dg_id": str(i)} for e in event_ids for i in range(n)]


def _existing_row(tour, event_id, dg_id, rnd="1", dfs=False, outright=False):
    row = [""] * len(bsl.HEADERS)
    row[0], row[5], row[7], row[9] = tour, event_id, dg_id, rnd
    if dfs:
        row[49] = "8500"
    if outright:
        row[39] = "45/1"
    return row


class TestHistoricalDfsFetch(unittest.TestCase):
    def test_parse_event_list_filters_tour_and_year(self):
        self.assertEqual(bsl.parse_dfs_event_list(DFS_EVENT_LIST, "pga", 2026), ["6", "2", "4"])
        self.assertEqual(bsl.parse_dfs_event_list(DFS_EVENT_LIST, "euro", 2026), ["2026105"])
        self.assertEqual(bsl.parse_dfs_event_list(DFS_EVENT_LIST, "pga", 2024), [])

    def test_per_event_dfs_fetch_uses_event_list_ids(self):
        client = FakeDGClient(
            event_list=DFS_EVENT_LIST,
            points={
                "6": [{"dg_id": "1", "salary": "8500"}],  # no event_id column -> stamped
                "2": [{"dg_id": "2", "event_id": "2", "salary": "9000"}],
                "4": [{"dg_id": "3", "event_id": "4", "salary": "7000"}],
            },
        )
        rows, info = bsl.fetch_dfs_for_tour(
            client, "pga", 2026, _rounds_for(["6", "2", "4"]), existing_rows=[], rebuild=True
        )
        self.assertEqual(len(client.calls_to("/historical-dfs-data/event-list")), 1)
        pts_calls = client.calls_to("/historical-dfs-data/points")
        self.assertEqual([c["event_id"] for c in pts_calls], ["6", "2", "4"])
        for c in pts_calls:
            self.assertNotEqual(c["event_id"], "all")
            self.assertEqual(c["tour"], "pga")
            self.assertEqual(c["site"], "draftkings")
            self.assertEqual(c["year"], 2026)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["event_id"], "6")
        self.assertEqual(info["status"], "ok")

    def test_unsupported_tours_skip_dfs_and_outrights(self):
        for tour in ("kft", "liv"):
            client = FakeDGClient(event_list=DFS_EVENT_LIST)
            rows, info = bsl.fetch_dfs_for_tour(client, tour, 2026, _rounds_for(["125"]), [], rebuild=True)
            self.assertEqual(rows, [])
            self.assertEqual(info["status"], "skipped_unsupported_tour")
            o_rows, o_info = bsl.fetch_outrights_for_tour(client, tour, 2026)
            self.assertEqual(o_rows, [])
            self.assertEqual(o_info["status"], "skipped_unsupported_tour")
            self.assertEqual(client.calls, [])

    def test_outrights_use_event_id_all_for_supported_tours(self):
        for tour in ("pga", "euro"):
            client = FakeDGClient(outrights=[{"dg_id": "1", "event_id": "6", "close_odds": "5.0"}])
            rows, info = bsl.fetch_outrights_for_tour(client, tour, 2026)
            self.assertEqual(len(rows), 1)
            self.assertEqual(info["status"], "ok")
            call = client.calls_to("/historical-odds/outrights")[0]
            self.assertEqual(call["event_id"], "all")
            self.assertEqual(call["tour"], tour)
            self.assertEqual(call["market"], "win")
            self.assertEqual(call["book"], "draftkings")

    def test_outrights_error_is_graceful(self):
        class Boom(FakeDGClient):
            def fetch_csv_dicts(self, path, params):
                raise RuntimeError("HTTP 400 on /historical-odds/outrights: bad year")

        rows, info = bsl.fetch_outrights_for_tour(Boom(), "pga", 2026)
        self.assertEqual(rows, [])
        self.assertEqual(info["status"], "error")

    def test_per_event_400_warns_and_continues(self):
        client = FakeDGClient(
            event_list=DFS_EVENT_LIST,
            points={"6": [{"dg_id": "1"}], "4": [{"dg_id": "3"}]},
            errors={"2": "HTTP 400 on /historical-dfs-data/points: HTTP Error 400: Bad Request: not available"},
        )
        rows, info = bsl.fetch_dfs_for_tour(
            client, "pga", 2026, _rounds_for(["6", "2", "4"]), [], rebuild=True
        )
        self.assertEqual(len(rows), 2)
        self.assertIn("2", info["events_failed"])
        self.assertEqual(info["status"], "partial")
        self.assertEqual([c["event_id"] for c in client.calls_to("/historical-dfs-data/points")], ["6", "2", "4"])

    def test_event_list_error_does_not_abort(self):
        client = FakeDGClient(event_list_error="HTTP 500 on /historical-dfs-data/event-list")
        rows, info = bsl.fetch_dfs_for_tour(client, "pga", 2026, _rounds_for(["6"]), [], rebuild=True)
        self.assertEqual(rows, [])
        self.assertEqual(info["status"], "event_list_error")
        self.assertEqual(client.calls_to("/historical-dfs-data/points"), [])

    def test_incremental_only_fetches_new_updated_or_missing_dfs(self):
        existing = (
            [_existing_row("pga", "6", "1", dfs=True)] * 2  # complete -> skip
            + [_existing_row("pga", "2", "2", dfs=False)] * 2  # missing DFS -> fetch
            + [_existing_row("pga", "4", "3", dfs=True)] * 1  # gained rows (1 -> 2) -> fetch
        )
        client = FakeDGClient(event_list=DFS_EVENT_LIST, points={"2": [{"dg_id": "2"}], "4": [{"dg_id": "3"}]})
        rows, info = bsl.fetch_dfs_for_tour(
            client, "pga", 2026, _rounds_for(["6", "2", "4"], n=2), existing, rebuild=False
        )
        self.assertEqual(info["events_requested"], ["2", "4"])
        self.assertEqual(len(rows), 2)

    def test_prior_enrichment_never_dropped(self):
        prior = _existing_row("pga", "6", "1", dfs=True, outright=True)
        merged = _existing_row("pga", "6", "1")  # fresh recompute without DFS/outrights
        res = bsl.backfill_enrichment_from_existing([merged], [prior])
        self.assertEqual(merged[49], "8500")
        self.assertEqual(merged[39], "45/1")
        self.assertEqual(res, {"outright_rows_restored": 1, "dfs_rows_restored": 1})

        preserved = _existing_row("pga", "2", "2")
        preserved[117] = "SENTINEL"
        fresh = _existing_row("pga", "2", "2", dfs=True)
        res2 = bsl.fill_missing_enrichment_from_fresh([preserved], [fresh])
        self.assertEqual(preserved[49], "8500")
        self.assertEqual(preserved[117], "SENTINEL")
        self.assertEqual(res2["dfs_rows_filled"], 1)


class TestRawClientErrorBody(unittest.TestCase):
    def test_http_400_includes_redacted_body(self):
        import io as _io
        import urllib.error

        secret = "dg_secret_key_123"
        body = ("event_id=all is not valid; key=" + secret + " " + "x" * 500).encode()

        def boom(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, _io.BytesIO(body))

        client = bsl.DataGolfRawClient(api_key=secret, min_interval_sec=0)
        orig = bsl.urllib.request.urlopen
        bsl.urllib.request.urlopen = boom
        try:
            with self.assertRaises(RuntimeError) as ctx:
                client.fetch_csv_dicts("/historical-dfs-data/points", {"tour": "pga", "event_id": "all"})
        finally:
            bsl.urllib.request.urlopen = orig
        msg = str(ctx.exception)
        self.assertIn("HTTP 400 on /historical-dfs-data/points", msg)
        self.assertIn("event_id=all is not valid", msg)
        self.assertNotIn(secret, msg)
        self.assertEqual(ctx.exception.status_code, 400)
