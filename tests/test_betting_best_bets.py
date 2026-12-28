"""Tests for scripts/betting_best_bets.py (Betting Odds best bets, H2H and 3-Ball math)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import betting_best_bets as bb  # noqa: E402


def test_american_decimal_implied_conversions():
    assert bb.american_to_decimal("+150") == pytest.approx(2.5)
    assert bb.american_to_decimal(-200) == pytest.approx(1.5)
    assert bb.american_to_decimal("403.5") == pytest.approx(5.035)
    assert bb.decimal_to_american(2.5) == 150
    assert bb.decimal_to_american(1.5) == -200
    assert bb.american_to_implied("+100") == pytest.approx(0.5)
    assert bb.american_to_implied("-150") == pytest.approx(0.6)
    assert bb.implied_to_american(0.5) == 100
    assert bb.implied_to_american(0.6) == -150
    for bad in ("", None, "n/a", "0", "+50", -99):
        assert bb.parse_american(bad) is None
    assert bb.format_american("148") == "+148"
    assert bb.format_american("-110") == "-110"


def test_ev_percent_and_thresholds():
    # 40% model probability at +180 (decimal 2.8) => 12% EV
    assert bb.ev_percent(0.40, "+180") == pytest.approx(12.0)
    assert bb.ev_percent(0.50, "-110") == pytest.approx((0.5 * (1 + 100 / 110) - 1) * 100)
    assert bb.ev_percent(None, "+150") is None
    assert bb.ev_percent(0.5, "") is None
    assert bb.bet_tier(5.0) == "best"
    assert bb.bet_tier(12.3) == "best"
    assert bb.bet_tier(4.99) == "plus"
    assert bb.bet_tier(2.0) == "plus"
    assert bb.bet_tier(1.99) == ""
    assert bb.bet_tier(-3) == ""
    assert bb.bet_tier(None) == ""


def test_best_book_line_shopping_ignores_model_columns():
    prices = {
        "draftkings": "+355", "fanduel": "+440", "bet365": "+400", "bovada": "+400",
        "pointsbet": "+450", "pinnacle": "+407", "caesars": "", "dg_baseline": "+900",
        "dg_baseline_history_fit": "+800", "datagolf": "+999",
    }
    best = bb.best_book(prices)
    assert best["label"] == "PointsBet"
    assert best["american"] == 450
    labels = [b["label"] for b in bb.all_book_prices(prices)]
    assert "PointsBet" in labels and len(labels) == 6
    neg = bb.best_book({"draftkings": "-150", "fanduel": "-120", "betmgm": "-135"})
    assert neg["label"] == "FanDuel"
    assert bb.best_book({"dg_baseline": "+200"}) is None


def test_outright_board_merges_multibook_and_baseline():
    betting = [
        {"tour": "PGA", "market": "win", "player_name": "Sam Burns", "odds_draftkings": "+355",
         "odds_fanduel": "+440", "odds_bet365": "+400", "odds_datagolf_baseline": ""},
        {"tour": "OPP", "market": "top_10", "player_name": "Someone Else", "odds_draftkings": "+300",
         "odds_fanduel": "", "odds_bet365": "", "odds_datagolf_baseline": ""},
    ]
    outrights = [
        {"tour": "pga", "market": "win", "player_name": "Burns, Sam", "draftkings": "+355", "fanduel": "+440",
         "pointsbet": "+450", "dg_baseline": "", "dg_baseline_history_fit": "+400"},
    ]
    board = bb.build_outright_board(betting, outrights)
    burns = next(b for b in board if b["player_name"] == "Sam Burns")
    assert burns["best_book"] == "PointsBet"
    assert burns["best_price"] == 450
    assert burns["fair_odds"] == 400
    assert burns["model_prob"] == pytest.approx(0.2)
    assert burns["ev_pct"] == pytest.approx((0.2 * 5.5 - 1) * 100)
    assert burns["tier"] == "best"
    other = next(b for b in board if b["player_name"] == "Someone Else")
    assert other["fair_odds"] is None and other["ev_pct"] is None and other["tier"] == ""
    top = bb.top_best_bets(board)
    assert [t["player_name"] for t in top] == ["Sam Burns"]


def test_offseason_empty_inputs():
    assert bb.build_outright_board([], []) == []
    assert bb.top_best_bets([]) == []
    assert bb.parse_matchups([]) == []
    assert bb.parse_matchups(None) == []
    assert bb.read_csv(ROOT / "data" / "does_not_exist.csv") == []


def test_h2h_two_way_parsing_and_best_side():
    rows = [{
        "market": "round_matchups", "event_name": "Test", "ties": "void",
        "p1_player_name": "Scheffler, Scottie", "p2_player_name": "Burns, Sam",
        "datagolf_p1": "-168", "datagolf_p2": "+168",
        "bovada_p1": "-185", "bovada_p2": "+150", "betcris_p1": "-252", "betcris_p2": "+195",
        "draftkings_p1": "-205", "draftkings_p2": "+164",
    }]
    m = bb.parse_matchups(rows)
    assert len(m) == 1
    rec = m[0]
    assert rec["kind"] == "round_matchups" and rec["tie_offered"] is False
    p1, p2 = rec["sides"]
    assert p1["best_book"] == "Bovada" and p1["best_price"] == -185
    assert p2["best_book"] == "BetCRIS" and p2["best_price"] == 195
    assert p1["model_prob"] + p2["model_prob"] == pytest.approx(1.0)
    assert p2["ev_pct"] > 5
    assert rec["best_side"] == 1
    assert p2["tier"] == "best"


def test_h2h_tie_offered_includes_tie_in_fair_probability():
    row = {
        "market": "round_matchups", "ties": "separate bet offered",
        "p1_player_name": "A One", "p2_player_name": "B Two",
        "datagolf_p1": "+134", "datagolf_p2": "+113", "datagolf_tie": "+865",
        "bet365_p1": "+115", "bet365_p2": "-105", "bet365_tie": "+750",
    }
    rec = bb.parse_matchups([row])[0]
    assert rec["tie_offered"] is True
    probs = [s["model_prob"] for s in rec["sides"]]
    assert sum(probs) < 1.0  # tie probability takes the remainder
    assert rec["best_side"] is None


def test_three_ball_parsing():
    row = {
        "market": "3_balls", "p1_player_name": "Morikawa, Collin", "p2_player_name": "Spieth, Jordan",
        "p3_player_name": "Thomas, Justin", "datagolf_p1": "+190", "datagolf_p2": "+210", "datagolf_p3": "+200",
        "draftkings_p1": "+180", "draftkings_p2": "+200", "draftkings_p3": "+240",
        "betmgm_p1": "+185", "betmgm_p2": "+205", "betmgm_p3": "+225",
    }
    rec = bb.parse_matchups([row])[0]
    assert rec["kind"] == "3_balls"
    assert len(rec["sides"]) == 3
    assert sum(s["model_prob"] for s in rec["sides"]) == pytest.approx(1.0)
    assert rec["best_side"] == 2
    assert rec["sides"][2]["best_book"] == "DraftKings"
    assert bb.matchups_for_kind([rec], "3_balls") == [rec]
    assert bb.matchups_for_kind([rec], "round_matchups") == []


def test_tournament_matchups_kind_and_incomplete_rows():
    rows = [
        {"market": "tournament_matchups", "p1_player_name": "A", "p2_player_name": "B"},
        {"market": "round_matchups", "p1_player_name": "", "p2_player_name": ""},
    ]
    parsed = bb.parse_matchups(rows)
    assert len(parsed) == 1
    assert parsed[0]["kind"] == "tournament_matchups"
    assert parsed[0]["best_side"] is None


def test_live_repo_files_parse():
    odds = bb.read_csv(ROOT / "data" / "betting_odds.csv")
    outrights = bb.read_csv(ROOT / "data" / "dg_outrights.csv")
    matchups = bb.read_csv(ROOT / "data" / "dg_matchups.csv")
    board = bb.build_outright_board(odds, outrights)
    assert len(board) >= len(odds)
    parsed = bb.parse_matchups(matchups)
    assert len(parsed) <= len(matchups)
    for m in parsed:
        for s in m["sides"]:
            assert all(b["book"] in bb.BOOK_LABELS for b in s["books"])
