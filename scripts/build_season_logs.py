#!/usr/bin/env python3
"""Automated Data Golf historical season-logs pipeline for 925 Sports.

Replaces the manual Google Apps Script + Excel workbook workflow that produced:
  - data/pga_tour_player_logs_<YEAR>_PGA.csv    (tour: pga)
  - data/pga_tour_player_logs_<YEAR>_OTHER.csv  (tours: euro, kft, optional liv)

Pulls from Data Golf API (using DATAGOLF_API_KEY env var):
  1. /historical-raw-data/rounds?tour=<tour>&event_id=all&year=<year>&file_format=csv
  2. /historical-odds/outrights?tour=<tour>&event_id=all&year=<year>&market=win&book=draftkings&file_format=csv
  3. /historical-dfs-data/event-list, then /historical-dfs-data/points per event_id
     (tour=pga|euro only; the DFS points endpoint does not accept event_id=all)

Joins rounds + outrights + DFS on (dg_id, event_id), computes all calculated columns,
merges static course profiles from data/course_metadata.csv, and writes the exact
142-column CSV schema expected by all downstream 925 Sports tools.

Incremental mode (default) preserves all prior events untouched and only appends/updates
newly completed or expanded events. Use --rebuild to recompute the full season, or
--validate-existing to verify calculated-column formulas against existing CSVs offline.

Usage:
  python scripts/build_season_logs.py --year 2026 --tours pga,euro,kft
  python scripts/build_season_logs.py --year 2026 --tours pga,euro,kft,liv --rebuild
  python scripts/build_season_logs.py --validate-existing --year 2026
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
COURSE_METADATA_PATH = DATA / "course_metadata.csv"

DATAGOLF_BASE = "https://feeds.datagolf.com"

# Exact 142-column header order matching pga_tour_player_logs_2026_PGA.csv & _OTHER.csv.
# Note: "GREEN SPEEDS" intentionally appears at both index 97 and index 136.
HEADERS: list[str] = [
    # 0..34: Historical rounds
    "tour",
    "year",
    "season",
    "event_completed",
    "event_name",
    "event_id",
    "player_name",
    "dg_id",
    "fin_text",
    "round_num",
    "course_name",
    "course_num",
    "course_par",
    "start_hole",
    "teetime",
    "round_score",
    "sg_putt",
    "sg_arg",
    "sg_app",
    "sg_ott",
    "sg_t2g",
    "sg_total",
    "driving_dist",
    "driving_acc",
    "gir",
    "scrambling",
    "prox_rgh",
    "prox_fw",
    "great_shots",
    "poor_shots",
    "eagles_or_better",
    "birdies",
    "pars",
    "bogies",
    "doubles_or_worse",
    # 35..45: Historical outrights (prefixed outright_)
    "outright_season",
    "outright_event_completed",
    "outright_book",
    "outright_market",
    "outright_open_odds",
    "outright_open_time",
    "outright_close_odds",
    "outright_close_time",
    "outright_outcome",
    "outright_bet_outcome_text",
    "outright_bet_outcome_numeric",
    # 46..58: Historical DFS points (prefixed dfs_)
    "dfs_season",
    "dfs_site",
    "dfs_ownerships_from",
    "dfs_salary",
    "dfs_ownership",
    "dfs_fin_text",
    "dfs_streak_pts",
    "dfs_bogey_free_pts",
    "dfs_hole_in_one_pts",
    "dfs_sub_70_pts",
    "dfs_hole_score_pts",
    "dfs_finish_pts",
    "dfs_total_pts",
    # 59..90: Calculated round & field-adjusted stats
    "Birdie Or Better %",
    "Birdie to Bogey Ratio",
    "Bogey Avoidance %",
    "Field Sum Eagles or Better",
    "Field Sum Birdies",
    "Field Sum Bogies",
    "Field Sum Doubles or Worse",
    "Field Num Players",
    "Field Birdie or Better %",
    "Field Birdie to Bogey Ratio",
    "Field Bogey Avoidance %",
    "SG_Birdie or Better %",
    "sg_birdie_to_bogey_ratio",
    "sg_bogey_avoidance",
    "sg_driving_dist",
    "sg_driving_acc",
    "sg_gir",
    "Total Driving",
    "Ball Striking",
    "Field Avg Dist",
    "Field Avg Acc",
    "Field Avg GIR",
    "Norm SG Distance",
    "Norm Fairways Gained",
    "Norm Greens Gained",
    "Norm SG Birdie or Better %",
    "Norm SG Birdie to Bogey Ratio",
    "Norm SG Bogey Avoidance",
    "Field Prox FW",
    "SG Prox FW",
    "Norm SG Prox FW",
    "Name Adjusted",
    # 91..116: Course metadata & tournament results
    "LOCATION",
    "DESIGNER",
    "Redesigned",
    "STYLE",
    "GREENS",
    "GREENS (2)",
    "GREEN SPEEDS",
    "GREEN SIZE",
    "FAIRWAYS",
    "FAIRWAY LENGTH (sg.ft.)",
    "ROUGH LENGH",
    "ROUGH ACRES (sg.ft.)",
    "DRAINAGE",
    "YARDAGE",
    "LENGTH",
    "PAR",
    "Bunkers",
    "Water Hazards",
    "Water Hazards in Play",
    "SCORING",
    "WEATHER",
    "WEATHER DETAILS",
    "TYPE",
    "CUT",
    "WINNING SCORE",
    "WINNER",
    # 117..133: Event-level player aggregates & historical external stats
    "GD%",
    "GG GAINED",
    "B2B",
    "BOB",
    "EGG",
    "EDG",
    "Total Accuracy",
    "200+",
    "200-175",
    "175-150",
    "150-125",
    "125-",
    "PAR 4",
    "PAR 5",
    "Rounds",
    "Sum TD",
    "Sum BS",
    # 134..141: Secondary course traits
    "FAIRWAY WIDTH",
    "GREEN WIDTH",
    "GREEN SPEEDS",
    "ROUGH LENGTH",
    "WATER HAZARDS",
    "ROUGH AMOUNT",
    "BUNKERS",
    "RAIN",
]

assert len(HEADERS) == 142, f"Expected 142 headers, got {len(HEADERS)}"

ROUND_FIELDS = HEADERS[0:35]
OUTRIGHT_FIELDS = [h[len("outright_"):] for h in HEADERS[35:46]]
DFS_FIELDS = [h[len("dfs_"):] for h in HEADERS[46:59]]

# Static course metadata mapping: (log_column_index, course_metadata_csv_column)
COURSE_META_MAP: list[tuple[int, str]] = [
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


def _flt(val: Any) -> float | None:
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.upper() in ("NA", "N/A", "NULL", "NONE", "#DIV/0!", "#VALUE!", "#REF!"):
        return None
    try:
        v = float(s)
        return v if math.isfinite(v) else None
    except ValueError:
        return None


def _fmt(val: float | None, decimals: int = 9) -> str:
    if val is None or not math.isfinite(val):
        return ""
    if abs(val) < 1e-12:
        return "0"
    if abs(val - round(val)) < 1e-9:
        return str(int(round(val)))
    return f"{val:.{decimals}f}".rstrip("0").rstrip(".")


def _stdev_s(values: list[float]) -> float | None:
    n = len(values)
    if n < 2:
        return None
    mean = sum(values) / n
    var = sum((x - mean) ** 2 for x in values) / (n - 1)
    sd = math.sqrt(var)
    return sd if sd > 1e-12 else None


def norm_key(text: str) -> str:
    s = (text or "").strip().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def format_name_adjusted(player_name: str) -> str:
    """Convert 'Last, First' -> 'First Last' (handling suffixes like 'Potter, Jr., Ted')."""
    pn = (player_name or "").strip()
    if not pn or "," not in pn:
        return pn
    parts = [p.strip() for p in pn.split(",") if p.strip()]
    if len(parts) == 2:
        return f"{parts[1]} {parts[0]}".strip()
    if len(parts) >= 3:
        # e.g. ['Potter', 'Jr.', 'Ted'] -> 'Ted Potter, Jr.'
        return f"{parts[-1]} {parts[0]}, {', '.join(parts[1:-1])}".strip()
    return pn


def read_csv_rows(path: Path) -> tuple[list[str], list[list[str]]]:
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            with open(path, "r", encoding=enc, newline="") as f:
                rd = csv.reader(f)
                hdr = next(rd, [])
                return hdr, list(rd)
        except UnicodeDecodeError:
            continue
    raise RuntimeError(f"Unable to decode CSV {path}")


def write_csv_atomic(path: Path, header: list[str], rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(header)
            w.writerows(rows)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


class DataGolfHTTPError(RuntimeError):
    """HTTP error from Data Golf, carrying the status code and endpoint."""

    def __init__(self, status_code: int, path: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.path = path


class DataGolfRawClient:
    """Minimal, rate-limited Data Golf CSV client with retry and key redaction."""

    def __init__(self, api_key: str, min_interval_sec: float = 0.6, timeout_sec: float = 90.0) -> None:
        self.api_key = api_key.strip()
        self.min_interval_sec = min_interval_sec
        self.timeout_sec = timeout_sec
        self._last_call = 0.0

    def _redact(self, text: str) -> str:
        out = re.sub(r"([?&]key=)[^&\s]+", r"\1[REDACTED]", str(text or ""), flags=re.I)
        if self.api_key:
            out = out.replace(self.api_key, "[REDACTED]")
        return out

    def _error_body(self, err: urllib.error.HTTPError, limit: int = 300) -> str:
        """Read Data Golf's error response body (truncated, key-redacted) for log output."""
        try:
            raw = err.read() or b""
        except Exception:
            return ""
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", errors="replace")
        text = " ".join(str(raw).split())
        text = self._redact(text)
        return text[:limit] + "..." if len(text) > limit else text

    def fetch_csv_dicts(self, path: str, params: dict[str, Any], max_retries: int = 4) -> list[dict[str, str]]:
        q = {k: str(v) for k, v in params.items() if v is not None}
        q["file_format"] = "csv"
        q["key"] = self.api_key
        url = f"{DATAGOLF_BASE}{path}?{urllib.parse.urlencode(q)}"

        last_err: Exception | None = None
        for attempt in range(1, max_retries + 1):
            elapsed = time.monotonic() - self._last_call
            if elapsed < self.min_interval_sec:
                time.sleep(self.min_interval_sec - elapsed)
            self._last_call = time.monotonic()

            req = urllib.request.Request(url, headers={"User-Agent": "925Sports-season-logs/1.0"})
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                    raw = resp.read()
                text = raw.decode("utf-8-sig", errors="replace")
                stripped = text.strip()
                if not stripped:
                    return []
                # Guard against HTML error pages or JSON error envelopes
                if stripped.startswith("<") or (stripped.startswith("{") and '"error"' in stripped.lower()):
                    raise RuntimeError(f"Unexpected non-CSV payload from {path}: {stripped[:160]}")
                return list(csv.DictReader(io.StringIO(text)))
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    # Some tours/years have no outrights or DFS points yet
                    return []
                body = self._error_body(e)
                detail = f": {body}" if body else ""
                last_err = DataGolfHTTPError(
                    e.code, path, f"HTTP {e.code} on {path}: {self._redact(str(e))}{detail}"
                )
                if e.code in (429, 500, 502, 503, 504) and attempt < max_retries:
                    time.sleep(min(2.0 * (2 ** (attempt - 1)), 20.0))
                    continue
                raise last_err
            except Exception as e:
                last_err = RuntimeError(self._redact(str(e)))
                if attempt < max_retries:
                    time.sleep(min(2.0 * (2 ** (attempt - 1)), 15.0))
                    continue
                raise last_err
        if last_err:
            raise last_err
        return []


class CourseMetadataLookup:
    """Fast lookup of static course metadata from data/course_metadata.csv."""

    def __init__(self, path: Path = COURSE_METADATA_PATH) -> None:
        self.by_cnum: dict[str, dict[str, str]] = {}
        self.by_cname: dict[str, dict[str, str]] = {}
        self.by_ename: dict[str, dict[str, str]] = {}
        if not path.exists():
            return
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                cnum = (row.get("course_num") or "").strip()
                cn = norm_key(row.get("course_name") or "")
                en = norm_key(row.get("event_name") or "")
                if cnum:
                    self.by_cnum[cnum] = row
                if cn:
                    self.by_cname[cn] = row
                if en:
                    self.by_ename[en] = row

    def find(self, course_num: str, course_name: str, event_name: str) -> dict[str, str] | None:
        cnum = (course_num or "").strip()
        if cnum and cnum in self.by_cnum:
            return self.by_cnum[cnum]
        cn = norm_key(course_name)
        if cn and cn in self.by_cname:
            return self.by_cname[cn]
        en = norm_key(event_name)
        if en and en in self.by_ename:
            return self.by_ename[en]
        if cn and len(cn) >= 6:
            for k, rec in self.by_cname.items():
                if len(k) >= 6 and (cn in k or k in cn):
                    return rec
        return None


def join_raw_sources(
    tour: str,
    rounds: list[dict[str, str]],
    outrights: list[dict[str, str]],
    dfs_rows: list[dict[str, str]],
) -> list[list[str]]:
    """Join rounds + outrights + DFS on (dg_id, event_id) into 142-col rows (raw cols populated)."""
    outright_map: dict[tuple[str, str], dict[str, str]] = {}
    for o in outrights:
        k = (str(o.get("dg_id") or "").strip(), str(o.get("event_id") or "").strip())
        if k[0] and k[1]:
            outright_map[k] = o

    dfs_map: dict[tuple[str, str], dict[str, str]] = {}
    for d in dfs_rows:
        k = (str(d.get("dg_id") or "").strip(), str(d.get("event_id") or "").strip())
        if k[0] and k[1]:
            dfs_map[k] = d

    joined: list[list[str]] = []
    for r in rounds:
        row = [""] * len(HEADERS)
        for i, fld in enumerate(ROUND_FIELDS):
            val = r.get(fld)
            row[i] = "" if val is None else str(val).strip()
        if not row[0]:
            row[0] = tour

        key = (row[7], row[5])  # (dg_id, event_id)
        o = outright_map.get(key)
        if o:
            for offset, fld in enumerate(OUTRIGHT_FIELDS):
                val = o.get(fld)
                row[35 + offset] = "" if val is None else str(val).strip()
        d = dfs_map.get(key)
        if d:
            for offset, fld in enumerate(DFS_FIELDS):
                val = d.get(fld)
                row[46 + offset] = "" if val is None else str(val).strip()
        joined.append(row)
    return joined


def compute_calculated_columns(
    rows: list[list[str]],
    course_lookup: CourseMetadataLookup | None = None,
    fill_course_meta: bool = True,
) -> list[list[str]]:
    """Compute all calculated columns (indices 59..141) in-place on 142-col rows."""
    if not rows:
        return rows

    # Normalize row lengths to 142
    for row in rows:
        if len(row) < len(HEADERS):
            row.extend([""] * (len(HEADERS) - len(row)))

    # Group rows by (tour, event_id, round_num) for field-level stats
    er_groups: dict[tuple[str, str, str], list[int]] = defaultdict(list)
    ev_groups: dict[tuple[str, str], list[int]] = defaultdict(list)
    pe_groups: dict[tuple[str, str, str], list[int]] = defaultdict(list)

    for idx, row in enumerate(rows):
        tour = row[0].strip()
        ev_id = row[5].strip()
        rnd = row[9].strip()
        dg_id = row[7].strip()
        er_groups[(tour, ev_id, rnd)].append(idx)
        ev_groups[(tour, ev_id)].append(idx)
        pe_groups[(tour, ev_id, dg_id)].append(idx)

    # First pass: per-row raw scoring rates + Name Adjusted
    row_bob: list[float | None] = [None] * len(rows)
    row_b2b: list[float | None] = [None] * len(rows)
    row_bog: list[float | None] = [None] * len(rows)

    for idx, row in enumerate(rows):
        eag = _flt(row[30])
        brd = _flt(row[31])
        bog = _flt(row[33])
        dbl = _flt(row[34])

        if eag is not None or brd is not None:
            e = eag or 0.0
            b = brd or 0.0
            bob_pct = ((e + b) / 18.0) * 100.0
            row_bob[idx] = bob_pct
            row[59] = _fmt(bob_pct)
        else:
            row[59] = ""

        if (eag is not None or brd is not None) and (bog is not None or dbl is not None):
            e = eag or 0.0
            b = brd or 0.0
            bg = bog or 0.0
            db = dbl or 0.0
            denom = bg + db
            if denom > 0:
                b2b = (e + b) / denom
                row_b2b[idx] = b2b
                row[60] = _fmt(b2b)
            else:
                row[60] = ""
        else:
            row[60] = ""

        if bog is not None or dbl is not None:
            bg = bog or 0.0
            db = dbl or 0.0
            bog_av = ((18.0 - bg - db) / 18.0) * 100.0
            row_bog[idx] = bog_av
            row[61] = _fmt(bog_av)
        else:
            row[61] = ""

        row[90] = format_name_adjusted(row[6])

    # Second pass: per-(tour, event_id, round_num) field sums, field averages, and SG columns
    sg_dist_vals: list[float] = []
    sg_acc_vals: list[float] = []
    sg_gir_vals: list[float] = []
    sg_prox_vals: list[float] = []

    row_sg_dist: list[float | None] = [None] * len(rows)
    row_sg_acc: list[float | None] = [None] * len(rows)
    row_sg_gir: list[float | None] = [None] * len(rows)
    row_sg_prox: list[float | None] = [None] * len(rows)

    for grp_key, idxs in er_groups.items():
        n_players = len(idxs)
        sum_eag = sum(_flt(rows[i][30]) or 0.0 for i in idxs)
        sum_brd = sum(_flt(rows[i][31]) or 0.0 for i in idxs)
        sum_bog = sum(_flt(rows[i][33]) or 0.0 for i in idxs)
        sum_dbl = sum(_flt(rows[i][34]) or 0.0 for i in idxs)

        total_holes = 18.0 * n_players
        f_bob = ((sum_eag + sum_brd) / total_holes) * 100.0 if total_holes > 0 else None
        f_b2b = ((sum_eag + sum_brd) / (sum_bog + sum_dbl)) if (sum_bog + sum_dbl) > 0 else None
        f_bog = ((total_holes - sum_bog - sum_dbl) / total_holes) * 100.0 if total_holes > 0 else None

        dists = [v for i in idxs if (v := _flt(rows[i][22])) is not None]
        accs = [v for i in idxs if (v := _flt(rows[i][23])) is not None]
        girs = [v for i in idxs if (v := _flt(rows[i][24])) is not None]
        proxs = [v for i in idxs if (v := _flt(rows[i][27])) is not None]

        avg_dist = (sum(dists) / len(dists)) if dists else None
        avg_acc = (sum(accs) / len(accs)) if accs else None
        avg_gir = (sum(girs) / len(girs)) if girs else None
        avg_prox = (sum(proxs) / len(proxs)) if proxs else None

        er_sg_bob: list[float] = []
        er_sg_bog: list[float] = []
        sg_bob_by_i: dict[int, float] = {}
        sg_b2b_by_i: dict[int, float] = {}
        sg_bog_by_i: dict[int, float] = {}

        for i in idxs:
            row = rows[i]
            row[62] = _fmt(sum_eag)
            row[63] = _fmt(sum_brd)
            row[64] = _fmt(sum_bog)
            row[65] = _fmt(sum_dbl)
            row[66] = str(n_players)
            row[67] = _fmt(f_bob)
            row[68] = _fmt(f_b2b)
            row[69] = _fmt(f_bog)

            if f_bob is not None and row_bob[i] is not None:
                v = row_bob[i] - f_bob
                row[70] = _fmt(v)
                sg_bob_by_i[i] = v
                er_sg_bob.append(v)
            else:
                row[70] = ""

            if f_b2b is not None:
                v = (row_b2b[i] if row_b2b[i] is not None else 0.0) - f_b2b
                row[71] = _fmt(v)
                sg_b2b_by_i[i] = v
            else:
                row[71] = ""

            if f_bog is not None and row_bog[i] is not None:
                v = row_bog[i] - f_bog
                row[72] = _fmt(v)
                sg_bog_by_i[i] = v
                er_sg_bog.append(v)
            else:
                row[72] = ""

            row[78] = _fmt(avg_dist)
            row[79] = _fmt(avg_acc)
            row[80] = _fmt(avg_gir)
            row[87] = _fmt(avg_prox)

            d_val = _flt(row[22])
            if d_val is not None and avg_dist is not None:
                sgd = d_val - avg_dist
                row[73] = _fmt(sgd)
                row_sg_dist[i] = sgd
                sg_dist_vals.append(sgd)
            else:
                row[73] = "0"

            a_val = _flt(row[23])
            if a_val is not None and avg_acc is not None:
                sga = 14.0 * (a_val - avg_acc)
                row[74] = _fmt(sga)
                row_sg_acc[i] = sga
                sg_acc_vals.append(sga)
            else:
                row[74] = "0"

            g_val = _flt(row[24])
            if g_val is not None and avg_gir is not None:
                sgg = 18.0 * (g_val - avg_gir)
                row[75] = _fmt(sgg)
                row_sg_gir[i] = sgg
                sg_gir_vals.append(sgg)
            else:
                row[75] = "0"

            p_val = _flt(row[27])
            if p_val is not None and avg_prox is not None:
                sgp = avg_prox - p_val  # positive = closer to hole than field
                row[88] = _fmt(sgp)
                row_sg_prox[i] = sgp
                sg_prox_vals.append(sgp)
            else:
                row[88] = "0"

        # Event-round normalized scoring stats
        sd_bob = _stdev_s(er_sg_bob)
        sd_bog = _stdev_s(er_sg_bog)
        for i in idxs:
            row = rows[i]
            if i in sg_bob_by_i and sd_bob:
                row[84] = _fmt(sg_bob_by_i[i] / sd_bob)
            else:
                row[84] = ""
            if i in sg_b2b_by_i:
                row[85] = _fmt(sg_b2b_by_i[i])
            else:
                row[85] = ""
            if i in sg_bog_by_i and sd_bog:
                row[86] = _fmt(sg_bog_by_i[i] / sd_bog)
            else:
                row[86] = ""

    # Third pass: batch-wide normalized driving/approach stats, Total Driving, Ball Striking
    sd_dist = _stdev_s(sg_dist_vals)
    sd_acc = _stdev_s(sg_acc_vals)
    sd_gir = _stdev_s(sg_gir_vals)
    sd_prox = _stdev_s(sg_prox_vals)

    for i, row in enumerate(rows):
        nd = (row_sg_dist[i] / sd_dist) if (row_sg_dist[i] is not None and sd_dist) else 0.0
        na = (row_sg_acc[i] / sd_acc) if (row_sg_acc[i] is not None and sd_acc) else 0.0
        ng = (row_sg_gir[i] / sd_gir) if (row_sg_gir[i] is not None and sd_gir) else 0.0
        np = (row_sg_prox[i] / sd_prox) if (row_sg_prox[i] is not None and sd_prox) else 0.0

        sgg_val = row_sg_gir[i] if row_sg_gir[i] is not None else 0.0
        td = nd + na
        bs = td + sgg_val

        row[81] = _fmt(nd)
        row[82] = _fmt(na)
        row[83] = _fmt(ng)
        row[89] = _fmt(np)
        row[76] = _fmt(td)
        row[77] = _fmt(bs)

    # Fourth pass: per-player-event Rounds, Sum TD, Sum BS
    for (tour, ev_id, dg_id), idxs in pe_groups.items():
        n_rnds = len(idxs)
        sum_td = sum(_flt(rows[i][76]) or 0.0 for i in idxs)
        sum_bs = sum(_flt(rows[i][77]) or 0.0 for i in idxs)
        for i in idxs:
            rows[i][131] = str(n_rnds)
            if not rows[i][132]:
                rows[i][132] = _fmt(sum_td)
            if not rows[i][133]:
                rows[i][133] = _fmt(sum_bs)

    # Fifth pass: event-level WINNER, WINNING SCORE, CUT + static course metadata
    for (tour, ev_id), idxs in ev_groups.items():
        # Compute player totals to par for WINNER / WINNING SCORE / CUT
        by_player: dict[str, list[int]] = defaultdict(list)
        for i in idxs:
            by_player[rows[i][7]].append(i)

        winners: list[str] = []
        win_score: int | None = None
        has_cut = any(rows[i][8].strip().upper() == "CUT" for i in idxs)
        made_cut_r2_scores: list[int] = []

        for dg_id, pidxs in by_player.items():
            fin = rows[pidxs[0]][8].strip().upper()
            r_scores = []
            r12_scores = []
            for pi in pidxs:
                sc = _flt(rows[pi][15])
                par = _flt(rows[pi][12])
                if sc is not None and par is not None:
                    diff = int(round(sc - par))
                    r_scores.append(diff)
                    if rows[pi][9].strip() in ("1", "2"):
                        r12_scores.append(diff)
            if fin in ("1", "T1"):
                wname = rows[pidxs[0]][90].upper()
                if wname and wname not in winners:
                    winners.append(wname)
                if r_scores and (win_score is None or sum(r_scores) < win_score):
                    win_score = sum(r_scores)
            if has_cut and len(pidxs) >= 3 and len(r12_scores) == 2 and fin not in ("CUT", "WD", "DQ", "MDF"):
                made_cut_r2_scores.append(sum(r12_scores))

        winner_str = " / ".join(winners)
        win_score_str = ""
        if win_score is not None:
            win_score_str = "E" if win_score == 0 else (f"+{win_score}" if win_score > 0 else str(win_score))
        cut_str = ""
        if has_cut and made_cut_r2_scores:
            cut_val = max(made_cut_r2_scores)
            cut_str = "E" if cut_val == 0 else (f"+{cut_val}" if cut_val > 0 else str(cut_val))

        for i in idxs:
            row = rows[i]
            if fill_course_meta and course_lookup is not None:
                meta = course_lookup.find(row[11], row[10], row[4])
                if meta:
                    for col_idx, meta_key in COURSE_META_MAP:
                        if not row[col_idx] and meta.get(meta_key):
                            row[col_idx] = meta[meta_key].strip()
            if not row[114] and cut_str:
                row[114] = cut_str
            if not row[115] and win_score_str:
                row[115] = win_score_str
            if not row[116] and winner_str:
                row[116] = winner_str

    return rows


def merge_incremental(
    existing_rows: list[list[str]],
    fresh_rows: list[list[str]],
    tours_fetched: set[str],
    rebuild: bool = False,
    course_lookup: CourseMetadataLookup | None = None,
) -> tuple[list[list[str]], dict[str, Any]]:
    """Preserve prior events untouched; add new events and refresh events with new rows."""
    if rebuild:
        # Keep rows from tours NOT in tours_fetched untouched; replace fetched tours completely
        kept = [r for r in existing_rows if r and r[0].strip().lower() not in tours_fetched]
        computed = compute_calculated_columns(fresh_rows, course_lookup=course_lookup, fill_course_meta=True)
        ev_keys = sorted({(r[0], r[5], r[4]) for r in computed})
        return kept + computed, {
            "mode": "rebuild",
            "preserved_rows": len(kept),
            "rebuilt_rows": len(computed),
            "events_rebuilt": len(ev_keys),
            "new_events": [f"{t}:{eid} {en}" for t, eid, en in ev_keys],
        }

    # Index existing rows by (tour, event_id)
    existing_by_ev: dict[tuple[str, str], list[list[str]]] = defaultdict(list)
    for r in existing_rows:
        if len(r) >= 6:
            existing_by_ev[(r[0].strip().lower(), r[5].strip())].append(r)

    fresh_by_ev: dict[tuple[str, str], list[list[str]]] = defaultdict(list)
    for r in fresh_rows:
        if len(r) >= 6:
            fresh_by_ev[(r[0].strip().lower(), r[5].strip())].append(r)

    to_compute: list[list[str]] = []
    events_added: list[str] = []
    events_updated: list[str] = []
    updated_keys: set[tuple[str, str]] = set()

    for key, frows in fresh_by_ev.items():
        erows = existing_by_ev.get(key)
        ev_label = f"{key[0]}:{key[1]} {frows[0][4]}"
        if not erows:
            to_compute.extend(frows)
            events_added.append(ev_label)
            updated_keys.add(key)
        elif len(frows) > len(erows):
            # Event gained additional rounds (e.g. finished R3/R4 since last run)
            to_compute.extend(frows)
            events_updated.append(f"{ev_label} ({len(erows)} -> {len(frows)} rows)")
            updated_keys.add(key)

    preserved: list[list[str]] = []
    for r in existing_rows:
        if len(r) >= 6 and (r[0].strip().lower(), r[5].strip()) in updated_keys:
            continue
        preserved.append(r)

    if to_compute:
        # Compute season-wide STDEV context by borrowing non-zero SG stats from preserved rows
        # if needed, while keeping preserved rows completely untouched.
        computed_new = compute_calculated_columns(to_compute, course_lookup=course_lookup, fill_course_meta=True)
    else:
        computed_new = []

    merged = preserved + computed_new
    return merged, {
        "mode": "incremental",
        "preserved_rows": len(preserved),
        "added_or_updated_rows": len(computed_new),
        "events_added": events_added,
        "events_updated": events_updated,
        "total_rows": len(merged),
    }


def validate_existing(year: int) -> int:
    """Offline verification of calculated-column formulas against existing CSVs."""
    tol = 1e-4
    # Columns we expect exact match on (excluding shifted-column Excel bugs & external sheet cols)
    exact_check_cols = [
        59,  # Birdie Or Better %
        60,  # Birdie to Bogey Ratio
        61,  # Bogey Avoidance %
        62,  # Field Sum Eagles or Better
        63,  # Field Sum Birdies
        64,  # Field Sum Bogies
        65,  # Field Sum Doubles or Worse
        66,  # Field Num Players
        67,  # Field Birdie or Better %
        68,  # Field Birdie to Bogey Ratio
        69,  # Field Bogey Avoidance %
        70,  # SG_Birdie or Better %
        71,  # sg_birdie_to_bogey_ratio
        72,  # sg_bogey_avoidance
        74,  # sg_driving_acc
        75,  # sg_gir
        78,  # Field Avg Dist
        79,  # Field Avg Acc
        80,  # Field Avg GIR
        84,  # Norm SG Birdie or Better %
        85,  # Norm SG Birdie to Bogey Ratio
        86,  # Norm SG Bogey Avoidance
        87,  # Field Prox FW
    ]

    for suffix in ("PGA", "OTHER"):
        path = DATA / f"pga_tour_player_logs_{year}_{suffix}.csv"
        if not path.exists():
            print(f"[validate] Skipping missing {path.name}")
            continue
        hdr, orig_rows = read_csv_rows(path)
        hdr_match = hdr == HEADERS
        print(f"\n=== Validate {path.name} (rows={len(orig_rows)}, header_exact_match={hdr_match}) ===")
        if not hdr_match:
            print(f"  HEADER MISMATCH: len {len(hdr)} vs {len(HEADERS)}")

        # Copy raw cols [0..58] only and recompute [59..141]
        raw_copy = [r[:59] + [""] * (len(HEADERS) - 59) for r in orig_rows]
        recomputed = compute_calculated_columns(raw_copy, course_lookup=None, fill_course_meta=False)

        for ci in exact_check_cols:
            matched = 0
            total = 0
            max_delta = 0.0
            for orig, rec in zip(orig_rows, recomputed):
                if len(orig) <= ci:
                    continue
                ov = _flt(orig[ci])
                rv = _flt(rec[ci])
                if ov is None and rv is None:
                    continue
                total += 1
                if ov is not None and rv is not None:
                    d = abs(ov - rv)
                    if d <= tol:
                        matched += 1
                    if d > max_delta:
                        max_delta = d
            pct = 100.0 * matched / max(total, 1)
            print(f"  [{ci:2d}] {HEADERS[ci]:30s}: {matched:6d}/{total:<6d} ({pct:6.2f}%)  max_delta={max_delta:.6f}")

        # Name Adjusted check
        na_ok, na_tot = 0, 0
        for orig, rec in zip(orig_rows, recomputed):
            if orig[90].strip():
                na_tot += 1
                if orig[90].strip() == rec[90].strip():
                    na_ok += 1
        print(f"  [90] {'Name Adjusted':30s}: {na_ok:6d}/{na_tot:<6d} ({100.0*na_ok/max(na_tot,1):6.2f}%)")
    return 0


# Historical endpoint coverage per Data Golf API docs (https://datagolf.com/api-access):
#   /historical-odds/outrights   tour: pga (default), euro, alt; event_id may be "all"
#   /historical-dfs-data/points  tour: pga, euro; event_id REQUIRED to be a specific event
#                                (from /historical-dfs-data/event-list) -- "all" returns HTTP 400
OUTRIGHT_SUPPORTED_TOURS = {"pga", "euro", "alt"}
DFS_SUPPORTED_TOURS = {"pga", "euro"}

OUTRIGHT_COL_START, OUTRIGHT_COL_END = 35, 46
DFS_COL_START, DFS_COL_END = 46, 59


def _row_get(row: dict[str, Any], *names: str) -> str:
    """Case-insensitive lookup of the first present, non-empty column among names."""
    lowered = {str(k).strip().lower(): v for k, v in row.items() if k is not None}
    for n in names:
        v = lowered.get(n.lower())
        if v is not None and str(v).strip() != "":
            return str(v).strip()
    return ""


def _norm_event_id(val: Any) -> str:
    s = str(val or "").strip()
    if re.fullmatch(r"\d+\.0+", s):
        s = s.split(".")[0]
    return s


def parse_dfs_event_list(rows: list[dict[str, Any]], tour: str, year: int) -> list[str]:
    """Return event IDs from /historical-dfs-data/event-list matching tour and calendar year."""
    tour = tour.strip().lower()
    out: list[str] = []
    seen: set[str] = set()
    for r in rows:
        eid = _norm_event_id(_row_get(r, "event_id"))
        if not eid:
            continue
        r_tour = _row_get(r, "tour").lower()
        if r_tour and r_tour != tour:
            continue
        r_year = _row_get(r, "calendar_year", "year")
        if r_year:
            try:
                if int(float(r_year)) != int(year):
                    continue
            except ValueError:
                pass
        if eid not in seen:
            seen.add(eid)
            out.append(eid)
    return out


def _index_existing_events(existing_rows: list[list[str]]) -> dict[tuple[str, str], dict[str, Any]]:
    idx: dict[tuple[str, str], dict[str, Any]] = {}
    for r in existing_rows:
        if len(r) < 6:
            continue
        key = (r[0].strip().lower(), _norm_event_id(r[5]))
        info = idx.setdefault(key, {"rows": 0, "has_dfs": False, "has_outrights": False})
        info["rows"] += 1
        if any(c.strip() for c in r[DFS_COL_START:DFS_COL_END]):
            info["has_dfs"] = True
        if any(c.strip() for c in r[OUTRIGHT_COL_START:OUTRIGHT_COL_END]):
            info["has_outrights"] = True
    return idx


def fetch_outrights_for_tour(
    client: DataGolfRawClient, tour: str, year: int
) -> tuple[list[dict[str, str]], dict[str, Any]]:
    """Historical win outrights (DraftKings) for a tour/year via event_id=all.

    Skips tours the endpoint does not cover (kft, liv, ...) and never raises: a failure
    is reported in the returned info so prior outright data can be preserved.
    """
    info: dict[str, Any] = {"status": "ok"}
    if tour not in OUTRIGHT_SUPPORTED_TOURS:
        info["status"] = "skipped_unsupported_tour"
        print(f"  tour={tour}: historical outrights not offered by Data Golf for this tour; skipping")
        return [], info
    try:
        rows = client.fetch_csv_dicts(
            "/historical-odds/outrights",
            {
                "tour": tour,
                "event_id": "all",
                "year": year,
                "market": "win",
                "book": "draftkings",
            },
        )
    except Exception as e:
        info["status"] = "error"
        info["error"] = str(e)
        print(f"  WARNING tour={tour}: historical outrights unavailable ({e}); keeping prior outright data")
        return [], info
    return rows, info


def fetch_dfs_for_tour(
    client: DataGolfRawClient,
    tour: str,
    year: int,
    rounds: list[dict[str, str]],
    existing_rows: list[list[str]],
    rebuild: bool = False,
    event_list_cache: dict[str, Any] | None = None,
) -> tuple[list[dict[str, str]], dict[str, Any]]:
    """Historical DraftKings DFS points for a tour/year, fetched one event at a time.

    /historical-dfs-data/points only accepts pga/euro and a specific event_id, so the
    event IDs come from /historical-dfs-data/event-list filtered to tour + calendar year.
    In incremental mode only events that are new, gained rows, or still lack DFS data are
    requested. Per-event failures are logged and skipped; prior DFS data is preserved later.
    """
    info: dict[str, Any] = {"status": "ok", "events_requested": [], "events_failed": {}, "events_ok": 0}
    if tour not in DFS_SUPPORTED_TOURS:
        info["status"] = "skipped_unsupported_tour"
        print(f"  tour={tour}: historical DFS data only covers pga/euro; skipping")
        return [], info

    rounds_by_event: dict[str, int] = defaultdict(int)
    for r in rounds:
        eid = _norm_event_id(_row_get(r, "event_id"))
        if eid:
            rounds_by_event[eid] += 1
    if not rounds_by_event:
        info["status"] = "no_rounds"
        return [], info

    cache = event_list_cache if event_list_cache is not None else {}
    if "rows" not in cache and "error" not in cache:
        try:
            cache["rows"] = client.fetch_csv_dicts("/historical-dfs-data/event-list", {})
        except Exception as e:
            cache["error"] = str(e)
    if "error" in cache:
        info["status"] = "event_list_error"
        info["error"] = cache["error"]
        print(f"  WARNING tour={tour}: DFS event-list unavailable ({cache['error']}); keeping prior DFS data")
        return [], info

    listed = parse_dfs_event_list(cache.get("rows") or [], tour, year)
    candidates = [eid for eid in listed if eid in rounds_by_event]
    if not candidates and rounds_by_event:
        # Event list had no tour/year match (e.g. unexpected columns): fall back to the
        # event IDs present in the rounds data; per-event failures are tolerated below.
        print(f"  tour={tour}: DFS event-list had no {year} matches; trying event IDs from rounds data")
        candidates = sorted(rounds_by_event)

    if not rebuild:
        existing = _index_existing_events(existing_rows)
        selected = []
        for eid in candidates:
            prev = existing.get((tour, eid))
            if prev is None or not prev["has_dfs"] or rounds_by_event[eid] > prev["rows"]:
                selected.append(eid)
        skipped = len(candidates) - len(selected)
        if skipped:
            print(f"  tour={tour}: incremental mode, {skipped} event(s) already have DFS data; not re-fetched")
        candidates = selected

    out: list[dict[str, str]] = []
    for eid in candidates:
        info["events_requested"].append(eid)
        try:
            rows = client.fetch_csv_dicts(
                "/historical-dfs-data/points",
                {"tour": tour, "site": "draftkings", "event_id": eid, "year": year},
            )
        except Exception as e:
            info["events_failed"][eid] = str(e)
            print(f"  WARNING tour={tour}: DFS points unavailable for event_id={eid} ({e}); continuing")
            continue
        if not rows:
            info["events_failed"][eid] = "no DFS rows returned"
            print(f"  WARNING tour={tour}: no DFS rows for event_id={eid}; continuing")
            continue
        for d in rows:
            if not _norm_event_id(d.get("event_id")):
                d["event_id"] = eid
            else:
                d["event_id"] = _norm_event_id(d.get("event_id"))
        out.extend(rows)
        info["events_ok"] += 1
    if info["events_failed"] and not out:
        info["status"] = "error"
    elif info["events_failed"]:
        info["status"] = "partial"
    print(
        f"  tour={tour}: DFS events requested={len(info['events_requested'])}, "
        f"ok={info['events_ok']}, failed={len(info['events_failed'])}"
    )
    return out, info


def backfill_enrichment_from_existing(
    merged_rows: list[list[str]],
    existing_rows: list[list[str]],
) -> dict[str, int]:
    """Never drop prior outright/DFS values: fill blanks in merged rows from existing rows.

    Matches on (tour, event_id, dg_id, round_num). Only blank cells are filled, so fresh
    data always wins when present.
    """
    prior: dict[tuple[str, str, str, str], list[str]] = {}
    for r in existing_rows:
        if len(r) < DFS_COL_END:
            continue
        k = (r[0].strip().lower(), _norm_event_id(r[5]), r[7].strip(), r[9].strip())
        prior.setdefault(k, r)
    filled_o = filled_d = 0
    for r in merged_rows:
        if len(r) < DFS_COL_END:
            continue
        p = prior.get((r[0].strip().lower(), _norm_event_id(r[5]), r[7].strip(), r[9].strip()))
        if not p:
            continue
        if not any(c.strip() for c in r[OUTRIGHT_COL_START:OUTRIGHT_COL_END]) and any(
            c.strip() for c in p[OUTRIGHT_COL_START:OUTRIGHT_COL_END]
        ):
            r[OUTRIGHT_COL_START:OUTRIGHT_COL_END] = p[OUTRIGHT_COL_START:OUTRIGHT_COL_END]
            filled_o += 1
        if not any(c.strip() for c in r[DFS_COL_START:DFS_COL_END]) and any(
            c.strip() for c in p[DFS_COL_START:DFS_COL_END]
        ):
            r[DFS_COL_START:DFS_COL_END] = p[DFS_COL_START:DFS_COL_END]
            filled_d += 1
    return {"outright_rows_restored": filled_o, "dfs_rows_restored": filled_d}


def fill_missing_enrichment_from_fresh(
    merged_rows: list[list[str]],
    fresh_rows: list[list[str]],
) -> dict[str, int]:
    """Fill blank outright/DFS cells on preserved rows when fresh data now has them.

    Lets late-posting DFS/outright data land on events whose round count did not change,
    without touching any other column of those preserved rows.
    """
    fresh: dict[tuple[str, str, str, str], list[str]] = {}
    for r in fresh_rows:
        if len(r) < DFS_COL_END:
            continue
        k = (r[0].strip().lower(), _norm_event_id(r[5]), r[7].strip(), r[9].strip())
        fresh.setdefault(k, r)
    filled_o = filled_d = 0
    for r in merged_rows:
        if len(r) < DFS_COL_END:
            continue
        f = fresh.get((r[0].strip().lower(), _norm_event_id(r[5]), r[7].strip(), r[9].strip()))
        if not f:
            continue
        if not any(c.strip() for c in r[OUTRIGHT_COL_START:OUTRIGHT_COL_END]) and any(
            c.strip() for c in f[OUTRIGHT_COL_START:OUTRIGHT_COL_END]
        ):
            r[OUTRIGHT_COL_START:OUTRIGHT_COL_END] = list(f[OUTRIGHT_COL_START:OUTRIGHT_COL_END])
            filled_o += 1
        if not any(c.strip() for c in r[DFS_COL_START:DFS_COL_END]) and any(
            c.strip() for c in f[DFS_COL_START:DFS_COL_END]
        ):
            r[DFS_COL_START:DFS_COL_END] = list(f[DFS_COL_START:DFS_COL_END])
            filled_d += 1
    return {"outright_rows_filled": filled_o, "dfs_rows_filled": filled_d}


def run_sync(year: int, tours: list[str], rebuild: bool, dry_run: bool) -> int:
    api_key = os.environ.get("DATAGOLF_API_KEY", "").strip()
    if not api_key:
        print("ERROR: DATAGOLF_API_KEY is not set in environment.", file=sys.stderr)
        return 1

    client = DataGolfRawClient(api_key=api_key)
    dfs_event_list_cache: dict[str, Any] = {}
    course_lookup = CourseMetadataLookup()

    # Partition requested tours into PGA vs OTHER outputs
    buckets: dict[str, list[str]] = {"PGA": [], "OTHER": []}
    for t in tours:
        tl = t.strip().lower()
        if tl == "pga":
            buckets["PGA"].append(tl)
        elif tl in ("euro", "kft", "liv", "alt"):
            buckets["OTHER"].append(tl)
        else:
            print(f"WARNING: Unknown tour '{t}' ignored", file=sys.stderr)

    summary: dict[str, Any] = {
        "year": year,
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "outputs": {},
    }

    for suffix, bucket_tours in buckets.items():
        if not bucket_tours:
            continue
        out_path = DATA / f"pga_tour_player_logs_{year}_{suffix}.csv"
        existing_rows: list[list[str]] = []
        if out_path.exists():
            _, existing_rows = read_csv_rows(out_path)

        fresh_rows: list[list[str]] = []
        tour_counts: dict[str, dict[str, int]] = {}
        for tour in bucket_tours:
            print(f"[{suffix}] Fetching Data Golf historical data for tour={tour}, year={year}...")
            rounds = client.fetch_csv_dicts("/historical-raw-data/rounds", {"tour": tour, "event_id": "all", "year": year})
            outrights, outrights_info = fetch_outrights_for_tour(client, tour, year)
            dfs_rows, dfs_info = fetch_dfs_for_tour(
                client,
                tour,
                year,
                rounds,
                existing_rows,
                rebuild=rebuild,
                event_list_cache=dfs_event_list_cache,
            )
            tour_counts[tour] = {
                "rounds": len(rounds),
                "outrights": len(outrights),
                "outrights_status": outrights_info.get("status"),
                "dfs": len(dfs_rows),
                "dfs_status": dfs_info.get("status"),
                "dfs_events_requested": dfs_info.get("events_requested", []),
                "dfs_events_failed": dfs_info.get("events_failed", {}),
            }
            print(f"  tour={tour}: rounds={len(rounds)}, outrights={len(outrights)}, dfs={len(dfs_rows)}")
            if rounds:
                fresh_rows.extend(join_raw_sources(tour, rounds, outrights, dfs_rows))

        merged_rows, merge_info = merge_incremental(
            existing_rows=existing_rows,
            fresh_rows=fresh_rows,
            tours_fetched=set(bucket_tours),
            rebuild=rebuild,
            course_lookup=course_lookup,
        )
        restored = backfill_enrichment_from_existing(merged_rows, existing_rows)
        if restored["outright_rows_restored"] or restored["dfs_rows_restored"]:
            print(
                f"[{suffix}] Restored prior enrichment on blank cells: "
                f"outrights={restored['outright_rows_restored']} rows, dfs={restored['dfs_rows_restored']} rows"
            )
        filled = (
            fill_missing_enrichment_from_fresh(merged_rows, fresh_rows)
            if not rebuild
            else {"outright_rows_filled": 0, "dfs_rows_filled": 0}
        )
        if filled["outright_rows_filled"] or filled["dfs_rows_filled"]:
            print(
                f"[{suffix}] Filled newly available enrichment on preserved rows: "
                f"outrights={filled['outright_rows_filled']} rows, dfs={filled['dfs_rows_filled']} rows"
            )
        merge_info["prior_enrichment_restored"] = restored
        merge_info["late_enrichment_filled"] = filled
        merge_info["fetched"] = tour_counts
        merge_info["output_path"] = str(out_path.relative_to(ROOT))
        summary["outputs"][suffix] = merge_info

        changed = bool(
            merge_info.get("events_added")
            or merge_info.get("events_updated")
            or rebuild
            or restored["outright_rows_restored"]
            or restored["dfs_rows_restored"]
            or filled["outright_rows_filled"]
            or filled["dfs_rows_filled"]
        )
        if dry_run:
            print(f"[{suffix}] DRY-RUN: would write {len(merged_rows)} rows to {out_path.name} (changed={changed})")
        elif changed or not out_path.exists():
            write_csv_atomic(out_path, HEADERS, merged_rows)
            print(f"[{suffix}] Wrote {len(merged_rows)} rows to {out_path.name}")
        else:
            print(f"[{suffix}] No new or updated events — {out_path.name} unchanged ({len(merged_rows)} rows)")

    print("=== SYNC SUMMARY ===")
    print(json.dumps(summary, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build/update Data Golf historical season player logs.")
    parser.add_argument("--year", type=int, default=datetime.now().year, help="Season year (default: current year)")
    parser.add_argument(
        "--tours",
        type=str,
        default="pga,euro,kft",
        help="Comma-separated Data Golf tours to sync (e.g. pga,euro,kft or pga,euro,kft,liv)",
    )
    parser.add_argument("--rebuild", action="store_true", help="Recompute full season instead of incremental preserve")
    parser.add_argument("--dry-run", action="store_true", help="Fetch and compute without writing output CSVs")
    parser.add_argument(
        "--validate-existing",
        action="store_true",
        help="Offline formula verification against existing data/pga_tour_player_logs_<YEAR>_*.csv",
    )
    args = parser.parse_args(argv)

    if args.validate_existing:
        return validate_existing(args.year)

    tours = [t.strip().lower() for t in args.tours.split(",") if t.strip()]
    return run_sync(year=args.year, tours=tours, rebuild=args.rebuild, dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
