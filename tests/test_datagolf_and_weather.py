#!/usr/bin/env python3
"""Unit tests for Data Golf API client, sync pipeline, and direct Open-Meteo weather."""
from __future__ import annotations

import csv
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import datagolf_client as dg_client
import generate_weather as gw
import sync_datagolf as sync_dg


class FakeResponse:
    def __init__(self, status_code=200, json_data=None, text="", headers=None):
        self.status_code = status_code
        self._json = json_data
        self.text = text
        self.headers = headers or {}

    def json(self):
        if isinstance(self._json, Exception):
            raise self._json
        return self._json


class TestDataGolfClient(unittest.TestCase):
    def test_missing_key_raises_auth_error(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            client = dg_client.DataGolfClient(api_key="", min_interval=0)
            self.assertFalse(client.is_configured)
            with self.assertRaises(dg_client.DataGolfAuthError):
                client.get_schedule()

    def test_redact_api_key(self):
        secret = "super_secret_dg_token_999"
        msg = f"Failed GET https://feeds.datagolf.com/get-schedule?tour=pga&key={secret}&file_format=json"
        redacted = dg_client.redact_api_key(msg, secret)
        self.assertNotIn(secret, redacted)
        self.assertIn("key=REDACTED", redacted)

    def test_retry_on_429_and_503_then_success(self):
        sess = mock.Mock()
        sess.headers = {}
        sess.get.side_effect = [
            FakeResponse(429, headers={"Retry-After": "0.01"}),
            FakeResponse(503),
            FakeResponse(200, json_data={"schedule": [{"event_name": "The Players"}]}),
        ]
        client = dg_client.DataGolfClient(
            api_key="test-key",
            max_retries=4,
            backoff_base=0.01,
            min_interval=0,
            session=sess,
        )
        with mock.patch("datagolf_client.time.sleep"):
            data = client.get_schedule(tour="pga", season=2026)
        self.assertEqual(data["schedule"][0]["event_name"], "The Players")
        self.assertEqual(sess.get.call_count, 3)

    def test_401_does_not_retry(self):
        sess = mock.Mock()
        sess.headers = {}
        sess.get.return_value = FakeResponse(401, text="Unauthorized")
        client = dg_client.DataGolfClient(api_key="bad-key", max_retries=4, min_interval=0, session=sess)
        with self.assertRaises(dg_client.DataGolfAuthError):
            client.get_dg_rankings()
        self.assertEqual(sess.get.call_count, 1)

    def test_all_endpoint_helpers_paths_and_params(self):
        sess = mock.Mock()
        sess.headers = {}
        sess.get.return_value = FakeResponse(200, json_data={"ok": True})
        client = dg_client.DataGolfClient(api_key="k", min_interval=0, session=sess)

        calls = [
            (lambda: client.get_schedule(tour="pga", season=2027), "/get-schedule", {"tour": "pga", "season": "2027"}),
            (lambda: client.get_field_updates(tour="upcoming_pga"), "/field-updates", {"tour": "upcoming_pga"}),
            (lambda: client.get_dg_rankings(), "/preds/get-dg-rankings", {}),
            (lambda: client.get_skill_ratings(display="value"), "/preds/skill-ratings", {"display": "value"}),
            (lambda: client.get_pre_tournament_preds(tour="pga"), "/preds/pre-tournament", {"tour": "pga"}),
            (lambda: client.get_live_tournament_stats(round_num="event_avg"), "/preds/live-tournament-stats", {"round": "event_avg"}),
            (lambda: client.get_in_play_preds(tour="pga"), "/preds/in-play", {"tour": "pga"}),
            (lambda: client.get_outright_odds(tour="pga", market="win"), "/betting-tools/outrights", {"market": "win"}),
            (lambda: client.get_matchup_odds(tour="pga", market="3_balls"), "/betting-tools/matchups", {"market": "3_balls"}),
            (lambda: client.get_dfs_projections(tour="pga", site="draftkings"), "/preds/fantasy-projection-defaults", {"site": "draftkings"}),
            (lambda: client.get_historical_rounds(tour="pga", event_id="all", year=2026), "/historical-raw-data/rounds", {"event_id": "all", "year": "2026"}),
        ]
        for fn, expected_ep, expected_subset in calls:
            sess.get.reset_mock()
            fn()
            args, kwargs = sess.get.call_args
            self.assertTrue(args[0].endswith(expected_ep), f"Expected {expected_ep}, got {args[0]}")
            for k, v in expected_subset.items():
                self.assertEqual(kwargs["params"].get(k), v)
            self.assertEqual(kwargs["params"].get("key"), "k")


class TestDataGolfHistoricalHelpers(unittest.TestCase):
    def _client(self, sess):
        return dg_client.DataGolfClient(api_key="k", min_interval=0, session=sess)

    def _sess(self):
        sess = mock.Mock()
        sess.headers = {}
        sess.get.return_value = FakeResponse(200, json_data={"ok": True})
        return sess

    def test_historical_helper_paths_and_params(self):
        sess = self._sess()
        client = self._client(sess)
        calls = [
            (lambda: client.get_historical_dfs_event_list(), "/historical-dfs-data/event-list", {}),
            (lambda: client.get_historical_odds_event_list(tour="euro"), "/historical-odds/event-list", {"tour": "euro"}),
            (
                lambda: client.get_historical_dfs_points(tour="pga", event_id=6, year=2026),
                "/historical-dfs-data/points",
                {"tour": "pga", "site": "draftkings", "event_id": "6", "year": "2026"},
            ),
            (
                lambda: client.get_historical_outrights(tour="pga", event_id="all", year=2026, market="win", book="draftkings"),
                "/historical-odds/outrights",
                {"tour": "pga", "event_id": "all", "year": "2026", "market": "win", "book": "draftkings"},
            ),
        ]
        for fn, ep, subset in calls:
            sess.get.reset_mock()
            fn()
            args, kwargs = sess.get.call_args
            self.assertTrue(args[0].endswith(ep), f"Expected {ep}, got {args[0]}")
            for k, v in subset.items():
                self.assertEqual(kwargs["params"].get(k), v)
        # DFS event-list takes no tour parameter
        client.get_historical_dfs_event_list()
        self.assertNotIn("tour", sess.get.call_args[1]["params"])

    def test_dfs_points_rejects_event_id_all(self):
        client = self._client(self._sess())
        with self.assertRaises(ValueError):
            client.get_historical_dfs_points(tour="pga", event_id="all", year=2026)

    def test_400_error_includes_body_and_redacts_key(self):
        secret = "dg_live_secret_abc"
        sess = mock.Mock()
        sess.headers = {}
        sess.get.return_value = FakeResponse(
            400, text="Invalid event_id 'all'. " + f"key={secret} " + "y" * 600
        )
        client = dg_client.DataGolfClient(api_key=secret, min_interval=0, session=sess)
        with self.assertRaises(dg_client.DataGolfRequestError) as ctx:
            client.get_historical_dfs_points(tour="pga", event_id="535", year=2026)
        msg = str(ctx.exception)
        self.assertIn("HTTP 400 on /historical-dfs-data/points", msg)
        self.assertIn("Invalid event_id 'all'", msg)
        self.assertNotIn(secret, msg)
        self.assertIn("key=REDACTED", msg)
        self.assertLess(len(msg), 450)
        self.assertEqual(ctx.exception.status_code, 400)

    def test_auth_and_retry_exhausted_errors_include_body(self):
        sess = mock.Mock()
        sess.headers = {}
        sess.get.return_value = FakeResponse(403, text="API key not authorized for this endpoint")
        client = dg_client.DataGolfClient(api_key="longtestkey", min_interval=0, session=sess)
        with self.assertRaises(dg_client.DataGolfAuthError) as ctx:
            client.get_dg_rankings()
        self.assertIn("API key not authorized", str(ctx.exception))

        sess.get.return_value = FakeResponse(503, text="Service temporarily unavailable")
        client = dg_client.DataGolfClient(api_key="longtestkey", min_interval=2, backoff_base=0.01, session=sess)
        with mock.patch("datagolf_client.time.sleep"):
            with self.assertRaises(dg_client.DataGolfRequestError) as ctx:
                client.get_dg_rankings()
        self.assertIn("Service temporarily unavailable", str(ctx.exception))


class TestSyncDataGolf(unittest.TestCase):
    def test_unset_key_exits_0_by_default_and_1_with_require_key(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(sync_dg.main([]), 0)
            self.assertEqual(sync_dg.main(["--require-key"]), 1)

    def test_full_mocked_sync_with_isolation_and_enrichment(self):
        client = mock.Mock(spec=dg_client.DataGolfClient)
        client.is_configured = True
        client.get_schedule.return_value = {
            "tour": "pga",
            "current_season": 2027,
            "schedule": [
                {
                    "event_id": "11",
                    "event_name": "THE PLAYERS Championship",
                    "course": "TPC Sawgrass",
                    "start_date": "2027-03-11",
                    "latitude": 30.1975,
                    "longitude": -81.3959,
                    "location": "Ponte Vedra Beach, FL",
                }
            ],
        }
        client.get_field_updates.side_effect = [
            {
                "event_name": "THE PLAYERS Championship",
                "course": "TPC Sawgrass",
                "date_start": "2027-03-11",
                "current_round": 1,
                "last_updated": "2027-03-10 12:00:00 UTC",
                "field": [
                    {
                        "player_name": "Scheffler, Scottie",
                        "dg_id": 18417,
                        "pga_number": 46046,
                        "country": "USA",
                        "am": 0,
                        "teetimes": [{"round_num": 1, "teetime": "08:24", "start_hole": 1, "wave": "early", "course_name": "TPC Sawgrass"}],
                    }
                ],
            },
            {
                "event_name": "Valspar Championship",
                "course": "Innisbrook Resort (Copperhead)",
                "date_start": "2027-03-18",
                "current_round": 1,
                "last_updated": "2027-03-10 12:00:00 UTC",
                "field": [
                    {"player_name": "McIlroy, Rory", "dg_id": 10091, "pga_number": 28237, "country": "NIR", "am": 0}
                ],
            },
        ]
        client.get_dg_rankings.return_value = {
            "last_updated": "2027-03-10",
            "rankings": [{"player_name": "Scheffler, Scottie", "dg_id": 18417, "datagolf_rank": 1, "owgr_rank": 1, "dg_skill_estimate": 2.9}],
        }
        client.get_skill_ratings.return_value = {
            "last_updated": "2027-03-10",
            "players": [{"player_name": "Scheffler, Scottie", "dg_id": 18417, "sg_total": 2.8, "sg_app": 1.3}],
        }
        client.get_pre_tournament_preds.return_value = {
            "event_name": "THE PLAYERS Championship",
            "last_updated": "2027-03-10",
            "baseline_history_fit": [{"player_name": "Scheffler, Scottie", "dg_id": 18417, "win": 0.16, "top_10": 0.55}],
            "baseline": [{"player_name": "Scheffler, Scottie", "dg_id": 18417, "win": 0.15, "top_10": 0.53}],
        }
        client.get_dfs_projections.return_value = {
            "event_name": "THE PLAYERS Championship",
            "site": "draftkings",
            "slate": "main",
            "last_updated": "2027-03-10",
            "projections": [{"player_name": "Scheffler, Scottie", "dg_id": 18417, "salary": 12200, "proj_points_total": 98.5}],
        }
        client.get_outright_odds.side_effect = lambda tour, market, odds_format: (
            {
                "event_name": "THE PLAYERS Championship",
                "market": market,
                "last_updated": "2027-03-10",
                "odds": [
                    {
                        "player_name": "Scheffler, Scottie",
                        "dg_id": 18417,
                        "draftkings": "+450",
                        "datagolf": {"baseline": "+480", "baseline_history_fit": "+460"},
                    }
                ],
            }
            if market == "win"
            else {"event_name": "THE PLAYERS Championship", "market": market, "odds": []}
        )
        # Simulate off-week string response for matchups and transient error for live_stats
        client.get_matchup_odds.return_value = {"match_list": "No matchups available."}
        client.get_live_tournament_stats.side_effect = dg_client.DataGolfRequestError("No live event", status_code=404)
        client.get_in_play_preds.return_value = {"data": []}

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            # Pre-seed an existing betting_odds.csv to test enrichment
            odds_csv = data_dir / "betting_odds.csv"
            odds_csv.write_text(
                "tour,market,player_name,player_name_raw,odds_draftkings,odds_datagolf_baseline\n"
                "pga,win,Scottie Scheffler,\"Scheffler, Scottie\",+450,\n",
                encoding="utf-8",
            )
            # Pre-seed dg_live_stats.csv to verify failed/empty response does NOT overwrite it
            live_csv = data_dir / "dg_live_stats.csv"
            live_csv.write_text("player_name,sg_total\nExisting Player,1.5\n", encoding="utf-8")

            summary = sync_dg.run_sync(
                client=client,
                data_dir=data_dir,
                tour="pga",
                season=2027,
                do_sync_upcoming_field=True,
                do_enrich_betting_odds=True,
            )

            self.assertIn("schedule", summary["ok"])
            self.assertIn("field", summary["ok"])
            self.assertIn("outrights", summary["ok"])
            self.assertIn("live_stats", summary["failed"])
            self.assertIn("matchups", summary["skipped"])

            # Verify existing live_stats was preserved
            self.assertIn("Existing Player", live_csv.read_text(encoding="utf-8"))

            # Verify betting_odds.csv was enriched with odds_datagolf_baseline
            with odds_csv.open("r", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(rows[0]["odds_datagolf_baseline"], "+460")

            # Verify upcoming_field.csv matches field_utils exact schema
            uf_path = data_dir / "upcoming_field.csv"
            self.assertTrue(uf_path.exists())
            with uf_path.open("r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                self.assertEqual(reader.fieldnames, sync_dg.UPCOMING_FIELD_COLUMNS)
                uf_rows = list(reader)
            self.assertEqual(len(uf_rows), 2)
            self.assertEqual(uf_rows[0]["r1_teetime"], "08:24")
            self.assertEqual(uf_rows[0]["dg_rank"], "1")


class TestGenerateWeather(unittest.TestCase):
    def test_parse_coord(self):
        self.assertAlmostEqual(gw.parse_coord("42.4263°N"), 42.4263)
        self.assertAlmostEqual(gw.parse_coord("83.1262°W"), -83.1262)
        self.assertAlmostEqual(gw.parse_coord("36.014° N"), 36.014)
        self.assertAlmostEqual(gw.parse_coord("-81.3959"), -81.3959)

    def test_deg_to_compass_and_wmo(self):
        self.assertEqual(gw.deg_to_compass(0), "N")
        self.assertEqual(gw.deg_to_compass(135), "SE")
        self.assertEqual(gw.deg_to_compass(270), "W")
        self.assertEqual(gw.wmo_to_conditions(0), "Clear Sky")
        self.assertEqual(gw.wmo_to_conditions(61), "Light Rain")

    def test_format_open_meteo_csv_passes_validation(self):
        sample = {
            "hourly": {
                "time": ["2026-12-24T00:00", "2026-12-24T13:00"],
                "temperature_2m": [65.0, 74.3],
                "apparent_temperature": [64.1, 75.0],
                "precipitation_probability": [10, 25],
                "precipitation": [0.0, 0.05],
                "weather_code": [3, 1],
                "wind_speed_10m": [12.4, 9.0],
                "wind_gusts_10m": [22.5, 16.2],
                "wind_direction_10m": [135, 180],
                "cloud_cover": [99, 25],
                "relative_humidity_2m": [91, 68],
            }
        }
        csv_text = gw.format_open_meteo_csv(
            sample,
            course_name="TPC Sawgrass",
            event_name="THE PLAYERS Championship",
            updated_dt=datetime(2026, 12, 24, 15, 30, 0, tzinfo=timezone.utc),
        )
        ok, reason = gw.validate_weather_csv(csv_text)
        self.assertTrue(ok, f"Expected valid CSV, got: {reason}")
        self.assertIn("Location: TPC Sawgrass | Updated:", csv_text)
        self.assertIn("Thu Dec 24,12:00 AM,65,64.1,10,0,Overcast,12.4,22.5,SE,99,91", csv_text)
        self.assertIn("Thu Dec 24,1:00 PM,74.3,75,25,0.05,Mainly Clear,9,16.2,S,25,68", csv_text)

    def test_validate_rejects_429_payload(self):
        bad = "Error fetching weather: Open-Meteo HTTP 429\nLocation: TPC Sawgrass\n\nDate,Time,Temp (°F)\n"
        ok, reason = gw.validate_weather_csv(bad)
        self.assertFalse(ok)
        self.assertIn("error marker", reason)

    def test_resolve_from_dg_schedule(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            (data_dir / "dg_schedule.csv").write_text(
                "event_name,course,start_date,latitude,longitude,location\n"
                "THE PLAYERS Championship,TPC Sawgrass,2099-03-11,30.1975,-81.3959,Ponte Vedra Beach\n",
                encoding="utf-8",
            )
            target = gw.resolve_course_target(data_dir)
            self.assertIsNotNone(target)
            self.assertEqual(target["source"], "dg_schedule")
            self.assertEqual(target["course_name"], "TPC Sawgrass")
            self.assertAlmostEqual(target["lat"], 30.1975)


if __name__ == "__main__":
    unittest.main()
