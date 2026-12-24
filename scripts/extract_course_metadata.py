#!/usr/bin/env python3
"""Extract an authoritative static course metadata lookup table from historical logs
and pre_tournament_preview.csv into data/course_metadata.csv.

Keyed by course_num (when available), normalized course_name, and normalized event_name.
Prefers the most recent non-empty value across 2017..present logs, with overrides/additions
(including key stats and coordinates) from data/pre_tournament_preview.csv.

Usage:
  python scripts/extract_course_metadata.py
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = DATA / "course_metadata.csv"

# Static course profile columns from pga_tour_player_logs_*.csv:
# indices 91..110 (LOCATION..SCORING), 113 (TYPE), and 134..140 (FAIRWAY WIDTH..BUNKERS).
# Note: col 97 and col 136 are both named "GREEN SPEEDS" in the logs; we store them as
# "GREEN SPEEDS" (col 97) and "GREEN SPEEDS_2" (col 136) in course_metadata.csv so CSV
# DictReader never collides, and map them back to exact column indices when building logs.
LOG_META_SPEC: list[tuple[int, str]] = [
    (91, "LOCATION"),
    (92, "DESIGNER"),
    (93, "Redesigned"),
    (94, "STYLE"),
    (95, "GREENS"),
    (96, "GREENS (2)"),
    (97, "GREEN SPEEDS"),
    (98, "GREEN SIZE"),
    (99, "FAIRWAYS"),
    (100, "FAIRWAY LENGTH (sg.ft.)"),
    (101, "ROUGH LENGH"),
    (102, "ROUGH ACRES (sg.ft.)"),
    (103, "DRAINAGE"),
    (104, "YARDAGE"),
    (105, "LENGTH"),
    (106, "PAR"),
    (107, "Bunkers"),
    (108, "Water Hazards"),
    (109, "Water Hazards in Play"),
    (110, "SCORING"),
    (113, "TYPE"),
    (134, "FAIRWAY WIDTH"),
    (135, "GREEN WIDTH"),
    (136, "GREEN SPEEDS_2"),
    (137, "ROUGH LENGTH"),
    (138, "WATER HAZARDS"),
    (139, "ROUGH AMOUNT"),
    (140, "BUNKERS"),
]

PREVIEW_EXTRA_COLS = [
    "KEY STAT 1",
    "KEY STAT 2",
    "KEY STAT 3",
    "KEY STAT 4",
    "KEY STAT 5",
    "WEEKLY KEY STAT 1",
    "WEEKLY KEY STAT 2",
    "WEEKLY KEY STAT 3",
    "WEEKLY KEY STAT 4",
    "Latitude Tournament",
    "Longitude Tournament",
]

OUTPUT_COLUMNS = (
    ["course_num", "course_name", "course_name_norm", "event_name", "event_name_norm", "last_seen_year"]
    + [name for _, name in LOG_META_SPEC]
    + PREVIEW_EXTRA_COLS
)


def norm_key(text: str) -> str:
    s = (text or "").strip().lower()
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s


def read_csv_rows(path: Path) -> tuple[list[str], list[list[str]]]:
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            with open(path, "r", encoding=enc, newline="") as f:
                rd = csv.reader(f)
                hdr = next(rd, [])
                return hdr, list(rd)
        except UnicodeDecodeError:
            continue
    raise RuntimeError(f"Could not decode {path}")


def extract() -> list[dict[str, str]]:
    records: dict[tuple[str, str], dict[str, str]] = {}

    # Walk logs chronologically (2017 -> newest) so newer non-empty metadata wins.
    log_files = sorted(DATA.glob("pga_tour_player_logs_*_*.csv"))
    for path in log_files:
        m = re.search(r"pga_tour_player_logs_(d{4})_", path.name)
        file_year = m.group(1) if m else ""
        hdr, rows = read_csv_rows(path)
        if len(hdr) < 142:
            continue
        for row in rows:
            if len(row) < 142:
                continue
            has_meta = any(row[idx].strip() for idx, _ in LOG_META_SPEC)
            if not has_meta:
                continue
            cnum = row[11].strip()
            cname = row[10].strip()
            ename = row[4].strip()
            if not cnum and not cname:
                continue
            key = (cnum, norm_key(cname))
            rec = records.get(key)
            if rec is None:
                rec = {col: "" for col in OUTPUT_COLUMNS}
                rec["course_num"] = cnum
                rec["course_name"] = cname
                rec["course_name_norm"] = norm_key(cname)
                rec["event_name"] = ename
                rec["event_name_norm"] = norm_key(ename)
                rec["last_seen_year"] = file_year
                records[key] = rec
            else:
                if cname:
                    rec["course_name"] = cname
                if ename:
                    rec["event_name"] = ename
                    rec["event_name_norm"] = norm_key(ename)
                if file_year >= rec["last_seen_year"]:
                    rec["last_seen_year"] = file_year

            for idx, col_name in LOG_META_SPEC:
                val = row[idx].strip()
                if val:
                    rec[col_name] = val

    # Enrich with key stats, coordinates, and any additional courses from pre_tournament_preview.csv
    preview_path = DATA / "pre_tournament_preview.csv"
    if preview_path.exists():
        p_hdr, p_rows = read_csv_rows(preview_path)
        # Map preview header indices (handling duplicate GREEN SPEEDS at index 10 vs 31)
        idx_map: dict[str, int] = {}
        green_speeds_seen = 0
        for i, h in enumerate(p_hdr):
            h_clean = h.strip()
            if h_clean == "GREEN SPEEDS":
                green_speeds_seen += 1
                idx_map["GREEN SPEEDS" if green_speeds_seen == 1 else "GREEN SPEEDS_2"] = i
            elif h_clean not in idx_map:
                idx_map[h_clean] = i

        # Build lookup by normalized course_name and event_name
        by_cname = {rec["course_name_norm"]: rec for rec in records.values() if rec["course_name_norm"]}
        by_ename = {rec["event_name_norm"]: rec for rec in records.values() if rec["event_name_norm"]}

        for prow in p_rows:
            if not prow or len(prow) < 4:
                continue
            p_event = prow[idx_map.get("TOURNAMENT", 2)].strip() if len(prow) > 2 else ""
            p_course = prow[idx_map.get("COURSE NAME", 3)].strip() if len(prow) > 3 else ""
            p_season = prow[idx_map.get("SEASON", 1)].strip() if len(prow) > 1 else ""
            cn_norm = norm_key(p_course)
            en_norm = norm_key(p_event)
            if not cn_norm and not en_norm:
                continue

            rec = by_cname.get(cn_norm) or by_ename.get(en_norm)
            if rec is None:
                # Fuzzy prefix match on course name (e.g. "sedgefield" vs "sedgefield country club")
                for k_cn, candidate in by_cname.items():
                    if cn_norm and (cn_norm in k_cn or k_cn in cn_norm) and min(len(cn_norm), len(k_cn)) >= 6:
                        rec = candidate
                        break
            if rec is None:
                rec = {col: "" for col in OUTPUT_COLUMNS}
                rec["course_name"] = p_course
                rec["course_name_norm"] = cn_norm
                rec["event_name"] = p_event
                rec["event_name_norm"] = en_norm
                rec["last_seen_year"] = p_season
                records[("", cn_norm or en_norm)] = rec
                if cn_norm:
                    by_cname[cn_norm] = rec
                if en_norm:
                    by_ename[en_norm] = rec

            # Fill metadata + extra columns from preview
            for col_name in [name for _, name in LOG_META_SPEC] + PREVIEW_EXTRA_COLS:
                p_idx = idx_map.get(col_name)
                if p_idx is not None and p_idx < len(prow):
                    val = prow[p_idx].strip()
                    if val and (not rec[col_name] or col_name in PREVIEW_EXTRA_COLS):
                        rec[col_name] = val

    out_rows = sorted(
        records.values(),
        key=lambda r: (r["course_num"].zfill(6) if r["course_num"].isdigit() else "999999", r["course_name_norm"]),
    )
    return out_rows


def main() -> int:
    rows = extract()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=OUTPUT_COLUMNS)
        w.writeheader()
        w.writerows(rows)
    with_coords = sum(1 for r in rows if r["Latitude Tournament"] and r["Longitude Tournament"])
    with_ks = sum(1 for r in rows if r["KEY STAT 1"])
    print(f"Wrote {OUT} ({len(rows)} courses, {with_coords} with coords, {with_ks} with key stats)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
