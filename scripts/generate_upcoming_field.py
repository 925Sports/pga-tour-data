#!/usr/bin/env python3
"""Build data/upcoming_field.csv from Data Golf field-updates.

Primary source: data/dg_field.csv, which scripts/sync_datagolf.py writes from the
Data Golf field-updates endpoint for tour=pga and tour=upcoming_pga. With
--from-api (and DATAGOLF_API_KEY set) the field is refreshed from the API first,
including the euro / kft / opp tours that the legacy Google field sheet carried.

Output uses the exact 22-column schema that scripts/field_utils.py and
index.html already read.

Safety:
- Never replaces upcoming_field.csv with an empty file.
- Off-season guard: when every Data Golf PGA field event has already finished
  (date_end < today) and upcoming_field.csv already has rows, the existing file
  is kept so the Cheat Sheet / Recent Form / Course History generators keep the
  same field they had before.
- --fallback-sheets downloads the legacy Google field sheet only when Data Golf
  has no usable field rows.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

UPCOMING_FIELD_COLUMNS = [
    "tour", "event_name", "event_id", "date_start", "date_end", "course_name",
    "multi_course", "current_round", "player_name", "dg_id", "player_num",
    "country", "am", "dg_rank", "owgr_rank", "tour_rank", "pre_tourn_pageviews",
    "r1_teetime", "r1_start_hole", "r1_wave", "r1_course_name", "teetimes_json",
]

LEGACY_SHEET_URL = (
    "https://docs.google.com/spreadsheets/d/e/2PACX-1vTYFnwmt5yHygXP28HHRrg47ARQgV0IKm3wnaxoIz8MnGJH_mcIj6HUY96tbl1j7vD2r8JRDgR1wVxD/"
    "pub?gid=2136420689&single=true&output=csv"
)

PGA_TOURS = {"pga", "upcoming_pga"}
API_TOURS = ("pga", "upcoming_pga", "euro", "kft", "opp")
SKIP_TOUR_RE = re.compile(r"kft|korn|liv|opp|euro|dp\b|asian|champions|senior", re.I)


def _today() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)


def read_csv(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _clean(v: Any) -> str:
    if v is None:
        return ""
    s = str(v).strip()
    return "" if s.lower() in ("nan", "none", "null") else s


def _parse_date(s: str) -> Optional[datetime]:
    s = _clean(s)[:10]
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d")
    except ValueError:
        return None


def _event_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


def _tokens(name: str) -> set:
    stop = {"the", "presented", "by", "in", "of", "championship", "tour", "pga", "golf"}
    return {t for t in re.findall(r"[a-z0-9]+", str(name or "").lower()) if t not in stop and len(t) > 1}


def match_schedule(event_name: str, date_start: str, schedule: Sequence[Dict[str, str]]) -> Dict[str, str]:
    """Find the schedule row for an event (exact name, then token overlap on the same start date)."""
    key = _event_key(event_name)
    for s in schedule:
        if _event_key(s.get("event_name", "")) == key:
            return s
    want = _tokens(event_name)
    best: Dict[str, str] = {}
    best_score = 0
    for s in schedule:
        sd = _clean(s.get("start_date"))[:10]
        if date_start and sd and sd != date_start[:10]:
            continue
        score = len(want & _tokens(s.get("event_name", "")))
        if score > best_score:
            best, best_score = s, score
    return best if best_score >= 1 else {}


def _teetimes(raw: Any) -> List[Dict[str, Any]]:
    if isinstance(raw, list):
        return [t for t in raw if isinstance(t, dict)]
    s = _clean(raw)
    if not s:
        return []
    try:
        val = json.loads(s)
    except (ValueError, TypeError):
        return []
    return [t for t in val if isinstance(t, dict)] if isinstance(val, list) else []


def fetch_field_from_api(tours: Iterable[str] = API_TOURS) -> List[Dict[str, Any]]:
    """Pull field-updates for each tour from the Data Golf API. Returns [] on any problem."""
    try:
        from datagolf_client import DataGolfClient
        from sync_datagolf import _extract_list
    except Exception as exc:  # pragma: no cover
        print(f"  [warn] Data Golf client unavailable: {exc}")
        return []
    client = DataGolfClient()
    if not client.is_configured:
        print("  [info] DATAGOLF_API_KEY not set; using data/dg_field.csv")
        return []
    out: List[Dict[str, Any]] = []
    for t in tours:
        try:
            payload = client.get_field_updates(tour=t)
        except Exception as exc:
            print(f"  [info] field-updates tour={t} unavailable: {exc}")
            continue
        rows, meta = _extract_list(payload, ("field", "players"))
        for r in rows:
            item: Dict[str, Any] = {
                "tour": t,
                "event_name": meta.get("event_name", ""),
                "course_name": meta.get("course", meta.get("course_name", "")),
                "date_start": meta.get("date_start", ""),
                "current_round": meta.get("current_round", ""),
            }
            item.update(r)
            item["tour"] = t
            out.append(item)
        print(f"  [ok] field-updates tour={t}: {len(rows)} players ({meta.get('event_name', '')})")
    return out


def build_rows(
    field_rows: Sequence[Dict[str, Any]],
    schedule_rows: Sequence[Dict[str, str]] = (),
    rankings_rows: Sequence[Dict[str, str]] = (),
) -> List[Dict[str, str]]:
    rank_by_id = {_clean(r.get("dg_id")): r for r in rankings_rows if _clean(r.get("dg_id"))}
    out: List[Dict[str, str]] = []
    seen = set()
    for r in field_rows:
        tour = _clean(r.get("tour")).lower() or "pga"
        event_name = _clean(r.get("event_name"))
        player_name = _clean(r.get("player_name"))
        if not event_name or not player_name:
            continue
        dg_id = _clean(r.get("dg_id"))
        dedupe = (tour, event_name.lower(), dg_id or player_name.lower())
        if dedupe in seen:
            continue
        seen.add(dedupe)

        date_start = _clean(r.get("date_start"))[:10]
        sched = match_schedule(event_name, date_start, schedule_rows) if not SKIP_TOUR_RE.search(tour) else {}
        if not date_start:
            date_start = _clean(sched.get("start_date"))[:10]
        ds = _parse_date(date_start)
        date_end = (ds + timedelta(days=3)).strftime("%Y-%m-%d") if ds else ""

        tts = _teetimes(r.get("teetimes"))
        r1 = next((t for t in tts if str(t.get("round_num")) == "1"), None)
        if r1 is None and not tts:
            r1_tt, r1_hole = _clean(r.get("r1_teetime")), _clean(r.get("r1_start_hole"))
            r1_wave, r1_course = _clean(r.get("r1_wave")), _clean(r.get("r1_course_name"))
        elif r1 is not None:
            tt = _clean(r1.get("teetime"))
            # Data Golf teetimes look like "2026-12-10 09:55"; keep the time part.
            r1_tt = tt.split(" ", 1)[1] if " " in tt else tt
            r1_hole, r1_wave = _clean(r1.get("start_hole")), _clean(r1.get("wave"))
            r1_course = _clean(r1.get("course_name"))
        else:
            r1_tt = r1_hole = r1_wave = r1_course = ""

        course_name = _clean(r.get("course_name")) or _clean(r.get("course")) or _clean(sched.get("course"))
        courses = {c.strip() for c in course_name.split(";") if c.strip()}
        courses |= {_clean(t.get("course_name")) for t in tts if _clean(t.get("course_name"))}
        multi = _clean(r.get("multi_course")).lower() or ("yes" if len(courses) > 1 else "no")

        rank = rank_by_id.get(dg_id, {})
        out.append({
            "tour": tour,
            "event_name": event_name,
            "event_id": _clean(r.get("event_id")) or _clean(sched.get("event_id")),
            "date_start": date_start,
            "date_end": date_end,
            "course_name": course_name,
            "multi_course": multi,
            "current_round": _clean(r.get("current_round")) or "1",
            "player_name": player_name,
            "dg_id": dg_id,
            "player_num": _clean(r.get("player_num")) or _clean(r.get("pga_number")),
            "country": _clean(r.get("country")) or _clean(rank.get("country")),
            "am": _clean(r.get("am")) or "0",
            "dg_rank": _clean(r.get("dg_rank")) or _clean(rank.get("datagolf_rank")),
            "owgr_rank": _clean(r.get("owgr_rank")) or _clean(rank.get("owgr_rank")),
            "tour_rank": _clean(r.get("tour_rank")),
            "pre_tourn_pageviews": _clean(r.get("pre_tourn_pageviews")) or "0",
            "r1_teetime": r1_tt,
            "r1_start_hole": r1_hole,
            "r1_wave": r1_wave,
            "r1_course_name": r1_course,
            "teetimes_json": json.dumps(tts, separators=(",", ":"), ensure_ascii=False) if tts else "[]",
        })
    return out


def _is_pga(tour: str) -> bool:
    t = (tour or "").strip().lower()
    if SKIP_TOUR_RE.search(t):
        return False
    return t in PGA_TOURS or t.startswith("pga") or t.endswith("_pga") or t == ""


def all_pga_events_finished(rows: Sequence[Dict[str, str]], today: Optional[datetime] = None) -> bool:
    today = today or _today()
    pga = [r for r in rows if _is_pga(r.get("tour", ""))]
    if not pga:
        return False
    ends = []
    for r in pga:
        de = _parse_date(r.get("date_end", "")) or _parse_date(r.get("date_start", ""))
        if de is None:
            return False
        ends.append(de)
    return max(ends) < today


def write_rows(path: Path, rows: Sequence[Dict[str, str]]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=UPCOMING_FIELD_COLUMNS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    os.replace(tmp, path)


def _fallback_sheet(target: Path) -> bool:
    script = ROOT / "scripts" / "download_csv.sh"
    print("  [fallback] Data Golf field empty; trying legacy Google field sheet")
    res = subprocess.run(["bash", str(script), LEGACY_SHEET_URL, str(target), "event_name"])
    return res.returncode == 0


def generate(
    data_dir: Path,
    from_api: bool = False,
    fallback_sheets: bool = False,
    allow_finished: bool = False,
    today: Optional[datetime] = None,
    field_rows: Optional[Sequence[Dict[str, Any]]] = None,
) -> str:
    """Returns 'written', 'kept-offseason', 'kept-empty' or 'sheet-fallback'."""
    target = data_dir / "upcoming_field.csv"
    existing = read_csv(target)

    rows: List[Dict[str, Any]] = list(field_rows) if field_rows is not None else []
    if field_rows is None and from_api:
        rows = fetch_field_from_api()
    if not rows:
        rows = read_csv(data_dir / "dg_field.csv")
        if rows:
            print(f"  using data/dg_field.csv ({len(rows)} rows)")

    built = build_rows(rows, [s for s in read_csv(data_dir / "dg_schedule.csv") if str(s.get("tour") or "pga").strip().lower() not in ("euro", "kft")], read_csv(data_dir / "dg_rankings.csv"))
    pga_built = [r for r in built if _is_pga(r["tour"])]

    if not pga_built:
        if fallback_sheets and _fallback_sheet(target):
            return "sheet-fallback"
        print("  [skip] upcoming_field.csv: Data Golf field-updates has no PGA players; keeping existing file")
        return "kept-empty"

    if not allow_finished and existing and all_pga_events_finished(built, today):
        evs = sorted({r["event_name"] for r in pga_built})
        print(f"  [skip] upcoming_field.csv: Data Golf field ({', '.join(evs)}) already finished; keeping existing file")
        return "kept-offseason"

    write_rows(target, built)
    summary: Dict[Any, int] = {}
    for r in built:
        k = (r["tour"], r["event_name"])
        summary[k] = summary.get(k, 0) + 1
    for (tour, ev), n in summary.items():
        print(f"  {n} rows: tour={tour} event={ev}")
    print(f"  [ok] upcoming_field.csv: {len(built)} rows from Data Golf")
    return "written"


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data-dir", default=str(ROOT / "data"))
    p.add_argument("--from-api", action="store_true", help="Refresh field-updates from the Data Golf API first")
    p.add_argument("--fallback-sheets", action="store_true", help="Use the legacy Google field sheet only if Data Golf has no field")
    p.add_argument("--allow-finished", action="store_true", help="Write even when every Data Golf PGA event has finished")
    args = p.parse_args(argv)
    print("Building upcoming_field.csv from Data Golf field-updates...")
    status = generate(Path(args.data_dir), args.from_api, args.fallback_sheets, args.allow_finished)
    print(f"upcoming_field status: {status}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
