"""Tests for prediction markets / exchanges (Kalshi, Polymarket, Novig),
fee-adjusted EV, 3-way scope toggle, and line-movement / steam / CLV tracking.
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import betting_best_bets as bb  # noqa: E402
import fetch_exchanges as fe  # noqa: E402
import snapshot_odds_history as soh  # noqa: E402


# ---------------------------------------------------------------- fee-adjusted EV & 3-way scope

def test_exchange_fee_and_effective_decimal():
    # At +400 (raw dec 5.0, p = 0.20): Kalshi fee = 0.07 * 0.2 * 0.8 = 0.0112
    fee = bb.exchange_fee_per_contract("kalshi", 0.20)
    assert fee == pytest.approx(0.0112, rel=1e-6)
    eff_kalshi = bb.effective_decimal("+400", "kalshi")
    assert eff_kalshi == pytest.approx(1.0 / 0.2112, rel=1e-5)
    assert eff_kalshi < 5.0
    # Polymarket & Novig are 0% taker fee
    assert bb.effective_decimal("+400", "polymarket") == pytest.approx(5.0)
    assert bb.effective_decimal("+400", "novig") == pytest.approx(5.0)
    assert bb.effective_decimal("+400", "draftkings") == pytest.approx(5.0)
    # EV on Kalshi is strictly lower than raw EV at the same nominal price
    raw_ev = bb.ev_percent(0.25, "+400", "draftkings")
    kalshi_ev = bb.ev_percent(0.25, "+400", "kalshi")
    assert kalshi_ev < raw_ev
    assert kalshi_ev == pytest.approx((0.25 * (1.0 / 0.2112) - 1.0) * 100.0, rel=1e-4)


def test_three_way_scope_line_shopping_and_fee_ranking():
    outrights = [{
        "market": "win", "player_name": "Scheffler, Scottie", "tour": "pga",
        "draftkings": "+400", "fanduel": "+420", "bovada": "+430",
        "dg_baseline": "+380",
    }]
    # Kalshi +425 has raw dec 5.25 (p=0.1905), fee=0.0108, eff_dec ~ 4.968 < FanDuel +420 (5.20)
    # Polymarket +450 has 0% fee (eff_dec 5.50) -> wins in "all" and "exchanges"
    ex_rows = [
        {"exchange": "kalshi", "tour": "PGA", "market": "win", "player_name": "Scheffler, Scottie", "american_odds": "425"},
        {"exchange": "polymarket", "tour": "PGA", "market": "win", "player_name": "Scheffler, Scottie", "american_odds": "450"},
    ]
    us_b = bb.build_outright_board([], outrights, exchange_rows=ex_rows, scope="us")[0]
    ex_b = bb.build_outright_board([], outrights, exchange_rows=ex_rows, scope="exchanges")[0]
    all_b = bb.build_outright_board([], outrights, exchange_rows=ex_rows, scope="all")[0]

    assert us_b["best_book"] == "FanDuel" and us_b["best_price"] == 420
    assert us_b["best_is_exchange"] is False
    assert ex_b["best_book"] == "Polymarket" and ex_b["best_price"] == 450
    assert ex_b["best_is_exchange"] is True
    assert {b["book"] for b in ex_b["books"]} == {"kalshi", "polymarket"}
    assert all_b["best_book"] == "Polymarket" and all_b["best_price"] == 450

    # If only Kalshi +425 vs FanDuel +420, FanDuel wins on fee-adjusted payout!
    only_kalshi = [ex_rows[0]]
    all_k = bb.build_outright_board([], outrights, exchange_rows=only_kalshi, allowed_books=["fanduel", "kalshi"])[0]
    assert all_k["best_book"] == "FanDuel"


def test_accent_insensitive_name_key():
    assert bb.name_key("Ludvig Åberg") == bb.name_key("Aberg, Ludvig")
    assert bb.name_key("Nicolai Højgaard") == bb.name_key("Hojgaard, Nicolai")


# ---------------------------------------------------------------- Kalshi / Polymarket / Novig adapters

def test_parse_kalshi_csv_outrights_and_h2h():
    csv_text = "\n".join([
        "source,series,ticker,event_ticker,title,yes_bid,yes_ask,last_price,volume,open_interest,close_time,status,scraped_at",
        "Kalshi,KXPGATOUR,KXPGATOUR-MAST27-SSCH,KXPGATOUR-MAST27,Masters Tournament: Scottie Scheffler wins,0.17,0.18,0.18,1000,500,2027-04-25T23:00:00Z,active,2026-12-28T21:00:00Z",
        "Kalshi,KXPGATOP10,KXPGATOP10-SONY27-RMCI,KXPGATOP10-SONY27,Sony Open: Rory McIlroy finishes in the top 10,0.35,0.40,0.39,200,100,2027-01-10T23:00:00Z,active,2026-12-28T21:00:00Z",
        "Kalshi,KXPGAH2H,KXPGAH2H-SONY27-R1,KXPGAH2H-SONY27,Sony Open: Scottie Scheffler vs Rory McIlroy,0.55,0.58,0.57,150,80,2027-01-08T23:00:00Z,active,2026-12-28T21:00:00Z",
        "Kalshi,KXPGATOUR,CLOSED-1,E1,Closed: Tiger Woods wins,0.02,0.03,0.03,10,10,2025-01-01T00:00:00Z,closed,2026-12-28T21:00:00Z",
    ])
    name_idx = {bb.name_key("Scottie Scheffler"): "Scheffler, Scottie", bb.name_key("Rory McIlroy"): "McIlroy, Rory"}
    now = datetime(2027, 1, 5, tzinfo=timezone.utc)
    odds, h2h = fe.parse_kalshi_csv(csv_text, name_idx, now_utc=now)
    assert len(odds) == 2
    assert odds[0]["player_name"] == "Scheffler, Scottie"
    assert odds[0]["market"] == "win" and odds[0]["is_future"] == "1"
    assert odds[0]["american_odds"] == 456
    assert odds[0]["fee_adjusted_american"] < odds[0]["american_odds"]
    assert odds[1]["market"] == "top_10" and odds[1]["is_future"] == "0"
    assert len(h2h) == 1
    assert h2h[0]["p1_player_name"] == "Scheffler, Scottie"
    assert h2h[0]["p2_player_name"] == "McIlroy, Rory"
    assert h2h[0]["kalshi_p1"] < 0 and h2h[0]["kalshi_p2"] > 0


def test_parse_polymarket_events_classifies_weekly_vs_futures_and_skips_props():
    events = [
        {
            "id": "e1", "slug": "sony-open-winner", "title": "2027 Sony Open Winner",
            "active": True, "closed": False, "endDate": "2027-01-11T00:00:00Z",
            "markets": [
                {"id": "m1", "groupItemTitle": "Hideki Matsuyama", "active": True, "closed": False,
                 "bestBid": 0.08, "bestAsk": 0.10, "outcomePrices": '["0.09", "0.91"]', "volumeNum": 5000},
                {"id": "m2", "groupItemTitle": "Field", "active": True, "closed": False,
                 "bestBid": 0.50, "bestAsk": 0.55, "outcomePrices": '["0.52", "0.48"]'},
            ],
        },
        {
            "id": "e2", "slug": "will-liv-golf-announce-shutdown", "title": "Will LIV Golf announce shutdown?",
            "active": True, "closed": False,
            "markets": [{"id": "m3", "groupItemTitle": "", "outcomePrices": '["0.9", "0.1"]'}],
        },
        {
            "id": "e3", "slug": "2027-pga-tour-player-of-the-year", "title": "2027 PGA TOUR Player of the Year",
            "active": True, "closed": False, "endDate": "2028-01-01T00:00:00Z",
            "markets": [{"id": "m4", "groupItemTitle": "Scottie Scheffler", "bestBid": None, "bestAsk": 0.95, "outcomePrices": '["0.48", "0.52"]'}],
        },
    ]
    name_idx = {bb.name_key("Hideki Matsuyama"): "Matsuyama, Hideki", bb.name_key("Scottie Scheffler"): "Scheffler, Scottie"}
    now = datetime(2027, 1, 5, tzinfo=timezone.utc)
    rows = fe.parse_polymarket_events(events, name_idx, now_utc=now)
    assert len(rows) == 2
    win_row = next(r for r in rows if r["market"] == "win")
    assert win_row["player_name"] == "Matsuyama, Hideki"
    # Liquid spread (0.10 - 0.08 = 0.02 <= 0.25) -> uses bestAsk 0.10 (+900)
    assert win_row["implied_prob"] == pytest.approx(0.10)
    assert win_row["american_odds"] == 900
    assert win_row["fee_pct"] == 0.0
    fut_row = next(r for r in rows if r["market"] == "futures")
    # Wide/degenerate ask 0.95 vs mid 0.48 -> falls back to mid 0.48
    assert fut_row["implied_prob"] == pytest.approx(0.48)


def test_novig_canonical_and_graceful_no_credentials(monkeypatch):
    monkeypatch.delenv("NOVIG_KEY_ID", raising=False)
    monkeypatch.delenv("NOVIG_PRIVATE_KEY", raising=False)
    odds, h2h, status = fe.fetch_novig({})
    assert odds == [] and h2h == []
    assert status["status"] == "credentials_required"
    canon = fe.build_novig_v3_canonical("1758400800000", "GET", "/v3/markets", "limit=500", b"")
    lines = canon.split("\n")
    assert len(lines) == 6
    assert lines[0] == "NOVIG-V3" and lines[2] == "GET" and lines[3] == "/v3/markets"


# ---------------------------------------------------------------- line movement, steam & CLV

def test_odds_history_steam_drift_clv_and_pruning(tmp_path):
    ctx_pre = {"event_name": "Sony Open in Hawaii", "event_slug": "sony-open-in-hawaii", "tour": "PGA", "event_started": False}
    board_t1 = [
        {"market": "win", "player_name": "Matsuyama, Hideki", "tour": "PGA", "best_price": 1200, "best_book": "DraftKings", "best_book_key": "draftkings", "fair_odds": 1000, "ev_pct": 18.2, "tier": "best"},
        {"market": "win", "player_name": "Henley, Russell", "tour": "PGA", "best_price": 1000, "best_book": "FanDuel", "best_book_key": "fanduel", "fair_odds": 1100, "ev_pct": -8.3, "tier": ""},
    ]
    st1 = soh.update_history_state(None, board_t1, ctx_pre, timestamp="2027-01-06T12:00:00Z")
    assert st1["snapshot_count"] == 1
    assert st1["movers"] == []

    # Second snapshot: Matsuyama steams +1200 -> +800 (+3.42 pp), Henley drifts +1000 -> +1400 (-2.42 pp)
    board_t2 = [
        {"market": "win", "player_name": "Matsuyama, Hideki", "tour": "PGA", "best_price": 800, "best_book": "DraftKings", "best_book_key": "draftkings", "fair_odds": 850, "ev_pct": -5.0, "tier": ""},
        {"market": "win", "player_name": "Henley, Russell", "tour": "PGA", "best_price": 1400, "best_book": "FanDuel", "best_book_key": "fanduel", "fair_odds": 1300, "ev_pct": 7.1, "tier": "best"},
    ]
    st2 = soh.update_history_state(st1, board_t2, ctx_pre, timestamp="2027-01-07T12:00:00Z")
    assert st2["snapshot_count"] == 2
    assert len(st2["movers"]) == 2
    assert st2["movers"][0]["player_name"] == "Matsuyama, Hideki"
    assert st2["movers"][0]["direction"] == "steam"
    assert st2["movers"][0]["move_implied_pp"] > 3.0
    assert st2["movers"][1]["direction"] == "drift"
    assert st2["movers"][1]["move_implied_pp"] < -2.0

    # Third snapshot: event starts -> closing line locks, CLV computed for flagged Best Bet Matsuyama (+1200 vs +800 close)
    ctx_live = dict(ctx_pre, event_started=True)
    st3 = soh.update_history_state(st2, board_t2, ctx_live, timestamp="2027-01-08T13:00:00Z")
    m_key = soh._entry_key("win", "Matsuyama, Hideki", "PGA")
    rec = st3["entries"][m_key]
    assert rec["close_price"] == 800
    # Flagged at +1200 (dec 13.0), closed at +800 (imp 1/9 = 0.1111) -> CLV = (13/9 - 1)*100 = +44.44%
    assert rec["clv_pct"] == pytest.approx(44.44, abs=0.05)

    # Pruning removes older event files
    (tmp_path / "old-event.json").write_text("{}", encoding="utf-8")
    (tmp_path / "sony-open-in-hawaii.json").write_text("{}", encoding="utf-8")
    (tmp_path / "current.json").write_text("{}", encoding="utf-8")
    removed = soh.prune_old_event_files(tmp_path, "sony-open-in-hawaii")
    assert removed == ["old-event.json"]
    assert not (tmp_path / "old-event.json").exists()
    assert (tmp_path / "current.json").exists()


# ---------------------------------------------------------------- index.html wiring & white-label

def test_index_html_exchanges_toggle_and_steam_strip_wiring():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    assert '>US Books</button>' in html
    assert '>Exchanges</button>' in html
    assert '>All</button>' in html
    assert "exchange_odds.csv" in html
    assert "odds_history/current.json" in html
    assert "bb-steam-strip" in html
    assert "Open / Move" in html
    # Ensure exchange fetch is lazy-loaded inside ensureData, not at top-level boot
    assert "safeLoad(\"exchange_odds\"" not in html


def test_future_exchange_rows_excluded_from_weekly_ev():
    outrights = [{"market": "win", "player_name": "Burns, Sam", "tour": "pga", "fanduel": "+440", "dg_baseline": "+443"}]
    ex_rows = [{"exchange": "kalshi", "tour": "PGA", "market": "win", "player_name": "Burns, Sam", "american_odds": "3233", "is_future": "1"}]
    row = bb.build_outright_board([], outrights, exchange_rows=ex_rows, scope="all")[0]
    assert row["best_book"] == "FanDuel"
    assert row["best_price"] == 440
    ex_only = bb.build_outright_board([], outrights, exchange_rows=ex_rows, scope="exchanges")[0]
    assert ex_only["best_price"] is None
