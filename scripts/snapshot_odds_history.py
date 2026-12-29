#!/usr/bin/env python3
"""Snapshot golf betting odds (sportsbooks + exchanges) for line movement, steam and CLV.

Writes compact JSON files under data/odds_history/:
  - data/odds_history/current.json        (lazy-loaded by the Hub Betting Odds view)
  - data/odds_history/<event_slug>.json   (current event week archive; older weeks pruned)

Tracks:
  - Open vs Current best price (US/All books + exchanges)
  - Implied-probability delta in percentage points (steam >= +0.5 pp, drift <= -0.5 pp)
  - Biggest Movers / Steam strip (top 12 movers)
  - Closing-Line Value (CLV %) for flagged Best Bets (+EV >= 2%) once the event starts
"""
from __future__ import annotations

import csv
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
HISTORY_DIR = DATA_DIR / "odds_history"
sys.path.insert(0, str(ROOT / "scripts"))

import betting_best_bets as bb  # noqa: E402

MAX_POINTS_PER_ENTRY = 48
STEAM_PP_THRESHOLD = 0.5
DRIFT_PP_THRESHOLD = -0.5


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(text or "").strip().lower()).strip("-")
    return s[:64] or "current-event"


def _read_csv(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def detect_event_context(data_dir: Path) -> Dict[str, Any]:
    """Determine current event name, slug, and whether Round 1 has started."""
    event_name = ""
    tour = "PGA"
    event_started = False

    # Prefer the PGA event in dg_outrights.csv so history matches the Betting Odds board
    for fname in ("dg_outrights.csv", "dg_field.csv", "dg_pre_tournament.csv"):
        rows = _read_csv(data_dir / fname)
        for r in rows:
            en = (r.get("event_name") or "").strip()
            rt = bb.normalize_tour(r.get("tour") or "PGA")
            if en and rt == "PGA":
                event_name = en
                break
        if event_name:
            break
        for r in rows:
            en = (r.get("event_name") or "").strip()
            if en:
                event_name = en
                break
        if event_name:
            break

    # Only mark event_started if dg_in_play.csv is for the same event
    in_play = _read_csv(data_dir / "dg_in_play.csv")
    if in_play:
        ip_event = next(((r.get("event_name") or "").strip() for r in in_play if (r.get("event_name") or "").strip()), "")
        if not event_name and ip_event:
            event_name = ip_event
        if ip_event and slugify(ip_event) == slugify(event_name):
            for r in in_play:
                thru = str(r.get("thru") or "").strip()
                rnd = str(r.get("round") or "").strip()
                if (thru and thru not in ("0", "-", "—", "")) or rnd in ("2", "3", "4"):
                    event_started = True
                    break

    if not event_name:
        event_name = "Current PGA Event"

    return {
        "event_name": event_name,
        "event_slug": slugify(event_name),
        "tour": tour,
        "event_started": event_started,
    }


def _entry_key(market: str, player_name: str, tour: str) -> str:
    return f"{bb.normalize_market(market)}|{bb.name_key(player_name)}|{bb.normalize_tour(tour)}"


def _direction(move_pp: float) -> str:
    if move_pp >= STEAM_PP_THRESHOLD:
        return "steam"
    if move_pp <= DRIFT_PP_THRESHOLD:
        return "drift"
    return "flat"


def update_history_state(
    existing: Optional[Dict[str, Any]],
    board: Sequence[Dict[str, Any]],
    context: Dict[str, Any],
    *,
    timestamp: Optional[str] = None,
) -> Dict[str, Any]:
    """Merge a fresh scored board into the event odds history state."""
    ts = timestamp or utc_now_iso()
    event_slug = context["event_slug"]
    event_name = context["event_name"]
    event_started = bool(context.get("event_started"))

    # Reset history when a new event week begins
    if not existing or existing.get("event_slug") != event_slug:
        state: Dict[str, Any] = {
            "event_name": event_name,
            "event_slug": event_slug,
            "tour": context.get("tour", "PGA"),
            "event_started": event_started,
            "first_snapshot_at": ts,
            "last_snapshot_at": ts,
            "snapshot_count": 0,
            "entries": {},
            "movers": [],
        }
    else:
        state = dict(existing)
        state["entries"] = dict(existing.get("entries") or {})
        state["event_name"] = event_name
        state["event_started"] = bool(existing.get("event_started") or event_started)
        state["last_snapshot_at"] = ts

    state["snapshot_count"] = int(state.get("snapshot_count") or 0) + 1
    entries: Dict[str, Dict[str, Any]] = state["entries"]

    for row in board:
        price = row.get("best_price")
        if price is None:
            continue
        book_key = row.get("best_book_key") or ""
        book_lbl = row.get("best_book") or ""
        imp = bb.american_to_implied(price)
        if imp is None:
            continue
        imp_r = round(imp, 5)
        price_i = int(round(price))
        fair = row.get("fair_odds")
        fair_i = int(round(fair)) if fair is not None else None
        ev = row.get("ev_pct")
        tier = row.get("tier") or ""
        k = _entry_key(row["market"], row["player_name"], row.get("tour") or "PGA")

        rec = entries.get(k)
        if rec is None:
            rec = {
                "player_name": row["player_name"],
                "market": row["market"],
                "tour": row.get("tour") or "PGA",
                "open_price": price_i,
                "open_book": book_lbl,
                "open_book_key": book_key,
                "open_implied": imp_r,
                "open_at": ts,
                "fair_open": fair_i,
                "current_price": price_i,
                "current_book": book_lbl,
                "current_book_key": book_key,
                "current_implied": imp_r,
                "fair_current": fair_i,
                "close_price": price_i if state["event_started"] else None,
                "close_implied": imp_r if state["event_started"] else None,
                "flagged_best_price": price_i if tier in ("best", "plus") else None,
                "flagged_best_book": book_key if tier in ("best", "plus") else None,
                "flagged_ev_pct": round(ev, 2) if (tier in ("best", "plus") and ev is not None) else None,
                "move_implied_pp": 0.0,
                "direction": "flat",
                "clv_pct": None,
                "history": [[ts, price_i, book_key, round(imp_r, 4)]],
            }
            entries[k] = rec
        else:
            rec["current_price"] = price_i
            rec["current_book"] = book_lbl
            rec["current_book_key"] = book_key
            rec["current_implied"] = imp_r
            if fair_i is not None:
                rec["fair_current"] = fair_i
            # Record the best flagged pre-lock price for CLV tracking
            if tier in ("best", "plus") and not state["event_started"]:
                prev_ev = rec.get("flagged_ev_pct")
                if prev_ev is None or (ev is not None and ev > prev_ev):
                    rec["flagged_best_price"] = price_i
                    rec["flagged_best_book"] = book_key
                    rec["flagged_ev_pct"] = round(ev, 2) if ev is not None else None
            # Lock closing line once event starts
            if state["event_started"] and rec.get("close_price") is None:
                rec["close_price"] = price_i
                rec["close_implied"] = imp_r
            # Append compact history point only when price or book changes
            hist = rec.get("history") or []
            if not hist or hist[-1][1] != price_i or hist[-1][2] != book_key:
                hist.append([ts, price_i, book_key, round(imp_r, 4)])
                if len(hist) > MAX_POINTS_PER_ENTRY:
                    # Keep opening point + most recent points
                    hist = [hist[0]] + hist[-(MAX_POINTS_PER_ENTRY - 1):]
                rec["history"] = hist

        # Recompute movement & CLV
        open_imp = float(rec.get("open_implied") or imp_r)
        move_pp = round((imp_r - open_imp) * 100.0, 2)
        rec["move_implied_pp"] = move_pp
        rec["direction"] = _direction(move_pp)

        if state["event_started"] and rec.get("close_price") is not None:
            ref_price = rec.get("flagged_best_price")
            ref_book = rec.get("flagged_best_book")
            if ref_price is not None:
                clv = bb.clv_percent(ref_price, rec["close_price"], ref_book)
                rec["clv_pct"] = round(clv, 2) if clv is not None else None

    # Build Biggest Movers / Steam list (top 12 by absolute implied-prob move)
    movers = []
    for rec in entries.values():
        mv = float(rec.get("move_implied_pp") or 0.0)
        if abs(mv) >= 0.25:
            movers.append({
                "player_name": rec["player_name"],
                "market": rec["market"],
                "tour": rec["tour"],
                "open_price": rec["open_price"],
                "current_price": rec["current_price"],
                "current_book": rec["current_book"],
                "move_implied_pp": mv,
                "direction": rec["direction"],
                "clv_pct": rec.get("clv_pct"),
            })
    movers.sort(key=lambda x: -abs(x["move_implied_pp"]))
    state["movers"] = movers[:12]
    return state


def prune_old_event_files(history_dir: Path, keep_slug: str) -> List[str]:
    """Remove older event history JSON files so data/odds_history/ stays compact."""
    removed: List[str] = []
    keep_names = {"current.json", f"{keep_slug}.json"}
    if not history_dir.exists():
        return removed
    for p in history_dir.glob("*.json"):
        if p.name not in keep_names:
            try:
                p.unlink()
                removed.append(p.name)
            except OSError:
                pass
    return removed


def run(data_dir: Path = DATA_DIR, history_dir: Optional[Path] = None) -> Dict[str, Any]:
    hdir = history_dir or (data_dir / "odds_history")
    hdir.mkdir(parents=True, exist_ok=True)

    betting_rows = _read_csv(data_dir / "betting_odds.csv")
    outright_rows = _read_csv(data_dir / "dg_outrights.csv")
    exchange_rows = _read_csv(data_dir / "exchange_odds.csv")

    # Snapshot across all books + exchanges so every source is tracked
    board = bb.build_outright_board(
        betting_rows,
        outright_rows,
        exchange_rows=exchange_rows,
        scope="all",
    )
    context = detect_event_context(data_dir)
    current_path = hdir / "current.json"
    existing = None
    if current_path.exists():
        try:
            existing = json.loads(current_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            existing = None

    state = update_history_state(existing, board, context)
    payload = json.dumps(state, separators=(",", ":")) + "\n"
    current_path.write_text(payload, encoding="utf-8")
    (hdir / f"{state['event_slug']}.json").write_text(payload, encoding="utf-8")
    prune_old_event_files(hdir, state["event_slug"])
    return {
        "event_name": state["event_name"],
        "event_slug": state["event_slug"],
        "event_started": state["event_started"],
        "snapshot_count": state["snapshot_count"],
        "entries_tracked": len(state["entries"]),
        "movers_count": len(state["movers"]),
        "bytes": len(payload.encode("utf-8")),
    }


def main() -> int:
    summary = run()
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
