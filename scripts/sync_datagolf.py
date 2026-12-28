#!/usr/bin/env python3
"""Sync Data Golf API endpoints into data/ CSVs for 925Sports/pga-tour-data.

Design principles:
- When DATAGOLF_API_KEY is unset, logs a clear message and exits 0 (unless --require-key
  is passed) so existing Google Sheet-based workflows keep running cleanly as fallbacks.
- Each endpoint is isolated so one endpoint error or empty off-week response never
  aborts the other endpoints.
- Never overwrites an existing CSV with empty/invalid data (writes atomically).
- Optionally enriches data/betting_odds.csv (odds_datagolf_baseline) and syncs
  data/upcoming_field.csv in the exact schema expected by scripts/field_utils.py.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from datagolf_client import DataGolfAuthError, DataGolfClient, DataGolfError

DEFAULT_DATA_DIR = ROOT / "data"

OUTRIGHT_MARKETS = ("win", "top_5", "top_10", "top_20", "make_cut")
MATCHUP_MARKETS = ("tournament_matchups", "round_matchups", "3_balls")

# Exact schema expected by scripts/field_utils.py and existing generators
UPCOMING_FIELD_COLUMNS = [
    "tour",
    "event_name",
    "event_id",
    "date_start",
    "date_end",
    "course_name",
    "multi_course",
    "current_round",
    "player_name",
    "dg_id",
    "player_num",
    "country",
    "am",
    "dg_rank",
    "owgr_rank",
    "tour_rank",
    "pre_tourn_pageviews",
    "r1_teetime",
    "r1_start_hole",
    "r1_wave",
    "r1_course_name",
    "teetimes_json",
]

ALL_ENDPOINTS = (
    "schedule",
    "field",
    "rankings",
    "skill_ratings",
    "pre_tournament",
    "dfs_projections",
    "outrights",
    "matchups",
    "live_stats",
    "in_play",
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _norm_player_key(name: str) -> str:
    """Normalize 'Last, First' or 'First Last' into lowercase 'first last' for matching."""
    s = str(name or "").strip()
    if "," in s:
        parts = [p.strip() for p in s.split(",", 1)]
        if len(parts) == 2 and parts[0] and parts[1]:
            s = f"{parts[1]} {parts[0]}"
    s = re.sub(r"[^a-z0-9\s]", "", s.lower())
    return " ".join(s.split())


def _stringify(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, (dict, list)):
        return json.dumps(val, separators=(",", ":"), ensure_ascii=False)
    return str(val)


def _write_rows_csv(
    path: Path,
    rows: Sequence[Dict[str, Any]],
    fieldnames: Optional[Sequence[str]] = None,
) -> bool:
    """Atomically write non-empty list of dicts to CSV. Returns True if written."""
    if not rows:
        print(f"  [skip] {path.name}: empty payload, keeping existing file unchanged")
        return False

    if fieldnames is None:
        seen: List[str] = []
        seen_set = set()
        for r in rows:
            for k in r.keys():
                if k not in seen_set:
                    seen_set.add(k)
                    seen.append(k)
        cols = seen
    else:
        cols = list(fieldnames)

    if not cols:
        print(f"  [skip] {path.name}: no columns found, keeping existing file unchanged")
        return False

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
            writer.writeheader()
            for r in rows:
                writer.writerow({c: _stringify(r.get(c)) for c in cols})
        os.replace(tmp_path, path)
        print(f"  [ok]   {path.name}: {len(rows)} rows, {len(cols)} cols")
        return True
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _extract_list(payload: Any, keys: Sequence[str]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Extract list of row dicts and top-level metadata from a Data Golf JSON response."""
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)], {}
    if not isinstance(payload, dict):
        return [], {}
    meta = {k: v for k, v in payload.items() if not isinstance(v, (list, dict))}
    for key in keys:
        val = payload.get(key)
        if isinstance(val, list):
            return [x for x in val if isinstance(x, dict)], meta
    return [], meta


# ------------------------------------------------------------------
# Per-endpoint sync helpers
# ------------------------------------------------------------------

def sync_schedule(client: DataGolfClient, data_dir: Path, tour: str, season: int, write: bool = True) -> List[Dict[str, Any]]:
    payload = client.get_schedule(tour=tour, season=season, upcoming_only="no")
    rows, meta = _extract_list(payload, ("schedule", "events"))
    synced = _utc_now_iso()
    out: List[Dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        item.setdefault("tour", meta.get("tour", tour))
        item.setdefault("season", meta.get("current_season", season))
        item["synced_at"] = synced
        out.append(item)
    if write:
        _write_rows_csv(data_dir / "dg_schedule.csv", out)
    return out


def sync_field(client: DataGolfClient, data_dir: Path, tour: str) -> List[Dict[str, Any]]:
    synced = _utc_now_iso()
    out: List[Dict[str, Any]] = []
    tours_to_fetch = [tour]
    if tour == "pga":
        tours_to_fetch.append("upcoming_pga")

    for t in tours_to_fetch:
        try:
            payload = client.get_field_updates(tour=t)
        except DataGolfError as exc:
            if t == "upcoming_pga":
                print(f"  [info] field-updates tour=upcoming_pga unavailable: {exc}")
                continue
            raise
        rows, meta = _extract_list(payload, ("field", "players"))
        for r in rows:
            item = {
                "tour": t,
                "event_name": meta.get("event_name", ""),
                "course_name": meta.get("course", meta.get("course_name", "")),
                "date_start": meta.get("date_start", ""),
                "current_round": meta.get("current_round", ""),
                "last_updated": meta.get("last_updated", ""),
            }
            item.update(r)
            item["synced_at"] = synced
            out.append(item)

    _write_rows_csv(data_dir / "dg_field.csv", out)
    return out


def sync_rankings(client: DataGolfClient, data_dir: Path) -> List[Dict[str, Any]]:
    payload = client.get_dg_rankings()
    rows, meta = _extract_list(payload, ("rankings", "players"))
    synced = _utc_now_iso()
    out: List[Dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        if meta.get("last_updated"):
            item["last_updated"] = meta["last_updated"]
        item["synced_at"] = synced
        out.append(item)
    _write_rows_csv(data_dir / "dg_rankings.csv", out)
    return out


def sync_skill_ratings(client: DataGolfClient, data_dir: Path) -> List[Dict[str, Any]]:
    payload = client.get_skill_ratings(display="value")
    rows, meta = _extract_list(payload, ("players", "rankings"))
    synced = _utc_now_iso()
    out: List[Dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        if meta.get("last_updated"):
            item["last_updated"] = meta["last_updated"]
        item["synced_at"] = synced
        out.append(item)
    _write_rows_csv(data_dir / "dg_skill_ratings.csv", out)
    return out


def sync_pre_tournament(client: DataGolfClient, data_dir: Path, tour: str) -> List[Dict[str, Any]]:
    payload = client.get_pre_tournament_preds(tour=tour, dead_heat="yes", odds_format="percent")
    if not isinstance(payload, dict):
        return []
    synced = _utc_now_iso()
    event_name = payload.get("event_name", "")
    last_updated = payload.get("last_updated", "")
    models_available = payload.get("models_available", "")

    bhf = payload.get("baseline_history_fit") or []
    base = payload.get("baseline") or []
    if not isinstance(bhf, list):
        bhf = []
    if not isinstance(base, list):
        base = []

    base_by_id: Dict[str, Dict[str, Any]] = {}
    for r in base:
        if isinstance(r, dict):
            key = str(r.get("dg_id") or r.get("player_name") or "")
            if key:
                base_by_id[key] = r

    primary = bhf if bhf else base
    out: List[Dict[str, Any]] = []
    for r in primary:
        if not isinstance(r, dict):
            continue
        item: Dict[str, Any] = {
            "tour": tour,
            "event_name": event_name,
            "last_updated": last_updated,
            "models_available": models_available,
        }
        item.update(r)
        key = str(r.get("dg_id") or r.get("player_name") or "")
        if bhf and key in base_by_id:
            b = base_by_id[key]
            for metric in ("win", "top_5", "top_10", "top_20", "make_cut"):
                if metric in b:
                    item[f"baseline_{metric}"] = b[metric]
        item["synced_at"] = synced
        out.append(item)

    _write_rows_csv(data_dir / "dg_pre_tournament.csv", out)
    return out


def sync_dfs_projections(client: DataGolfClient, data_dir: Path, tour: str) -> List[Dict[str, Any]]:
    payload = client.get_dfs_projections(tour=tour, site="draftkings", slate="main")
    rows, meta = _extract_list(payload, ("projections", "players"))
    synced = _utc_now_iso()
    out: List[Dict[str, Any]] = []
    for r in rows:
        item: Dict[str, Any] = {
            "tour": tour,
            "event_name": meta.get("event_name", ""),
            "site": meta.get("site", "draftkings"),
            "slate": meta.get("slate", "main"),
            "last_updated": meta.get("last_updated", ""),
        }
        item.update(r)
        item["synced_at"] = synced
        out.append(item)
    _write_rows_csv(data_dir / "dg_dfs_projections.csv", out)
    return out


def sync_outrights(
    client: DataGolfClient,
    data_dir: Path,
    tour: str,
    markets: Sequence[str] = OUTRIGHT_MARKETS,
    write: bool = True,
) -> List[Dict[str, Any]]:
    synced = _utc_now_iso()
    out: List[Dict[str, Any]] = []
    for market in markets:
        try:
            payload = client.get_outright_odds(tour=tour, market=market, odds_format="american")
        except DataGolfError as exc:
            print(f"  [warn] outrights market={market} failed: {exc}")
            continue
        rows, meta = _extract_list(payload, ("odds", "players"))
        for r in rows:
            item: Dict[str, Any] = {
                "tour": tour,
                "event_name": meta.get("event_name", ""),
                "market": meta.get("market", market),
                "last_updated": meta.get("last_updated", ""),
            }
            for k, v in r.items():
                if k == "datagolf" and isinstance(v, dict):
                    item["dg_baseline"] = v.get("baseline", "")
                    item["dg_baseline_history_fit"] = v.get("baseline_history_fit", "")
                else:
                    item[k] = v
            item["synced_at"] = synced
            out.append(item)
    if write:
        _write_rows_csv(data_dir / "dg_outrights.csv", out)
    return out


def sync_matchups(
    client: DataGolfClient,
    data_dir: Path,
    tour: str,
    markets: Sequence[str] = MATCHUP_MARKETS,
    write: bool = True,
) -> List[Dict[str, Any]]:
    synced = _utc_now_iso()
    out: List[Dict[str, Any]] = []
    for market in markets:
        try:
            payload = client.get_matchup_odds(tour=tour, market=market, odds_format="american")
        except DataGolfError as exc:
            print(f"  [warn] matchups market={market} failed: {exc}")
            continue
        rows, meta = _extract_list(payload, ("match_list", "matchups"))
        for r in rows:
            item: Dict[str, Any] = {
                "tour": tour,
                "event_name": meta.get("event_name", ""),
                "market": meta.get("market", market),
                "last_updated": meta.get("last_updated", ""),
            }
            for k, v in r.items():
                if k == "odds" and isinstance(v, dict):
                    for book, book_odds in v.items():
                        if isinstance(book_odds, dict):
                            for slot, odd_val in book_odds.items():
                                item[f"{book}_{slot}"] = odd_val
                        else:
                            item[f"odds_{book}"] = book_odds
                else:
                    item[k] = v
            item["synced_at"] = synced
            out.append(item)
    if write:
        _write_rows_csv(data_dir / "dg_matchups.csv", out)
    return out


def sync_live_stats(client: DataGolfClient, data_dir: Path) -> List[Dict[str, Any]]:
    payload = client.get_live_tournament_stats()
    rows, meta = _extract_list(payload, ("live_stats", "players", "data"))
    synced = _utc_now_iso()
    out: List[Dict[str, Any]] = []
    for r in rows:
        item: Dict[str, Any] = {
            "event_name": meta.get("event_name", ""),
            "course_name": meta.get("course_name", ""),
            "last_updated": meta.get("last_updated", ""),
            "stat_round": meta.get("stat_round", ""),
        }
        item.update(r)
        item["synced_at"] = synced
        out.append(item)
    _write_rows_csv(data_dir / "dg_live_stats.csv", out)
    return out


def sync_in_play(client: DataGolfClient, data_dir: Path, tour: str) -> List[Dict[str, Any]]:
    payload = client.get_in_play_preds(tour=tour, dead_heat="no", odds_format="percent")
    rows, meta = _extract_list(payload, ("data", "players", "preds"))
    info = payload.get("info", {}) if isinstance(payload, dict) else {}
    if not isinstance(info, dict):
        info = {}
    synced = _utc_now_iso()
    out: List[Dict[str, Any]] = []
    for r in rows:
        item: Dict[str, Any] = {
            "tour": tour,
            "event_name": info.get("event_name", meta.get("event_name", "")),
            "current_round": info.get("current_round", ""),
            "last_updated": info.get("last_update", meta.get("last_updated", "")),
        }
        item.update(r)
        item["synced_at"] = synced
        out.append(item)
    _write_rows_csv(data_dir / "dg_in_play.csv", out)
    return out


# ------------------------------------------------------------------
# Enrichment helpers (betting_odds.csv + upcoming_field.csv)
# ------------------------------------------------------------------

def enrich_betting_odds(data_dir: Path, outrights_rows: Optional[Sequence[Dict[str, Any]]] = None) -> int:
    """Populate odds_datagolf_baseline in data/betting_odds.csv from Data Golf outrights.

    Returns the number of rows updated.
    """
    odds_path = data_dir / "betting_odds.csv"
    if not odds_path.exists():
        return 0

    if outrights_rows is None:
        dg_out_path = data_dir / "dg_outrights.csv"
        if not dg_out_path.exists():
            return 0
        with dg_out_path.open("r", encoding="utf-8", newline="") as f:
            outrights_rows = list(csv.DictReader(f))

    if not outrights_rows:
        return 0

    # Index by (market, normalized_player_name) -> baseline odds.
    # betting_odds.csv holds PGA / opposite-field rows, so DP World / Korn Ferry
    # outright rows (same golfer can appear on another tour) never override them.
    lookup: Dict[Tuple[str, str], str] = {}
    for r in outrights_rows:
        if str(r.get("tour") or "pga").strip().lower() in ("euro", "kft"):
            continue
        mkt = str(r.get("market") or "").strip().lower()
        name_key = _norm_player_key(r.get("player_name", ""))
        baseline = str(r.get("dg_baseline_history_fit") or r.get("dg_baseline") or "").strip()
        if mkt and name_key and baseline:
            lookup[(mkt, name_key)] = baseline

    if not lookup:
        return 0

    with odds_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = list(reader.fieldnames or [])
        existing = list(reader)

    if not existing or not fieldnames:
        return 0
    if "odds_datagolf_baseline" not in fieldnames:
        fieldnames.append("odds_datagolf_baseline")

    updated = 0
    for row in existing:
        mkt = str(row.get("market") or "").strip().lower()
        # Normalize common market aliases
        if mkt in ("winner", "outright", "outright_winner"):
            mkt = "win"
        name_key = _norm_player_key(row.get("player_name") or row.get("player_name_raw") or "")
        val = lookup.get((mkt, name_key))
        if val and row.get("odds_datagolf_baseline") != val:
            row["odds_datagolf_baseline"] = val
            updated += 1

    if updated > 0:
        _write_rows_csv(odds_path, existing, fieldnames=fieldnames)
        print(f"  [ok]   betting_odds.csv: enriched {updated} rows with odds_datagolf_baseline")
    return updated


def _infer_date_end(date_start: str, schedule_rows: Sequence[Dict[str, Any]], event_name: str) -> str:
    if not date_start:
        return ""
    # Check schedule for matching event end date if provided
    ev_low = event_name.strip().lower()
    for s in schedule_rows:
        if str(s.get("event_name") or "").strip().lower() == ev_low:
            if s.get("end_date"):
                return str(s["end_date"])
    try:
        dt = datetime.strptime(date_start[:10], "%Y-%m-%d")
        return (dt + timedelta(days=3)).strftime("%Y-%m-%d")
    except ValueError:
        return ""


def sync_upcoming_field_from_dg(
    data_dir: Path,
    field_rows: Sequence[Dict[str, Any]],
    schedule_rows: Optional[Sequence[Dict[str, Any]]] = None,
    rankings_rows: Optional[Sequence[Dict[str, Any]]] = None,
) -> bool:
    """Write data/upcoming_field.csv in the exact schema expected by scripts/field_utils.py.

    Only overwrites upcoming_field.csv when field_rows contains valid PGA players.
    """
    if not field_rows:
        print("  [skip] upcoming_field.csv: no Data Golf field rows, keeping existing file unchanged")
        return False

    schedule_rows = list(schedule_rows or [])
    rank_by_dg_id: Dict[str, Dict[str, Any]] = {}
    for r in (rankings_rows or []):
        dg_id = str(r.get("dg_id") or "").strip()
        if dg_id:
            rank_by_dg_id[dg_id] = r

    sched_by_event: Dict[str, Dict[str, Any]] = {}
    for s in schedule_rows:
        ev = str(s.get("event_name") or "").strip().lower()
        if ev:
            sched_by_event[ev] = s

    out: List[Dict[str, Any]] = []
    for r in field_rows:
        ev_name = str(r.get("event_name") or "").strip()
        player_name = str(r.get("player_name") or "").strip()
        if not ev_name or not player_name:
            continue

        sched = sched_by_event.get(ev_name.lower(), {})
        date_start = str(r.get("date_start") or sched.get("start_date") or "").strip()[:10]
        date_end = _infer_date_end(date_start, schedule_rows, ev_name)
        dg_id = str(r.get("dg_id") or "").strip()
        rank_info = rank_by_dg_id.get(dg_id, {})

        teetimes = r.get("teetimes")
        r1_tt, r1_hole, r1_wave, r1_course = "", "", "", ""
        if isinstance(teetimes, list):
            for tt in teetimes:
                if isinstance(tt, dict) and str(tt.get("round_num")) == "1":
                    r1_tt = str(tt.get("teetime") or "")
                    r1_hole = str(tt.get("start_hole") or "")
                    r1_wave = str(tt.get("wave") or "")
                    r1_course = str(tt.get("course_name") or "")
                    break
            tt_json = json.dumps(teetimes, separators=(",", ":"), ensure_ascii=False)
        else:
            r1_tt = str(r.get("r1_teetime") or "")
            r1_hole = str(r.get("r1_start_hole") or "")
            r1_wave = str(r.get("r1_wave") or "")
            r1_course = str(r.get("r1_course_name") or "")
            tt_json = "[]"

        out.append({
            "tour": str(r.get("tour") or "pga").strip().lower(),
            "event_name": ev_name,
            "event_id": str(r.get("event_id") or sched.get("event_id") or ""),
            "date_start": date_start,
            "date_end": date_end,
            "course_name": str(r.get("course_name") or r.get("course") or sched.get("course") or ""),
            "multi_course": str(r.get("multi_course") or "no"),
            "current_round": str(r.get("current_round") or "1"),
            "player_name": player_name,
            "dg_id": dg_id,
            "player_num": str(r.get("pga_number") or r.get("player_num") or ""),
            "country": str(r.get("country") or rank_info.get("country") or ""),
            "am": str(r.get("am") if r.get("am") is not None else "0"),
            "dg_rank": str(r.get("dg_rank") or rank_info.get("datagolf_rank") or ""),
            "owgr_rank": str(r.get("owgr_rank") or rank_info.get("owgr_rank") or ""),
            "tour_rank": str(r.get("tour_rank") or ""),
            "pre_tourn_pageviews": str(r.get("pre_tourn_pageviews") or "0"),
            "r1_teetime": r1_tt,
            "r1_start_hole": r1_hole,
            "r1_wave": r1_wave,
            "r1_course_name": r1_course,
            "teetimes_json": tt_json,
        })

    if not out:
        print("  [skip] upcoming_field.csv: 0 valid player rows after normalization")
        return False

    return _write_rows_csv(data_dir / "upcoming_field.csv", out, fieldnames=UPCOMING_FIELD_COLUMNS)



# ------------------------------------------------------------------
# Additional tours (DP World Tour = euro, Korn Ferry Tour = kft)
# ------------------------------------------------------------------

EXTRA_TOUR_FILES = {
    "schedule": "dg_schedule.csv",
    "outrights": "dg_outrights.csv",
    "matchups": "dg_matchups.csv",
}


def _read_csv_rows(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))
    except Exception:
        return []


def _row_tour(r: Dict[str, Any], default: str = "pga") -> str:
    return str(r.get("tour") or default).strip().lower()


def sync_extra_tours(
    client: DataGolfClient,
    data_dir: Path,
    primary_tour: str,
    extra_tours: Sequence[str],
    season: int,
    endpoints: Optional[Sequence[str]] = None,
    primary_rows: Optional[Dict[str, List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """Append DP World Tour / Korn Ferry Tour rows to schedule, outrights and matchups.

    Runs only after the primary (PGA) sync. Every extra-tour request is isolated:
    an error, 404, or empty off-season response is logged and the rows already on
    disk for that tour are kept, so the PGA data is never affected.
    """
    primary_rows = primary_rows or {}
    selected = set(endpoints) if endpoints else set(EXTRA_TOUR_FILES)
    summary: Dict[str, Any] = {}
    primary = str(primary_tour or "pga").strip().lower()
    tours = [t.strip().lower() for t in extra_tours if t and t.strip() and t.strip().lower() != primary]
    if not tours:
        return summary

    for ep, fname in EXTRA_TOUR_FILES.items():
        if ep not in selected:
            continue
        path = data_dir / fname
        existing = _read_csv_rows(path)
        base = primary_rows.get(ep)
        if base:
            base_rows = [dict(r) for r in base]
        else:
            # Primary sync produced nothing new (kept old file): keep its primary-tour rows.
            base_rows = [r for r in existing if _row_tour(r) == primary or _row_tour(r) not in tours]
            base_rows = [r for r in base_rows if _row_tour(r) not in tours]
        if not base_rows:
            print(f"  [skip] {fname}: no {primary} rows available; not adding other tours")
            continue

        extra_rows: List[Dict[str, Any]] = []
        for t in tours:
            fetched: List[Dict[str, Any]] = []
            failed = False
            try:
                if ep == "schedule":
                    # DP World / Korn Ferry seasons span calendar years; include next season too.
                    seen = set()
                    for yr in (season, season + 1):
                        try:
                            rows = sync_schedule(client, data_dir, t, yr, write=False)
                        except DataGolfAuthError:
                            raise
                        except Exception as exc:
                            print(f"  [info] {ep} tour={t} season={yr} unavailable: {exc}")
                            failed = True
                            continue
                        for r in rows:
                            r = dict(r)
                            r["tour"] = t
                            key = (str(r.get("event_id") or ""), str(r.get("event_name") or ""), str(r.get("season") or yr))
                            if key in seen:
                                continue
                            seen.add(key)
                            fetched.append(r)
                elif ep == "outrights":
                    fetched = [dict(r, tour=t) for r in sync_outrights(client, data_dir, t, write=False)]
                else:
                    fetched = [dict(r, tour=t) for r in sync_matchups(client, data_dir, t, write=False)]
            except DataGolfAuthError:
                raise
            except Exception as exc:
                print(f"  [info] {ep} tour={t} unavailable: {exc}")
                failed = True
            if fetched:
                print(f"  [ok]   {fname}: tour={t} {len(fetched)} rows")
                extra_rows.extend(fetched)
                summary[f"{ep}:{t}"] = len(fetched)
            else:
                kept = [r for r in existing if _row_tour(r) == t]
                if kept:
                    print(f"  [keep] {fname}: tour={t} returned no rows{' (error)' if failed else ''}; keeping {len(kept)} existing rows")
                else:
                    print(f"  [info] {fname}: tour={t} returned no rows{' (error)' if failed else ' (between events / off-season)'}")
                extra_rows.extend(kept)
                summary[f"{ep}:{t}"] = 0

        if extra_rows:
            _write_rows_csv(path, base_rows + extra_rows)
    return summary

# ------------------------------------------------------------------
# Main orchestrator
# ------------------------------------------------------------------

def run_sync(
    client: DataGolfClient,
    data_dir: Path = DEFAULT_DATA_DIR,
    tour: str = "pga",
    season: Optional[int] = None,
    endpoints: Optional[Sequence[str]] = None,
    do_sync_upcoming_field: bool = False,
    do_enrich_betting_odds: bool = True,
    extra_tours: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Run requested Data Golf endpoint syncs with per-endpoint error isolation."""
    season = int(season or datetime.now(timezone.utc).year)
    selected = list(endpoints) if endpoints else list(ALL_ENDPOINTS)

    results: Dict[str, Any] = {"ok": [], "failed": {}, "skipped": []}
    schedule_rows: List[Dict[str, Any]] = []
    field_rows: List[Dict[str, Any]] = []
    rankings_rows: List[Dict[str, Any]] = []
    outrights_rows: List[Dict[str, Any]] = []
    matchups_rows: List[Dict[str, Any]] = []

    handlers = {
        "schedule": lambda: sync_schedule(client, data_dir, tour, season),
        "field": lambda: sync_field(client, data_dir, tour),
        "rankings": lambda: sync_rankings(client, data_dir),
        "skill_ratings": lambda: sync_skill_ratings(client, data_dir),
        "pre_tournament": lambda: sync_pre_tournament(client, data_dir, tour),
        "dfs_projections": lambda: sync_dfs_projections(client, data_dir, tour),
        "outrights": lambda: sync_outrights(client, data_dir, tour),
        "matchups": lambda: sync_matchups(client, data_dir, tour),
        "live_stats": lambda: sync_live_stats(client, data_dir),
        "in_play": lambda: sync_in_play(client, data_dir, tour),
    }

    for ep in selected:
        fn = handlers.get(ep)
        if fn is None:
            print(f"  [warn] unknown endpoint: {ep}")
            results["skipped"].append(ep)
            continue
        try:
            rows = fn()
            if ep == "schedule":
                schedule_rows = rows
            elif ep == "field":
                field_rows = rows
            elif ep == "rankings":
                rankings_rows = rows
            elif ep == "outrights":
                outrights_rows = rows
            elif ep == "matchups":
                matchups_rows = rows
            if rows:
                results["ok"].append(ep)
            else:
                results["skipped"].append(ep)
        except DataGolfAuthError as exc:
            # Auth error affects every endpoint — record and stop early.
            print(f"  [auth] {ep}: {exc}")
            results["failed"][ep] = str(exc)
            break
        except Exception as exc:
            print(f"  [err]  {ep}: {exc}")
            results["failed"][ep] = str(exc)

    if extra_tours:
        try:
            results["extra_tours"] = sync_extra_tours(
                client,
                data_dir,
                primary_tour=tour,
                extra_tours=extra_tours,
                season=season,
                endpoints=selected,
                primary_rows={"schedule": schedule_rows, "outrights": outrights_rows, "matchups": matchups_rows},
            )
        except DataGolfAuthError as exc:
            print(f"  [auth] extra tours: {exc}")
            results["failed"]["extra_tours"] = str(exc)
        except Exception as exc:
            print(f"  [err]  extra tours: {exc}")
            results["failed"]["extra_tours"] = str(exc)

    if do_enrich_betting_odds:
        try:
            enrich_betting_odds(data_dir, outrights_rows=outrights_rows or None)
        except Exception as exc:
            print(f"  [err]  enrich_betting_odds: {exc}")
            results["failed"]["enrich_betting_odds"] = str(exc)

    if do_sync_upcoming_field and field_rows:
        try:
            sync_upcoming_field_from_dg(
                data_dir,
                field_rows=field_rows,
                schedule_rows=schedule_rows,
                rankings_rows=rankings_rows,
            )
        except Exception as exc:
            print(f"  [err]  sync_upcoming_field: {exc}")
            results["failed"]["sync_upcoming_field"] = str(exc)

    return results


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Sync Data Golf API data into data/ CSVs.")
    p.add_argument("--tour", default="pga", help="Tour code (default: pga)")
    p.add_argument(
        "--extra-tours",
        default=None,
        help="Comma-separated additional tours to append to schedule/outrights/matchups "
             "(default: euro,kft when --tour pga, otherwise none; pass '' to disable)",
    )
    p.add_argument("--season", type=int, default=None, help="Season year (default: current UTC year)")
    p.add_argument(
        "--endpoints",
        default="",
        help=f"Comma-separated subset of endpoints ({','.join(ALL_ENDPOINTS)})",
    )
    p.add_argument(
        "--sync-upcoming-field",
        action="store_true",
        help="Also update data/upcoming_field.csv from Data Golf field-updates (preserving field_utils schema)",
    )
    p.add_argument(
        "--no-enrich-betting-odds",
        action="store_true",
        help="Skip populating odds_datagolf_baseline in data/betting_odds.csv",
    )
    p.add_argument(
        "--require-key",
        action="store_true",
        help="Exit non-zero if DATAGOLF_API_KEY is not set (default: exit 0 gracefully)",
    )
    p.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR), help="Output data directory")
    return p.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    client = DataGolfClient()

    if not client.is_configured:
        msg = "DATAGOLF_API_KEY is not set; skipping Data Golf sync (Google Sheet fallbacks remain active)."
        print(msg)
        return 1 if args.require_key else 0

    endpoints = [e.strip() for e in args.endpoints.split(",") if e.strip()] if args.endpoints else None
    print(f"Starting Data Golf sync (tour={args.tour}, endpoints={endpoints or 'all'})...")
    if args.extra_tours is None:
        extra_tours = ["euro", "kft"] if str(args.tour).strip().lower() == "pga" else []
    else:
        extra_tours = [t.strip() for t in args.extra_tours.split(",") if t.strip()]
    summary = run_sync(
        client=client,
        data_dir=Path(args.data_dir),
        tour=args.tour,
        season=args.season,
        endpoints=endpoints,
        do_sync_upcoming_field=args.sync_upcoming_field,
        do_enrich_betting_odds=not args.no_enrich_betting_odds,
        extra_tours=extra_tours,
    )
    print(
        f"Data Golf sync complete: ok={len(summary['ok'])} "
        f"skipped={len(summary['skipped'])} failed={len(summary['failed'])}"
    )
    # Fail only if every attempted endpoint failed (e.g., bad API key or outage)
    if summary["failed"] and not summary["ok"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
