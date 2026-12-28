#!/usr/bin/env python3
"""Tests for the likely-field projection used by Upcoming Event Preview and Majors."""
from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import generate_event_previews as gep  # noqa: E402

PROVIDER_RE = re.compile(r"data\s*golf|datagolf|dg[\s_-]*rank|open-meteo|espn|wikipedia", re.I)

MAJORS = ["Masters Tournament", "PGA Championship", "U.S. Open", "The Open Championship"]


def _players():
    """(dg_id, name, rank, primary_tour)"""
    out = []
    did = 1
    # 120 active PGA Tour players
    for i in range(120):
        out.append((did, f"Pga{i:03d}, Player", i + 1 if i < 10 else i + 20, "PGA"))
        did += 1
    # LIV stars (strong ranking, majors only)
    for i, nm in enumerate(["Rahm, Jon", "DeChambeau, Bryson", "Niemann, Joaquin", "Smith, Cameron"]):
        out.append((did, nm, 11 + i, "LIV"))
        did += 1
    # LIV-style European players who only play majors
    for i, nm in enumerate(["Hatton, Tyrrell", "Reed, Patrick"]):
        out.append((did, nm, 30 + i, "EURO"))
        did += 1
    # DP World regulars
    for i in range(10):
        out.append((did, f"Euro{i:02d}, Player", 150 + i, "EURO"))
        did += 1
    # past Masters champions, older / lower ranked but active in majors
    out.append((did, "Watson, Bubba", 260, "LIV"))
    did += 1
    return out


def _log_rows(rows, tour, season, event, dt, players, fin_start=1):
    for idx, (did, nm) in enumerate(players):
        for rnd in (1, 2, 3, 4):
            rows.append({"tour": tour, "season": season, "event_completed": dt, "event_name": event,
                         "event_id": 1, "player_name": nm, "dg_id": did,
                         "fin_text": str(fin_start + idx), "course_name": event + " Course",
                         "sg_total": 1.0 - idx * 0.01, "driving_dist": 300})


def write_fixture(d: Path, confirmed: bool = False) -> None:
    players = _players()
    pd.DataFrame([
        {"dg_id": i, "player_name": n, "datagolf_rank": r, "country": "USA", "owgr_rank": r, "primary_tour": t}
        for i, n, r, t in players
    ]).to_csv(d / "dg_rankings.csv", index=False)
    pd.DataFrame([
        {"dg_id": i, "player_name": n, "sg_total": 3.0 - r * 0.01, "sg_ott": 0.5, "sg_app": 0.5, "sg_arg": 0.1,
         "sg_putt": 0.2, "driving_dist": 5.0, "driving_acc": 0.01}
        for i, n, r, t in players
    ]).to_csv(d / "dg_skill_ratings.csv", index=False)

    by_name = {n: (i, n) for i, n, r, t in players}
    pga = [(i, n) for i, n, r, t in players if t == "PGA"]
    liv = [by_name[n] for n in ["Rahm, Jon", "DeChambeau, Bryson", "Niemann, Joaquin", "Smith, Cameron",
                                "Hatton, Tyrrell", "Reed, Patrick", "Watson, Bubba"]]
    euro = [(i, n) for i, n, r, t in players if t == "EURO" and n.startswith("Euro")]

    rows = []
    for season, yr in ((2024, 2024), (2025, 2025), (2026, 2026)):
        # Regular full-field events: Sony regulars = pga[20:80]; AmEx regulars = pga[40:110]
        _log_rows(rows, "pga", season, "Sony Open in Hawaii", f"1/14/{yr}", pga[0:10] + pga[20:80])
        _log_rows(rows, "pga", season, "The American Express", f"1/21/{yr}", pga[5:15] + pga[40:110])
        # Signature event ~ small field of top players
        _log_rows(rows, "pga", season, "The Genesis Invitational", f"2/18/{yr}", pga[0:60])
        _log_rows(rows, "pga", season, "Genesis Scottish Open", f"7/12/{yr}", pga[0:70] + liv[:4])
        # Opposite-field events: mostly lower-ranked players
        _log_rows(rows, "pga", season, "Puerto Rico Open", f"3/8/{yr}", pga[70:120])
        _log_rows(rows, "pga", season, "Arnold Palmer Invitational presented by Mastercard", f"3/8/{yr}", pga[0:60])
        # filler regular starts so every PGA player is "active"
        for k, evn in enumerate(["Farmers Insurance Open", "WM Phoenix Open", "Valspar Championship",
                                 "Wyndham Championship", "3M Open"]):
            _log_rows(rows, "pga", season, evn, f"{2 + k}/2/{yr}", pga)
        # Majors: top PGA + LIV stars
        masters_field = pga[0:70] + liv
        if season == 2024:
            # Bubba wins the Masters in 2024 -> past champion
            masters_field = [by_name["Watson, Bubba"]] + [p for p in masters_field if p[1] != "Watson, Bubba"]
        _log_rows(rows, "pga", season, "Masters Tournament", f"4/12/{yr}", masters_field)
        _log_rows(rows, "pga", season, "PGA Championship", f"5/17/{yr}", pga[0:110] + liv)
        _log_rows(rows, "pga", season, "U.S. Open", f"6/15/{yr}", pga[0:110] + liv)
        _log_rows(rows, "pga", season, "The Open Championship", f"7/19/{yr}", pga[0:100] + liv + euro)

    pd.DataFrame(rows).to_csv(d / "pga_tour_player_logs_2026_PGA.csv", index=False)

    pd.DataFrame([
        {"tour": "pga", "event_id": 6, "event_name": "Sony Open in Hawaii", "course": "Waialae Country Club",
         "location": "Honolulu, HI", "start_date": "2027-01-14", "status": "upcoming", "season": 2027},
        {"tour": "pga", "event_id": 2, "event_name": "The American Express", "course": "Pete Dye Stadium Course",
         "location": "La Quinta, CA", "start_date": "2027-01-21", "status": "upcoming", "season": 2027},
        {"tour": "pga", "event_id": 7, "event_name": "The Genesis Invitational", "course": "Riviera Country Club",
         "location": "Pacific Palisades, CA", "start_date": "2027-02-18", "status": "upcoming", "season": 2027},
        {"tour": "pga", "event_id": 9, "event_name": "Arnold Palmer Invitational", "course": "Bay Hill",
         "location": "Orlando, FL", "start_date": "2027-03-04", "status": "upcoming", "season": 2027},
        {"tour": "pga", "event_id": 483, "event_name": "Puerto Rico Open", "course": "Grand Reserve Golf Club",
         "location": "Rio Grande, PR", "start_date": "2027-03-04", "status": "upcoming", "season": 2027},
    ]).to_csv(d / "dg_schedule.csv", index=False)

    if confirmed:
        # confirmed Sony field includes a LIV player -> confirmed overrides projection
        field = pga[0:30] + [by_name["Rahm, Jon"]]
        pd.DataFrame([
            {"tour": "pga", "event_name": "Sony Open in Hawaii", "event_id": 6, "date_start": "2027-01-14",
             "dg_id": i, "player_name": n}
            for i, n in field
        ]).to_csv(d / "upcoming_field.csv", index=False)


def build(d: Path):
    assert gep.main(["--data-dir", str(d), "--today", "2026-12-27"]) == 0
    up = json.loads((d / gep.UPCOMING_OUT).read_text())
    mj = json.loads((d / gep.MAJORS_OUT).read_text())
    return up, mj


def names(ev):
    return {g["name"] for g in ev["golfers"]}


LIV_STARS = {"Rahm, Jon", "DeChambeau, Bryson", "Niemann, Joaquin", "Smith, Cameron",
             "Hatton, Tyrrell", "Reed, Patrick"}


class TestLikelyFields(unittest.TestCase):
    def test_likely_field_projection_and_liv_exclusion(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            write_fixture(d)
            up, mj = build(d)
            evs = {e["event_name"]: e for e in up["events"]}
            for e in up["events"]:
                self.assertEqual(e["field_status"], "projected")
                self.assertEqual(e["field_status_label"], "Likely Field")
                self.assertTrue(e["field_note"])
                for g in e["golfers"]:
                    self.assertIn("field_reason", g)
                    self.assertIn("field_likelihood", g)
                # LIV / majors-only players are not projected into regular PGA Tour events
                self.assertFalse(names(e) & LIV_STARS, e["event_name"])

            sony = evs["Sony Open in Hawaii"]
            amex = evs["The American Express"]
            self.assertEqual(sony["field_type"], "standard")
            # event-specific attendance: Sony regulars (Pga020-079) dominate Sony but not AmEx
            sony_regs = {f"Pga{i:03d}, Player" for i in range(20, 40)}
            amex_regs = {f"Pga{i:03d}, Player" for i in range(90, 110)}
            self.assertGreaterEqual(len(names(sony) & sony_regs), 18)
            self.assertGreater(len(names(sony) & sony_regs), len(names(amex) & sony_regs))
            self.assertGreater(len(names(amex) & amex_regs), len(names(sony) & amex_regs))
            self.assertGreaterEqual(sony["projected_field_size"], 60)

    def test_signature_vs_opposite_field(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            write_fixture(d)
            up, _ = build(d)
            evs = {e["event_name"]: e for e in up["events"]}
            gen = evs["The Genesis Invitational"]
            pr = evs["Puerto Rico Open"]
            self.assertEqual(gen["field_type"], "signature")
            self.assertEqual(pr["field_type"], "opposite")  # same week as Arnold Palmer / by name
            self.assertLessEqual(gen["projected_field_size"], 80)
            top20 = {f"Pga{i:03d}, Player" for i in range(20)}
            self.assertGreater(len(names(gen) & top20), len(names(pr) & top20))
            lower = {f"Pga{i:03d}, Player" for i in range(70, 120)}
            self.assertGreater(len(names(pr) & lower), len(names(gen) & lower))

    def test_confirmed_field_overrides_projection(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            write_fixture(d, confirmed=True)
            up, _ = build(d)
            sony = [e for e in up["events"] if e["event_name"] == "Sony Open in Hawaii"][0]
            self.assertEqual(sony["field_status"], "official")
            self.assertEqual(sony["field_status_label"], "Confirmed Field")
            self.assertEqual(len(sony["golfers"]), 31)
            self.assertIn("Rahm, Jon", names(sony))  # confirmed field keeps listed players
            self.assertTrue(all(g["field_reason"] == "Confirmed" for g in sony["golfers"]))
            amex = [e for e in up["events"] if e["event_name"] == "The American Express"][0]
            self.assertEqual(amex["field_status_label"], "Likely Field")

    def test_small_field_file_is_not_confirmed(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            write_fixture(d)
            pd.DataFrame([
                {"tour": "pga", "event_name": "Sony Open in Hawaii", "date_start": "2027-01-14",
                 "dg_id": i, "player_name": f"Pga{i:03d}, Player"}
                for i in range(1, 10)
            ]).to_csv(d / "upcoming_field.csv", index=False)
            up, _ = build(d)
            sony = [e for e in up["events"] if e["event_name"] == "Sony Open in Hawaii"][0]
            self.assertEqual(sony["field_status_label"], "Likely Field")

    def test_majors_include_liv_stars_and_masters_is_tight(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            write_fixture(d)
            _, mj = build(d)
            ms = {m["key"]: m for m in mj["majors"]}
            for m in mj["majors"]:
                self.assertEqual(m["field_status_label"], "Likely Field")
                self.assertTrue(names(m) & LIV_STARS, m["name"])
                for g in m["golfers"]:
                    self.assertIn("field_reason", g)
            masters = ms["masters"]
            self.assertLessEqual(masters["projected_field_size"], 96)
            self.assertGreaterEqual(masters["projected_field_size"], 60)
            self.assertIn("Watson, Bubba", names(masters))  # past Masters champion
            bubba = [g for g in masters["golfers"] if g["name"] == "Watson, Bubba"][0]
            self.assertEqual(bubba["field_reason"], "Past Champ")
            for key in ("pga", "us_open", "open"):
                self.assertGreater(ms[key]["projected_field_size"], masters["projected_field_size"])
            self.assertTrue(any(n.startswith("Euro") for n in names(ms["open"])))

    def test_event_family_matching(self):
        self.assertTrue(gep.same_event_family("WM Phoenix Open", "Waste Management Phoenix Open"))
        self.assertTrue(gep.same_event_family("The Sentry", "Sentry Tournament of Champions"))
        self.assertTrue(gep.same_event_family("Masters Tournament", "The Masters"))
        self.assertFalse(gep.same_event_family("Genesis Scottish Open", "The Genesis Invitational"))
        self.assertFalse(gep.same_event_family("Genesis Scottish Open", "Genesis Open"))
        self.assertFalse(gep.same_event_family("Qatar Masters", "Masters Tournament"))
        self.assertEqual(gep.classify_event("Puerto Rico Open"), "opposite")
        self.assertEqual(gep.classify_event("AT&T Pebble Beach Pro-Am"), "signature")
        self.assertEqual(gep.classify_event("TOUR Championship"), "limited")
        self.assertEqual(gep.classify_event("Sony Open in Hawaii"), "standard")
        self.assertEqual(gep.classify_event("Masters Tournament"), "major")

    def test_white_label_generated_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            write_fixture(d)
            build(d)
            for fn in (gep.UPCOMING_OUT, gep.MAJORS_OUT):
                self._assert_clean(json.loads((d / fn).read_text()), fn)

    def test_white_label_repo_json_and_preview_ui(self):
        for fn in (gep.UPCOMING_OUT, gep.MAJORS_OUT):
            p = ROOT / "data" / fn
            if p.exists():
                self._assert_clean(json.loads(p.read_text()), fn)
        html = (ROOT / "index.html").read_text(encoding="utf-8")
        m = re.search(r'<script id="pga-preview-script">(.*?)</script>', html, re.S)
        self.assertIsNotNone(m)
        # dg_rank is an internal JSON key used by the script, never a displayed label.
        script = m.group(1).replace("dg_rank", "model_rank")
        hit = PROVIDER_RE.search(script)
        self.assertIsNone(hit, script[max(0, hit.start() - 80):hit.end() + 80] if hit else "")

    def _assert_clean(self, obj, where, path=""):
        """No provider names in any string value (keys like dg_rank are internal ids)."""
        if isinstance(obj, dict):
            for k, v in obj.items():
                self._assert_clean(v, where, f"{path}.{k}")
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                self._assert_clean(v, where, f"{path}[{i}]")
        elif isinstance(obj, str):
            self.assertIsNone(PROVIDER_RE.search(obj), f"{where}{path}: {obj}")


if __name__ == "__main__":
    unittest.main()
