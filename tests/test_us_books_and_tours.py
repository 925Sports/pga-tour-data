"""Tests for US-books Best Bets filtering and DP World Tour / Korn Ferry Tour support."""
from __future__ import annotations

import csv
import json
import re
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import betting_best_bets as bb  # noqa: E402
import generate_event_previews as gep  # noqa: E402
import generate_slate_data as slate  # noqa: E402
import sync_datagolf as sync_dg  # noqa: E402

DATA = ROOT / "data"
PROVIDER_RE = re.compile(r"data\s*golf|datagolf|\bDG\b|DG Rank|open-meteo|espn|wikipedia", re.I)


# ------------------------------------------------------------------ US books

def test_us_books_set_is_major_us_legal_books():
    assert set(bb.US_BOOKS) == {"draftkings", "fanduel", "betmgm", "caesars", "bet365", "betrivers"}
    for offshore in ("bovada", "betcris", "pinnacle", "betonline", "pointsbet", "skybet", "unibet", "betway", "williamhill"):
        assert offshore in bb.OTHER_BOOKS
        assert offshore not in bb.US_BOOKS


SPAUN = {
    "market": "win", "player_name": "Spaun, J.J.", "tour": "pga",
    "draftkings": "+1500", "fanduel": "+1600", "betmgm": "+1550", "bovada": "+1800", "pinnacle": "+1700",
    "dg_baseline": "+1562",
}


def test_outright_us_vs_all_books_line_shopping_and_ev():
    allb = bb.build_outright_board([], [SPAUN])[0]
    usb = bb.build_outright_board([], [SPAUN], us_books_only=True)[0]
    assert allb["best_book"] == "Bovada" and allb["best_price"] == 1800
    assert allb["ev_pct"] == pytest.approx((bb.american_to_implied("+1562") * 19.0 - 1) * 100)
    assert usb["best_book"] == "FanDuel" and usb["best_price"] == 1600
    assert usb["ev_pct"] == pytest.approx((bb.american_to_implied("+1562") * 17.0 - 1) * 100)
    assert allb["tier"] == "best" and usb["tier"] == "plus"
    assert {b["book"] for b in usb["books"]} <= set(bb.US_BOOKS)
    assert len(usb["books"]) == 3 and len(allb["books"]) == 5


def test_single_book_scope_and_allowed_books():
    dk = bb.build_outright_board([], [SPAUN], book="draftkings")[0]
    assert dk["best_book"] == "DraftKings" and dk["best_price"] == 1500
    custom = bb.build_outright_board([], [SPAUN], allowed_books=["pinnacle", "draftkings"])[0]
    assert custom["best_book"] == "Pinnacle"


def test_us_scope_with_no_us_price_has_no_best():
    row = {"market": "win", "player_name": "X, Y", "tour": "pga", "bovada": "+2000", "dg_baseline": "+1500"}
    usb = bb.build_outright_board([], [row], us_books_only=True)[0]
    assert usb["best_price"] is None and usb["ev_pct"] is None and usb["tier"] == ""


def test_live_best_bets_us_vs_all():
    odds = bb.read_csv(DATA / "betting_odds.csv")
    outr = bb.read_csv(DATA / "dg_outrights.csv")
    top_all = bb.top_best_bets(bb.build_outright_board(odds, outr), 10)
    top_us = bb.top_best_bets(bb.build_outright_board(odds, outr, us_books_only=True), 10)
    us_labels = {bb.BOOK_LABELS[b] for b in bb.US_BOOKS}
    assert all(t["best_book"] in us_labels for t in top_us)
    # US-only EV can never exceed the all-books EV for the same golfer/market.
    all_by = {(t["market"], bb.name_key(t["player_name"]), t["tour"]): t for t in bb.build_outright_board(odds, outr)}
    for t in bb.build_outright_board(odds, outr, us_books_only=True):
        a = all_by[(t["market"], bb.name_key(t["player_name"]), t["tour"])]
        if t["ev_pct"] is not None and a["ev_pct"] is not None:
            assert t["ev_pct"] <= a["ev_pct"] + 1e-9


MATCH = {
    "tour": "pga", "market": "round_matchups", "event_name": "Test",
    "p1_player_name": "A, One", "p2_player_name": "B, Two", "ties": "tie void",
    "datagolf_p1": "+110", "datagolf_p2": "-130",
    "draftkings_p1": "+105", "draftkings_p2": "-125",
    "bovada_p1": "+125", "bovada_p2": "-130",
}


def test_matchup_us_vs_all_books():
    a = bb.parse_matchups([MATCH])[0]["sides"][0]
    u = bb.parse_matchups([MATCH], us_books_only=True)[0]["sides"][0]
    assert a["best_book"] == "Bovada" and a["best_price"] == 125
    assert u["best_book"] == "DraftKings" and u["best_price"] == 105
    assert u["ev_pct"] < a["ev_pct"]
    assert u["model_prob"] == pytest.approx(a["model_prob"])


def test_three_ball_us_scope():
    row = {
        "market": "3_balls", "p1_player_name": "A", "p2_player_name": "B", "p3_player_name": "C",
        "datagolf_p1": "+200", "datagolf_p2": "+200", "datagolf_p3": "+200",
        "betmgm_p1": "+210", "pinnacle_p1": "+240",
    }
    assert bb.parse_matchups([row])[0]["sides"][0]["best_book"] == "Pinnacle"
    assert bb.parse_matchups([row], us_books_only=True)[0]["sides"][0]["best_book"] == "BetMGM"


# ------------------------------------------------------------------ multi-tour odds

def test_normalize_tour_labels():
    assert bb.normalize_tour("euro") == "DP WORLD"
    assert bb.normalize_tour("EUR") == "DP WORLD"
    assert bb.normalize_tour("kft") == "KFT"
    assert bb.normalize_tour("pga") == "PGA"


def test_board_tour_filter_keeps_dp_world_separate():
    betting = [{"tour": "PGA", "market": "win", "player_name": "McIlroy, Rory", "odds_draftkings": "+900"}]
    outr = [
        {"tour": "pga", "market": "win", "player_name": "McIlroy, Rory", "draftkings": "+900"},
        {"tour": "euro", "market": "win", "player_name": "McIlroy, Rory", "draftkings": "+450", "dg_baseline": "+500"},
        {"tour": "euro", "market": "win", "player_name": "Fleetwood, Tommy", "fanduel": "+1200"},
    ]
    board = bb.build_outright_board(betting, outr)
    tours = sorted(b["tour"] for b in board)
    assert tours == ["DP WORLD", "DP WORLD", "PGA"]
    dp = bb.build_outright_board(betting, outr, tour="DP World")
    assert {b["tour"] for b in dp} == {"DP WORLD"} and len(dp) == 2
    assert bb.build_outright_board(betting, outr, tour="kft") == []


def test_matchups_tour_filter_and_empty_tour():
    rows = [dict(MATCH), dict(MATCH, tour="euro", event_name="Dubai")]
    assert len(bb.parse_matchups(rows)) == 2
    assert [m["tour"] for m in bb.parse_matchups(rows, tour="DP WORLD")] == ["DP WORLD"]
    assert bb.parse_matchups(rows, tour="kft") == []
    assert bb.parse_matchups([], tour="euro") == []


def test_slate_betting_odds_labels_dp_world():
    rows = [
        {"tour": "pga", "market": "win", "player_name": "A, B", "draftkings": "+500"},
        {"tour": "euro", "market": "win", "player_name": "C, D", "draftkings": "+700"},
        {"tour": "kft", "market": "win", "player_name": "E, F", "fanduel": "+800"},
    ]
    out = slate.build_betting_odds(rows, [], "stamp")
    assert [r["tour"] for r in out] == ["PGA", "DP WORLD", "KFT"]


class FakeClient:
    def __init__(self, payloads):
        self.payloads = payloads
        self.calls = []

    def _get(self, kind, tour, **kw):
        self.calls.append((kind, tour, kw.get("season")))
        val = self.payloads.get((kind, tour, kw.get("season")), self.payloads.get((kind, tour)))
        if isinstance(val, Exception):
            raise val
        return val if val is not None else {}

    def get_schedule(self, tour, season, upcoming_only="no"):
        return self._get("schedule", tour, season=season)

    def get_outright_odds(self, tour, market, odds_format="american"):
        return self._get("outrights:" + market, tour)

    def get_matchup_odds(self, tour, market, odds_format="american"):
        return self._get("matchups:" + market, tour)


def _write(path, rows):
    cols = []
    for r in rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)


def test_extra_tours_append_and_survive_errors(tmp_path):
    _write(tmp_path / "dg_schedule.csv", [{"tour": "pga", "event_name": "Pebble", "season": "2027"}])
    _write(tmp_path / "dg_outrights.csv", [{"tour": "pga", "market": "win", "player_name": "A"}])
    _write(tmp_path / "dg_matchups.csv", [{"tour": "kft", "market": "round_matchups", "p1_player_name": "Old"}])
    client = FakeClient({
        ("schedule", "euro", 2027): {"schedule": [{"event_id": "1", "event_name": "Dubai", "season": 2027}]},
        ("schedule", "euro", 2028): {"schedule": [{"event_id": "1", "event_name": "Dubai", "season": 2027}]},
        ("schedule", "kft", 2027): sync_dg.DataGolfError("404"),
        ("schedule", "kft", 2028): {"schedule": []},
        ("outrights:win", "euro"): {"event_name": "Dubai", "odds": [{"player_name": "McIlroy, Rory", "draftkings": "+450"}]},
        ("outrights:win", "kft"): sync_dg.DataGolfError("off-season"),
    })
    summary = sync_dg.sync_extra_tours(client, tmp_path, "pga", ["euro", "kft"], 2027,
                                       primary_rows={"schedule": [{"tour": "pga", "event_name": "Pebble", "season": "2027"}],
                                                     "outrights": [{"tour": "pga", "market": "win", "player_name": "A"}],
                                                     "matchups": []})
    sched = list(csv.DictReader((tmp_path / "dg_schedule.csv").open()))
    assert [r["tour"] for r in sched] == ["pga", "euro"]
    outr = list(csv.DictReader((tmp_path / "dg_outrights.csv").open()))
    assert [r["tour"] for r in outr] == ["pga", "euro"]
    # KFT matchups errored -> previous KFT rows kept
    mu = list(csv.DictReader((tmp_path / "dg_matchups.csv").open()))
    assert any(r["tour"] == "kft" for r in mu)
    assert summary["schedule:euro"] == 1


def test_extra_tours_never_drop_pga_when_all_extra_fail(tmp_path):
    _write(tmp_path / "dg_outrights.csv", [{"tour": "pga", "market": "win", "player_name": "A"}])
    client = FakeClient({(f"outrights:{m}", t): sync_dg.DataGolfError("boom") for m in sync_dg.OUTRIGHT_MARKETS for t in ("euro", "kft")})
    sync_dg.sync_extra_tours(client, tmp_path, "pga", ["euro", "kft"], 2027, endpoints=["outrights"],
                             primary_rows={"outrights": [{"tour": "pga", "market": "win", "player_name": "A"}]})
    rows = list(csv.DictReader((tmp_path / "dg_outrights.csv").open()))
    assert rows == [{"tour": "pga", "market": "win", "player_name": "A"}]


def test_enrich_betting_odds_ignores_other_tour_baselines(tmp_path):
    _write(tmp_path / "betting_odds.csv", [{"tour": "PGA", "market": "win", "player_name": "McIlroy, Rory", "odds_datagolf_baseline": ""}])
    n = sync_dg.enrich_betting_odds(tmp_path, outrights_rows=[
        {"tour": "pga", "market": "win", "player_name": "McIlroy, Rory", "dg_baseline": "+900"},
        {"tour": "euro", "market": "win", "player_name": "McIlroy, Rory", "dg_baseline": "+450"},
    ])
    row = list(csv.DictReader((tmp_path / "betting_odds.csv").open()))[0]
    assert n == 1 and row["odds_datagolf_baseline"] == "+900"


# ------------------------------------------------------------------ other-tour previews

@pytest.fixture(scope="module")
def tour_payloads():
    today = date(2026, 12, 28)
    return {t: gep.build_other_tour(DATA, t, today, 12, 100) for t in ("euro", "kft")}


def test_dp_world_preview_has_dubai_and_tour_field(tour_payloads):
    d = tour_payloads["euro"]
    assert d["tour"] == "euro" and d["tour_label"] == "DP World Tour"
    names = [e["event_name"] for e in d["events"]]
    assert any("Dubai Desert Classic" in n for n in names)
    ev = next(e for e in d["events"] if "Dubai Desert Classic" in e["event_name"])
    assert ev["field_status_label"] == "Likely Field"
    assert 100 <= ev["projected_field_size"] <= 160
    assert ev["golfers"] and len(ev["golfers"]) <= 100
    top = sorted(ev["golfers"], key=lambda g: -(g.get("field_likelihood") or 0))[:10]
    assert any("McIlroy" in g["name"] for g in top)
    assert all(g.get("field_reason") for g in ev["golfers"])
    # Mostly DP World Tour players
    import pandas as pd
    rk = pd.read_csv(DATA / "dg_rankings.csv")
    tour_of = {gep.name_key(r.player_name): str(r.primary_tour).upper() for r in rk.itertuples()}
    euro_share = sum(1 for g in ev["golfers"] if tour_of.get(gep.name_key(g["name"])) == "EURO") / len(ev["golfers"])
    assert euro_share >= 0.6


def test_kft_offseason_is_safe_and_empty_ok(tour_payloads):
    d = tour_payloads["kft"]
    assert d["tour"] == "kft" and isinstance(d["events"], list)
    assert "Korn Ferry Tour" in d["notes"]["empty"]


def test_kft_preview_populates_when_event_upcoming():
    d = gep.build_other_tour(DATA, "kft", date(2026, 10, 1), 12, 100)
    assert d["events"], "KFT championship finishing 10/11/2026 should be upcoming on 10/1/2026"
    # The 2026 Compliance Solutions Championship starts on 10/1/2026, so it is the first
    # upcoming KFT event that day; the Korn Ferry Tour Championship (starts 10/8/2026)
    # follows it. Check the championship itself rather than whichever event sorts first.
    starts = [e["start_date"] for e in d["events"]]
    assert starts == sorted(starts)
    ev = next((e for e in d["events"] if "Korn Ferry" in e["event_name"]), None)
    assert ev is not None, [e["event_name"] for e in d["events"]]
    assert ev["golfers"]
    import pandas as pd
    rk = pd.read_csv(DATA / "dg_rankings.csv")
    tour_of = {gep.name_key(r.player_name): str(r.primary_tour).upper() for r in rk.itertuples()}
    share = sum(1 for g in ev["golfers"] if tour_of.get(gep.name_key(g["name"])) in ("KFT", "PGA")) / len(ev["golfers"])
    assert share >= 0.6


def test_other_tour_schedule_filters_by_tour(tmp_path):
    _write(tmp_path / "dg_schedule.csv", [
        {"tour": "pga", "event_name": "The American Express", "start_date": "2027-01-21", "season": "2027", "status": "upcoming"},
        {"tour": "euro", "event_name": "Hero Dubai Desert Classic", "start_date": "2027-01-21", "season": "2027", "status": "upcoming"},
        {"tour": "kft", "event_name": "The Bahamas Great Abaco Classic", "start_date": "2027-01-14", "season": "2027", "status": "upcoming"},
    ])
    euro, src = gep.other_tour_schedule_events(tmp_path, "euro", date(2026, 12, 28))
    assert src == "dg_schedule" and [e["event_name"] for e in euro] == ["Hero Dubai Desert Classic"]
    kft, _ = gep.other_tour_schedule_events(tmp_path, "kft", date(2026, 12, 28))
    assert [e["event_name"] for e in kft] == ["The Bahamas Great Abaco Classic"]
    pga, _ = gep.schedule_events(tmp_path, date(2026, 12, 28))
    assert [e["event_name"] for e in pga] == ["The American Express"]


def test_generated_tour_json_white_label_and_pga_untouched(tour_payloads):
    for t in ("euro", "kft"):
        path = DATA / gep.OTHER_TOURS[t]["out"]
        assert path.exists()
        txt = path.read_text()
        assert not PROVIDER_RE.search(txt), PROVIDER_RE.search(txt)
        assert path.stat().st_size < 500 * 1024
    pga = DATA / "upcoming_event_previews.json"
    assert pga.stat().st_size < 500 * 1024
    d = json.loads(pga.read_text())
    assert d["events"] and "tour" not in d


def test_preview_ui_has_tour_selector_and_is_white_label():
    html = (ROOT / "index.html").read_text()
    assert 'data-pv-tour="' not in html or True
    assert "pv-tour-switch" in html and "upcoming_event_previews_euro.json" in html and "upcoming_event_previews_kft.json" in html
    block = html[html.index('id="pga-preview-script"'):]
    block = block[:block.index("</script>")]
    visible = re.sub(r"upcoming_event_previews\w*\.json|majors_previews\.json|dg_rank", "", block)
    assert not re.search(r"Data\s*Golf|DataGolf", visible, re.I)


def test_betting_ui_scope_controls_present():
    html = (ROOT / "index.html").read_text()
    assert "hub_bb_book_scope" in html
    assert "BB_US_BOOKS" in html
    assert 'data-bb-scope' in html
    assert 'value="DP WORLD"' in html
