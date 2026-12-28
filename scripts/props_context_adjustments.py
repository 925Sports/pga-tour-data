#!/usr/bin/env python3
"""Course-constraint specialist + day/wave weather adjustments for prop projections.

Called at the end of ``scripts/generate_props_specialist.py`` for each scope
(current / upcoming). Adds *additive* columns to ``data/props_specialist*.csv``
and an additive ``context`` block to ``data/props_specialist_baselines*.json``.
Existing columns / keys are never modified or removed.

Course specialist
-----------------
1. Active course constraints come from ``data/course_metadata.csv`` (fallback:
   the trait modes already detected from the round logs, then
   ``pre_tournament_preview.csv``). Constraints: greens surface, green speed,
   course style, fairway width, yardage bucket, par, scoring difficulty,
   rough length, location.
2. Every historical PGA round (``data/pga_tour_player_logs_*_PGA.csv``) is put
   on a common scale by subtracting that round's *field* average for the stat
   (removes course difficulty / weather / par from raw numbers).
3. For each golfer, stat and constraint: delta = mean(relative stat on rounds
   matching the constraint) - mean(relative stat on all of the golfer's rounds).
4. Bayesian shrinkage ``n / (n + k)`` (k = 30 rounds) and per-constraint caps;
   constraints are combined with fixed weights, shrunk again by the share of
   constraint weight actually observed, and capped per stat.

Weather (day + tee-time wave)
-----------------------------
1. ``data/weather.csv`` (Open-Meteo hourly) is parsed; the forecast must be for
   this event/course and overlap the event dates, otherwise the adjustment is
   neutral (off-season / stale forecast).
2. Each golfer's round + tee time / wave comes from ``dg_field.csv`` /
   ``upcoming_field.csv``. AM wave = 7-11 AM local, PM wave = noon-6 PM.
   Without tee times the full playing day (7 AM-6 PM) of the relevant round is
   used.
3. Scoring-environment delta from wind, gusts, rain and cold (calibrated so a
   calm day is ~0 and 20+ mph sustained wind is ~+0.8..+1.5 strokes, birdies
   ~-0.3..-0.6).
4. Golfer tough-conditions split: relative performance on historical rounds
   where the field scored over par (>= +0.4) or the week was logged BAD/WORST
   weather, vs the golfer's baseline; shrunk (k = 40) and blended in
   proportion to how tough the forecast is.
"""
from __future__ import annotations

import csv
import glob
import io
import json
import math
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"

STATS = ["birdies_plus", "strokes", "bogeys", "pars", "fw", "gir", "fantasy", "sg"]
# fw / gir adjustments are stored in HOLES (line units); pct -> holes factors
HOLES = {"fw": 14.0, "gir": 18.0}

SHRINK_K = 30.0
TOUGH_SHRINK_K = 40.0
MIN_BASE_ROUNDS = 8
MIN_MATCH_ROUNDS = 3

# Per-constraint cap on a single constraint's contribution (stat units; fw/gir in pct points)
CONSTRAINT_CAP = {
    "birdies_plus": 0.45, "strokes": 0.80, "bogeys": 0.45, "pars": 0.60,
    "fw": 4.0, "gir": 4.0, "fantasy": 4.0, "sg": 0.60,
}
# Cap on the combined course adjustment (fw/gir in holes)
COURSE_CAP = {
    "birdies_plus": 0.60, "strokes": 1.00, "bogeys": 0.60, "pars": 0.80,
    "fw": 0.60, "gir": 0.70, "fantasy": 5.0, "sg": 0.75,
}
WEATHER_CAP = {
    "birdies_plus": 0.90, "strokes": 2.00, "bogeys": 0.90, "pars": 1.00,
    "fw": 0.60, "gir": 1.20, "fantasy": 8.0, "sg": 0.60,
}
TOUGH_CAP = {
    "birdies_plus": 0.35, "strokes": 0.60, "bogeys": 0.35, "pars": 0.45,
    "fw": 0.35, "gir": 0.45, "fantasy": 3.0, "sg": 0.45,
}

CONSTRAINT_WEIGHTS = {
    "greens": 1.0,
    "green_speed": 0.7,
    "style": 0.9,
    "fairway_width": 0.8,
    "yardage": 0.8,
    "par": 0.4,
    "scoring": 0.7,
    "rough": 0.5,
    "location": 0.4,
}

NEUTRAL_STATUS = "neutral / no live forecast"


# ───────────────────────────── helpers ─────────────────────────────
def name_key(n) -> str:
    s = str(n or "").strip().lower()
    if "," in s:
        parts = [p.strip() for p in s.split(",") if p.strip()]
        if len(parts) == 2:
            s = parts[1] + " " + parts[0]
    s = s.replace(".", " ")
    s = re.sub(r"\b(jr|sr|ii|iii|iv)\b", " ", s)
    return re.sub(r"[^a-z0-9]", "", s)


def _norm(s) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()


def _clean(v) -> str:
    if v is None:
        return ""
    try:
        if isinstance(v, float) and math.isnan(v):
            return ""
    except Exception:
        pass
    s = str(v).strip()
    if s.lower() in {"", "nan", "none", "na", "n/a", "null", "false"}:
        return ""
    return s


def _num(v):
    try:
        f = float(str(v).replace(",", "").strip())
        return f if math.isfinite(f) else None
    except Exception:
        return None


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


def _title(s: str) -> str:
    return " ".join(w.capitalize() for w in str(s).split())


_STOP = {"the", "golf", "club", "course", "country", "gc", "cc", "at", "and", "presented", "by",
         "championship", "open", "invitational", "classic", "pga", "tour", "in", "of", "resort"}


def _tokens(s) -> set:
    return {t for t in _norm(s).split() if len(t) >= 4 and t not in _STOP}


def names_overlap(a, b) -> bool:
    ta, tb = _tokens(a), _tokens(b)
    if ta & tb:
        return True
    na, nb = _norm(a), _norm(b)
    return bool(na and nb and len(na) >= 5 and len(nb) >= 5 and (na in nb or nb in na))


# ───────────────────────────── course constraints ─────────────────────────────
def _yardage_bucket(y) -> str:
    y = _num(y)
    if y is None or y < 1000:
        return ""
    if y >= 7400:
        return "7400+"
    if y >= 7200:
        return "7200-7399"
    if y >= 7000:
        return "7000-7199"
    return "<7000"


def _green_speed_bucket(v) -> str:
    s = _clean(v).upper()
    if not s:
        return ""
    n = _num(s)
    if n is not None:
        if n >= 12.5:
            return "FAST"
        if n <= 11.0:
            return "SLOW"
        return "MEDIUM"
    if "FAST" in s:
        return "FAST"
    if "SLOW" in s:
        return "SLOW"
    if "MED" in s:
        return "MEDIUM"
    return ""


def _greens_surface(v) -> str:
    s = _clean(v).upper()
    if not s:
        return ""
    for g in ("BERMUDA", "BENT", "POA", "PASPALUM", "FESCUE", "ZOYSIA", "PENN", "KIKUYU", "PUA"):
        if g in s:
            return "POA" if g == "PUA" else g
    return s


def _style(v) -> str:
    s = _clean(v).upper()
    if not s:
        return ""
    if "LINK" in s:
        return "LINKS"
    if "SEASIDE" in s or "COAST" in s:
        return "SEASIDE"
    if "DESERT" in s:
        return "DESERT"
    if "PARKLAND" in s:
        return "PARKLAND"
    return s


def _simple_upper(v) -> str:
    return _clean(v).upper()


def _par(v) -> str:
    n = _num(v)
    return str(int(n)) if n is not None else ""


def _scoring(v) -> str:
    s = _clean(v).upper()
    if s.startswith("HARD"):
        return "HARD"
    if s.startswith("EASY"):
        return "EASY"
    if s.startswith("NORM"):
        return "NORMAL"
    return ""


CONSTRAINT_LABELS = {
    "greens": lambda v: f"{_title(v)} Greens",
    "green_speed": lambda v: {"FAST": "Fast Greens", "SLOW": "Slow Greens", "MEDIUM": "Medium-Speed Greens"}.get(v, v),
    "style": lambda v: {"LINKS": "Links", "SEASIDE": "Seaside/Coastal", "DESERT": "Desert", "PARKLAND": "Parkland"}.get(v, _title(v)),
    "fairway_width": lambda v: {"SMALL": "Narrow Fairways", "WIDE": "Wide Fairways", "NORMAL": "Normal-Width Fairways"}.get(v, _title(v)),
    "yardage": lambda v: {"7400+": "7,400+ yds", "7200-7399": "7,200-7,399 yds", "7000-7199": "7,000-7,199 yds", "<7000": "Under 7,000 yds"}.get(v, v),
    "par": lambda v: f"Par {v}",
    "scoring": lambda v: {"HARD": "Hard Scoring Setup", "EASY": "Easy Scoring Setup", "NORMAL": "Normal Scoring Setup"}.get(v, v),
    "rough": lambda v: f"{_title(v)} Rough",
    "location": lambda v: _title(v),
}


def _pick(row: dict, *cols) -> str:
    for c in cols:
        if c in row:
            v = _clean(row.get(c))
            if v:
                return v
    return ""


def constraints_from_row(row: dict) -> list:
    """Normalize a course attribute row (metadata / logs / preview) into constraints."""
    raw = {
        "greens": _greens_surface(_pick(row, "GREENS", "greens")),
        "green_speed": _green_speed_bucket(_pick(row, "GREEN SPEEDS_2", "GREEN SPEEDS.1", "green_speeds_2"))
        or _green_speed_bucket(_pick(row, "GREEN SPEEDS", "green_speeds")),
        "style": _style(_pick(row, "STYLE", "style")),
        "fairway_width": _simple_upper(_pick(row, "FAIRWAY WIDTH", "fairway_width")),
        "yardage": _yardage_bucket(_pick(row, "YARDAGE", "yardage")),
        "par": _par(_pick(row, "PAR", "par")),
        "scoring": _scoring(_pick(row, "SCORING", "scoring")),
        "rough": _simple_upper(_pick(row, "ROUGH LENGTH", "ROUGH LENGH", "rough_length")),
        "location": _simple_upper(_pick(row, "LOCATION", "location")),
    }
    if not raw["yardage"]:
        ln = _simple_upper(_pick(row, "LENGTH", "length"))
        raw["yardage"] = {"LONG": "7400+", "SHORT": "<7000", "NORMAL": "7000-7199"}.get(ln, "")
    out = []
    for key, val in raw.items():
        if not val:
            continue
        if key == "fairway_width" and val not in {"SMALL", "WIDE", "NORMAL"}:
            continue
        if key == "rough" and val not in {"THIN", "LIGHT", "SHORT", "NORMAL", "THICK", "HEAVY", "LONG", "DEEP"}:
            continue
        out.append({
            "key": key,
            "value": val,
            "label": CONSTRAINT_LABELS[key](val),
            "weight": CONSTRAINT_WEIGHTS[key],
        })
    return out


def _read_csv_rows(path: Path) -> list:
    if not path.exists():
        return []
    try:
        with open(path, newline="", encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))
    except Exception as e:
        print(f"[props-context] read failed {path.name}: {e}")
        return []


def _course_match_score(row_course: str, row_event: str, course: str, event: str) -> int:
    score = 0
    rc, cc = _norm(row_course), _norm(course)
    if rc and cc:
        if rc == cc:
            score += 6
        elif rc in cc or cc in rc:
            score += 4
        elif _tokens(rc) & _tokens(cc):
            score += 2
    re_, ev = _norm(row_event), _norm(event)
    if re_ and ev:
        if re_ == ev:
            score += 5
        elif _tokens(re_) and _tokens(re_) == _tokens(ev):
            score += 4
        elif len(_tokens(re_) & _tokens(ev)) >= 2:
            score += 1
    return score


def resolve_course_constraints(data_dir: Path, course: str, event: str, log_traits: dict | None = None) -> tuple:
    """Return (constraints, source)."""
    if not (course or event):
        return [], "none"
    best, best_score, best_filled = None, 0, -1
    for row in _read_csv_rows(data_dir / "course_metadata.csv"):
        sc = _course_match_score(row.get("course_name", ""), row.get("event_name", ""), course, event)
        if sc < 4:
            continue
        filled = len(constraints_from_row(row))
        if sc > best_score or (sc == best_score and filled > best_filled):
            best, best_score, best_filled = row, sc, filled
    if best is not None and best_filled > 0:
        return constraints_from_row(best), "course_metadata.csv"

    if log_traits:
        row = {}
        for k, t in log_traits.items():
            label = t.get("label") if isinstance(t, dict) else None
            val = t.get("value") if isinstance(t, dict) else t
            if label:
                row[label] = val
        cons = constraints_from_row(row)
        if cons:
            return cons, "round-log traits"

    best, best_score, best_filled = None, 0, -1
    for row in _read_csv_rows(data_dir / "pre_tournament_preview.csv"):
        sc = _course_match_score(row.get("COURSE NAME", ""), row.get("TOURNAMENT", ""), course, event)
        if sc < 4:
            continue
        filled = len(constraints_from_row(row))
        if sc > best_score or (sc == best_score and filled > best_filled):
            best, best_score, best_filled = row, sc, filled
    if best is not None and best_filled > 0:
        return constraints_from_row(best), "pre_tournament_preview.csv"
    return [], "none"


# ───────────────────────────── historical logs ─────────────────────────────
def load_history(data_dir: Path) -> pd.DataFrame:
    files = sorted(glob.glob(str(data_dir / "pga_tour_player_logs_*_PGA.csv")))
    frames = []
    for f in files:
        try:
            frames.append(pd.read_csv(f, low_memory=False))
        except Exception as e:
            print(f"[props-context] skip {f}: {e}")
    if not frames:
        p = data_dir / "field_player_logs.csv"
        if p.exists():
            frames.append(pd.read_csv(p, low_memory=False))
    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames, ignore_index=True, sort=False)
    return prepare_history(df)


def _col(df: pd.DataFrame, *names) -> pd.Series:
    for n in names:
        if n in df.columns:
            obj = df[n]
            if isinstance(obj, pd.DataFrame):
                obj = obj.bfill(axis=1).iloc[:, 0]
            return obj
    return pd.Series([pd.NA] * len(df), index=df.index)


def _numcol(df: pd.DataFrame, *names) -> pd.Series:
    return pd.to_numeric(_col(df, *names), errors="coerce")


def prepare_history(df: pd.DataFrame) -> pd.DataFrame:
    """Build per-round stats + field-relative stats + constraint values."""
    if df is None or df.empty:
        return pd.DataFrame()
    out = pd.DataFrame(index=df.index)
    out["player_key"] = _col(df, "player_name", "Name Adjusted", "name_adjusted").map(name_key)
    year = _numcol(df, "year", "season")
    ev = _col(df, "event_id").astype(str)
    comp = _col(df, "event_completed").astype(str)
    rnd = _numcol(df, "round_num").fillna(0).astype(int).astype(str)
    out["round_key"] = year.fillna(0).astype(int).astype(str) + "|" + ev + "|" + comp + "|" + rnd
    out["_sort"] = pd.to_datetime(comp, errors="coerce", format="mixed")
    serial = pd.to_numeric(comp, errors="coerce")
    ser_dt = pd.to_datetime(serial, unit="D", origin="1899-12-30", errors="coerce")
    out["_sort"] = out["_sort"].fillna(ser_dt)
    out["_rnd"] = _numcol(df, "round_num").fillna(0)

    par = _numcol(df, "course_par")
    score = _numcol(df, "round_score")
    birdies = _numcol(df, "birdies")
    eagles = _numcol(df, "eagles_or_better")
    bogeys = _numcol(df, "bogies", "bogeys")
    doubles = _numcol(df, "doubles_or_worse")
    out["strokes"] = score - par  # score to par
    bp = birdies.fillna(0) + eagles.fillna(0)
    out["birdies_plus"] = bp.where(~(birdies.isna() & eagles.isna()))
    bg = bogeys.fillna(0) + doubles.fillna(0)
    out["bogeys"] = bg.where(~(bogeys.isna() & doubles.isna()))
    out["pars"] = _numcol(df, "pars")
    for src, dst in (("driving_acc", "fw"), ("gir", "gir")):
        s = _numcol(df, src)
        frac = s.notna() & (s <= 1.5) & (s >= 0)
        s = s.where(~frac, s * 100.0)
        out[dst] = s
    out["fantasy"] = _numcol(df, "dfs_total_pts")
    out["sg"] = _numcol(df, "sg_total")

    g = out.groupby("round_key")
    for st in STATS:
        fm = g[st].transform("mean")
        out["rel_" + st] = out[st] - fm
    out["field_stp"] = g["strokes"].transform("mean")

    out["c_greens"] = _col(df, "GREENS").map(_greens_surface)
    gs2 = _col(df, "GREEN SPEEDS.1")
    gs1 = _col(df, "GREEN SPEEDS")
    out["c_green_speed"] = [
        _green_speed_bucket(b) or _green_speed_bucket(a) for a, b in zip(gs1.tolist(), gs2.tolist())
    ]
    out["c_style"] = _col(df, "STYLE").map(_style)
    out["c_fairway_width"] = _col(df, "FAIRWAY WIDTH").map(_simple_upper)
    yb = _col(df, "YARDAGE").map(_yardage_bucket)
    ln = _col(df, "LENGTH").map(_simple_upper).map({"LONG": "7400+", "SHORT": "<7000", "NORMAL": "7000-7199"}).fillna("")
    out["c_yardage"] = [a or b for a, b in zip(yb.tolist(), ln.tolist())]
    par_meta = _col(df, "PAR").map(_par)
    out["c_par"] = [a or b for a, b in zip(par_meta.tolist(), par.map(_par).tolist())]
    out["c_scoring"] = _col(df, "SCORING").map(_scoring)
    rl = _col(df, "ROUGH LENGTH")
    rl2 = _col(df, "ROUGH LENGH")
    out["c_rough"] = [(_simple_upper(a) or _simple_upper(b)) for a, b in zip(rl.tolist(), rl2.tolist())]
    out["c_location"] = _col(df, "LOCATION").map(_simple_upper)

    wx = _col(df, "WEATHER").map(_simple_upper)
    out["tough"] = (out["field_stp"] >= 0.4) | wx.isin(["BAD", "WORST"])
    out = out[out["player_key"] != ""]
    out = out.drop_duplicates(subset=["player_key", "round_key"], keep="last")
    out = out.sort_values(["player_key", "_sort", "_rnd"], na_position="first")
    return out.reset_index(drop=True)


def _shrink(n: float, k: float) -> float:
    return float(n) / (float(n) + float(k)) if n > 0 else 0.0


def course_specialist_for_player(p: pd.DataFrame, constraints: list) -> dict:
    """Shrunk, capped course-constraint adjustment for one golfer."""
    res = {"adj": {st: 0.0 for st in STATS}, "drivers": [], "n_base": int(len(p)) if p is not None else 0, "detail": {}}
    if p is None or p.empty or not constraints or len(p) < MIN_BASE_ROUNDS:
        return res
    base = {st: p["rel_" + st].mean() for st in STATS}
    total_w = 0.0
    acc = {st: 0.0 for st in STATS}
    driver_score: dict = {}
    for c in constraints:
        col = "c_" + c["key"]
        if col not in p.columns:
            continue
        m = p[col].astype(str) == str(c["value"])
        n = int(m.sum())
        if n < MIN_MATCH_ROUNDS:
            continue
        w = float(c["weight"])
        sh = _shrink(n, SHRINK_K)
        total_w += w
        cdet = {"n": n, "shrink": round(sh, 3)}
        strength = 0.0
        for st in STATS:
            b = base[st]
            mm = p.loc[m, "rel_" + st].mean()
            if pd.isna(b) or pd.isna(mm):
                cdet[st] = 0.0
                continue
            d = (float(mm) - float(b)) * sh
            cap = CONSTRAINT_CAP[st]
            d = _clamp(d, -cap, cap)
            if st in HOLES:
                d = d / 100.0 * HOLES[st]
            cdet[st] = round(d, 4)
            acc[st] += w * d
            strength += abs(d) / COURSE_CAP[st]
        res["detail"][c["label"]] = cdet
        driver_score[c["label"]] = w * strength / max(1, len(STATS))
    if total_w <= 0:
        return res
    coverage = total_w / sum(float(c["weight"]) for c in constraints)
    for st in STATS:
        v = (acc[st] / total_w) * (0.5 + 0.5 * coverage)
        res["adj"][st] = round(_clamp(v, -COURSE_CAP[st], COURSE_CAP[st]), 3)
    ranked = sorted(driver_score.items(), key=lambda kv: kv[1], reverse=True)
    drivers = [k for k, s in ranked if s > 0.01][:3]
    if not drivers:
        drivers = [c["label"] for c in constraints][:3]
    res["drivers"] = drivers
    return res


def tough_split_for_player(p: pd.DataFrame) -> dict:
    out = {st: 0.0 for st in STATS}
    if p is None or p.empty or len(p) < MIN_BASE_ROUNDS:
        return {"adj": out, "n_tough": 0, "shrink": 0.0}
    m = p["tough"].fillna(False).astype(bool)
    n_tough = int(m.sum())
    if n_tough < MIN_MATCH_ROUNDS:
        return {"adj": out, "n_tough": n_tough, "shrink": 0.0}
    sh = _shrink(n_tough, TOUGH_SHRINK_K)
    for st in STATS:
        b = p["rel_" + st].mean()
        mm = p.loc[m, "rel_" + st].mean()
        if pd.isna(b) or pd.isna(mm):
            continue
        d = (float(mm) - float(b)) * sh
        if st in HOLES:
            d = d / 100.0 * HOLES[st]
        out[st] = round(_clamp(d, -TOUGH_CAP[st], TOUGH_CAP[st]), 3)
    return {"adj": out, "n_tough": n_tough, "shrink": round(sh, 3)}


def player_baselines(p: pd.DataFrame, window: int = 24) -> dict:
    """Recent raw averages (absolute) used as CSV base projections."""
    out = {st: None for st in STATS}
    if p is None or p.empty:
        return out
    recent = p.tail(window) if window else p
    for st in STATS:
        v = recent[st].mean()
        if pd.isna(v):
            continue
        v = float(v)
        if st in HOLES:
            v = v / 100.0 * HOLES[st]
        out[st] = v
    return out


# ───────────────────────────── weather ─────────────────────────────
def parse_weather_csv(path: Path) -> dict:
    res = {"title": "", "location": "", "updated": "", "rows": []}
    if not path.exists():
        return res
    try:
        text = path.read_text(encoding="utf-8-sig")
    except Exception:
        return res
    data = list(csv.reader(io.StringIO(text)))
    if not data:
        return res
    res["title"] = (data[0][0] if data[0] else "").strip()
    if len(data) > 1 and data[1]:
        meta = data[1][0]
        lm = re.search(r"Location:\s*([^|]+)", meta, re.I)
        um = re.search(r"Updated:\s*(.+)$", meta, re.I)
        res["location"] = lm.group(1).strip() if lm else meta.strip()
        res["updated"] = um.group(1).strip() if um else ""
    header_idx = -1
    headers: list = []
    for i, row in enumerate(data[:12]):
        joined = "|".join(c.strip() for c in row).lower()
        if "date" in joined and "time" in joined and ("temp" in joined or "precip" in joined):
            header_idx = i
            headers = [c.strip().lower() for c in row]
            break
    if header_idx < 0:
        return res

    def col(*names):
        for n in names:
            for i, h in enumerate(headers):
                if n in h:
                    return i
        return -1

    idx = {
        "date": col("date"), "time": col("time"), "temp": col("temp"),
        "pp": col("precip %", "precip%"), "pin": col("precip (in)", "precip(in)"),
        "cond": col("condition"), "gust": col("gust"), "wind": col("wind (mph)"),
    }
    if idx["wind"] < 0:
        idx["wind"] = col("wind")
    for row in data[header_idx + 1:]:
        if not row or all(not str(c).strip() for c in row):
            continue

        def get(k):
            i = idx[k]
            return row[i].strip() if 0 <= i < len(row) else ""

        d = _parse_wx_date(get("date"))
        h = _parse_hour(get("time"))
        if d is None or h is None:
            continue
        res["rows"].append({
            "date": d, "hour": h,
            "temp": _num(get("temp")), "precip_pct": _num(get("pp")), "precip_in": _num(get("pin")),
            "cond": get("cond"), "wind": _num(get("wind")), "gust": _num(get("gust")),
        })
    return res


_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


def _parse_wx_date(s: str):
    s = str(s or "").strip()
    m = re.match(r"^(?:[A-Za-z]{3,9}\.?\s+)?([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:,?\s+(\d{4}))?$", s)
    if m:
        mon = m.group(1)[:3].lower()
        if mon in _MONTHS:
            yr = int(m.group(3)) if m.group(3) else None
            return (yr, _MONTHS.index(mon) + 1, int(m.group(2)))
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y"):
        try:
            d = datetime.strptime(s, fmt).date()
            return (d.year, d.month, d.day)
        except Exception:
            pass
    return None


def _parse_hour(s: str):
    s = str(s or "").strip().upper()
    m = re.match(r"^(\d{1,2})(?::(\d{2}))?\s*(AM|PM)?$", s)
    if not m:
        return None
    h = int(m.group(1))
    ap = m.group(3)
    if ap == "PM" and h != 12:
        h += 12
    if ap == "AM" and h == 12:
        h = 0
    return h if 0 <= h <= 23 else None


def _resolve_year(rows: list, ref: date | None) -> None:
    for r in rows:
        yr, mo, dy = r["date"]
        if yr is None:
            yr = ref.year if ref else datetime.utcnow().year
            if ref is not None and mo < ref.month - 6:
                yr += 1
        try:
            r["day"] = date(yr, mo, dy)
        except Exception:
            r["day"] = None


def summarize_window(rows: list) -> dict | None:
    rows = [r for r in rows if r.get("wind") is not None]
    if not rows:
        return None

    def avg(k):
        vals = [r[k] for r in rows if r.get(k) is not None]
        return sum(vals) / len(vals) if vals else None

    return {
        "hours": len(rows),
        "wind": avg("wind"),
        "gust": max([r["gust"] for r in rows if r.get("gust") is not None] or [0.0]),
        "gust_avg": avg("gust"),
        "precip_in": sum(r["precip_in"] or 0.0 for r in rows),
        "precip_pct": max([r["precip_pct"] for r in rows if r.get("precip_pct") is not None] or [0.0]),
        "temp": avg("temp"),
    }


def weather_environment(wx: dict | None) -> dict:
    """Scoring-environment delta per stat for a day/wave summary."""
    zero = {st: 0.0 for st in STATS}
    if not wx or wx.get("wind") is None:
        return {"env": zero, "severity": 0.0, "index": 0.0}
    wind = float(wx["wind"])
    gust = float(wx.get("gust") or 0.0)
    rain = float(wx.get("precip_in") or 0.0)
    temp = wx.get("temp")
    w_eff = wind + 0.25 * max(0.0, gust - wind)
    if w_eff <= 8:
        strokes = -0.10 * (8 - w_eff) / 8.0  # calm -> slightly easier
    else:
        strokes = 0.085 * (w_eff - 8)
    if rain >= 0.05:
        strokes += min(0.45, 0.15 + 0.6 * rain)
    if temp is not None and temp < 50:
        strokes += min(0.40, 0.03 * (50 - float(temp)))
    strokes = _clamp(strokes, -0.15, 1.8)
    env = {
        "strokes": strokes,
        "birdies_plus": -0.36 * strokes,
        "bogeys": 0.34 * strokes,
        "pars": 0.02 * strokes,
        "fw": -0.03 * strokes,
        "gir": -0.45 * strokes,
        "fantasy": -3.0 * strokes,
        "sg": 0.0,  # strokes gained is field-relative; weather hits the whole field
    }
    severity = _clamp(strokes / 1.0, 0.0, 1.0)
    return {"env": env, "severity": severity, "index": w_eff}


def weather_text(wx: dict | None) -> str:
    if not wx:
        return ""
    bits = []
    if wx.get("wind") is not None:
        g = f", gusts {wx['gust']:.0f}" if wx.get("gust") else ""
        bits.append(f"wind {wx['wind']:.0f} mph{g}")
    if wx.get("precip_in") is not None:
        bits.append(f"rain {wx['precip_in']:.2f} in" if wx["precip_in"] > 0 else "dry")
    if wx.get("temp") is not None:
        bits.append(f"{wx['temp']:.0f}\u00b0F")
    return ", ".join(bits)


# ───────────────────────────── event / tee times ─────────────────────────────
def _to_date(v):
    try:
        d = pd.to_datetime(v, errors="coerce")
        return None if pd.isna(d) else d.date()
    except Exception:
        return None


def event_info(data_dir: Path, event: str, course: str) -> dict:
    info = {"date_start": None, "date_end": None, "current_round": None, "tees": {}}
    for src in ("upcoming_field.csv", "dg_field.csv"):
        rows = _read_csv_rows(data_dir / src)
        match = [r for r in rows if names_overlap(r.get("event_name", ""), event) or names_overlap(r.get("course_name", ""), course)]
        if not match:
            continue
        ds = [d for d in (_to_date(r.get("date_start")) for r in match) if d]
        if ds and info["date_start"] is None:
            info["date_start"] = min(ds)
            de = [d for d in (_to_date(r.get("date_end")) for r in match) if d]
            info["date_end"] = max(de) if de else info["date_start"] + timedelta(days=3)
        cr = [int(c) for c in (_num(r.get("current_round")) for r in match) if c]
        if cr and info["current_round"] is None:
            info["current_round"] = max(cr)
        for r in match:
            pk = name_key(r.get("player_name", ""))
            if not pk or pk in info["tees"]:
                continue
            tj = r.get("teetimes_json") or r.get("teetimes") or ""
            try:
                arr = json.loads(tj) if tj else []
            except Exception:
                arr = []
            tees = []
            for t in arr if isinstance(arr, list) else []:
                tees.append({
                    "round": int(_num(t.get("round_num")) or 0),
                    "teetime": str(t.get("teetime") or ""),
                    "wave": str(t.get("wave") or "").lower(),
                })
            if not tees and _clean(r.get("r1_teetime")):
                tees.append({"round": 1, "teetime": str(r.get("r1_teetime")), "wave": str(r.get("r1_wave") or "").lower()})
            if tees:
                info["tees"][pk] = tees
    if info["date_start"] is None:
        for r in _read_csv_rows(data_dir / "dg_schedule.csv"):
            if str(r.get("tour") or "pga").strip().lower() in ("euro", "kft"):
                continue
            if event and _norm(r.get("event_name", "")) == _norm(event):
                d = _to_date(r.get("start_date"))
                if d:
                    info["date_start"] = d
                    info["date_end"] = d + timedelta(days=3)
                    break
    return info


def _tee_hour(teetime: str):
    s = str(teetime or "").upper()
    m = re.search(r"(\d{1,2}):(\d{2})\s*(AM|PM)?", s)
    if not m:
        return None
    h = int(m.group(1))
    ap = m.group(3)
    if ap == "PM" and h != 12:
        h += 12
    if ap == "AM" and h == 12:
        h = 0
    return h + int(m.group(2)) / 60.0


def player_wave(tees: list, rnd: int) -> tuple:
    """Return (wave 'AM'|'PM'|'', teetime str) for the round."""
    if not tees:
        return "", ""
    t = next((x for x in tees if x.get("round") == rnd), None)
    if t is None:
        return "", ""
    hr = _tee_hour(t.get("teetime", ""))
    if hr is not None:
        return ("AM" if hr < 11.5 else "PM"), t.get("teetime", "")
    wave = t.get("wave", "")
    if wave in ("early", "am"):
        return "AM", t.get("teetime", "")
    if wave in ("late", "pm"):
        return "PM", t.get("teetime", "")
    return "", t.get("teetime", "")


def build_weather_context(data_dir: Path, event: str, course: str, today: date | None = None) -> dict:
    today = today or datetime.utcnow().date()
    ctx = {"status": NEUTRAL_STATUS, "summary": "", "day": None, "round": None, "windows": {}, "reason": "", "tees": {}}
    info = event_info(data_dir, event, course)
    ctx["tees"] = info["tees"]
    wx = parse_weather_csv(data_dir / "weather.csv")
    if not wx["rows"]:
        ctx["reason"] = "no weather rows"
        return ctx
    _resolve_year(wx["rows"], today)
    rows = [r for r in wx["rows"] if r.get("day")]
    if not rows:
        ctx["reason"] = "unparseable weather dates"
        return ctx
    title_loc = f"{wx['title']} {wx['location']}"
    if (event or course) and not (names_overlap(title_loc, event) or names_overlap(title_loc, course)):
        ctx["reason"] = f"forecast is for '{wx['title'].replace(' Weather Forecast', '')}', not {event or course}"
        return ctx
    days = sorted({r["day"] for r in rows})
    start, end = info["date_start"], info["date_end"]
    if start:
        end = end or (start + timedelta(days=3))
        ev_days = [d for d in days if start <= d <= end]
        if not ev_days:
            if end < days[0] or end < today:
                ctx["reason"] = f"event ended {end.isoformat()}; off-season"
            else:
                ctx["reason"] = "event outside forecast window"
            return ctx
    else:
        ev_days = [d for d in days if d >= today][:4]
        if not ev_days:
            ctx["reason"] = "no upcoming forecast days"
            return ctx

    if start and start <= today <= (end or start):
        target = today
    elif start and today < start:
        target = start
    else:
        target = None
    if target is None or target not in ev_days:
        future = [d for d in ev_days if d >= today]
        target = future[0] if future else ev_days[-1]
    rnd = int(_clamp((target - start).days + 1, 1, 4)) if start else 1
    day_rows = [r for r in rows if r["day"] == target]
    windows = {
        "DAY": summarize_window([r for r in day_rows if 7 <= r["hour"] <= 18]),
        "AM": summarize_window([r for r in day_rows if 7 <= r["hour"] <= 11]),
        "PM": summarize_window([r for r in day_rows if 12 <= r["hour"] <= 18]),
    }
    if windows["DAY"] is None:
        windows["DAY"] = summarize_window(day_rows)
    if windows["DAY"] is None:
        ctx["reason"] = "no hourly data for target day"
        return ctx
    for k in ("AM", "PM"):
        if windows[k] is None:
            windows[k] = windows["DAY"]
    ctx.update({"status": "live forecast", "day": target.isoformat(), "round": rnd, "windows": windows})
    label = target.strftime("%a %b ") + str(target.day)
    if windows["AM"] == windows["PM"]:
        parts = [f"{label} R{rnd}", weather_text(windows["DAY"])]
    else:
        parts = [f"{label} R{rnd}", f"AM: {weather_text(windows['AM'])}", f"PM: {weather_text(windows['PM'])}"]
    ctx["summary"] = " \u00b7 ".join(p for p in parts if p)
    return ctx


# ───────────────────────────── orchestration ─────────────────────────────
NEW_COLS = (
    ["course_constraints", "course_constraints_active", "weather_summary", "weather_status",
     "weather_day", "weather_round", "tee_wave", "tee_time", "weather_tough_rounds",
     "base_projection", "course_specialist_adj", "weather_adj", "adjusted_projection"]
    + ["base_projection_" + s for s in STATS]
    + ["course_specialist_adj_" + s for s in STATS]
    + ["weather_env_adj_" + s for s in STATS]
    + ["weather_adj_" + s for s in STATS]
    + ["adjusted_projection_" + s for s in STATS]
)


def _suffix(scope: str) -> str:
    return "_upcoming" if (scope or "").lower() in ("upcoming", "next", "upcoming_pga") else ""


def _jdump(d: dict) -> str:
    return json.dumps({k: (None if v is None else round(float(v), 3)) for k, v in d.items()}, separators=(",", ":"))


def apply_context_adjustments(scope: str = "current", data_dir: Path | None = None,
                              history: pd.DataFrame | None = None, today: date | None = None,
                              log_traits: dict | None = None) -> dict:
    data_dir = Path(data_dir or DATA)
    sfx = _suffix(scope)
    board_path = data_dir / f"props_specialist{sfx}.csv"
    if not board_path.exists():
        print(f"[props-context] {board_path.name} missing - skip")
        return {}
    board = pd.read_csv(board_path, low_memory=False, dtype=str, keep_default_na=False)
    orig_cols = [c for c in board.columns if c not in NEW_COLS]
    course = str(board["course_name"].iloc[0]) if len(board) and "course_name" in board.columns else ""
    event = str(board["event_name"].iloc[0]) if len(board) and "event_name" in board.columns else ""

    if log_traits is None:
        log_traits = {}
        for r in _read_csv_rows(data_dir / f"props_specialist_traits{sfx}.csv"):
            if r.get("key"):
                log_traits[r["key"]] = {"label": r.get("label"), "value": r.get("value")}

    constraints, csrc = resolve_course_constraints(data_dir, course, event, log_traits)
    hist = history if history is not None else load_history(data_dir)
    wctx = build_weather_context(data_dir, event, course, today=today)
    live = wctx["status"] == "live forecast"
    rnd = wctx.get("round") or 1
    tees = wctx.get("tees") or {}

    groups = {k: g for k, g in hist.groupby("player_key")} if hist is not None and not hist.empty else {}
    env_cache = {k: weather_environment(w) for k, w in wctx["windows"].items()} if live else {}

    out_rows = []
    n_course = n_weather = 0
    for _, row in board.iterrows():
        pk = name_key(row.get("player_name", ""))
        p = groups.get(pk)
        cs = course_specialist_for_player(p, constraints)
        base = player_baselines(p)
        tough = tough_split_for_player(p)
        wave, tee = player_wave(tees.get(pk, []), rnd)
        if live:
            e = env_cache.get(wave if wave in ("AM", "PM") else "DAY") or env_cache["DAY"]
            sev = e["severity"]
            wadj, wenv = {}, {}
            for st in STATS:
                env_v = float(e["env"][st])
                wenv[st] = round(env_v, 3)
                wadj[st] = round(_clamp(env_v + sev * tough["adj"][st], -WEATHER_CAP[st], WEATHER_CAP[st]), 3)
            wstatus = "live forecast" + (f" \u00b7 {wave} wave" if wave else " \u00b7 full-day")
            wsum = wctx["summary"]
        else:
            wadj = {st: 0.0 for st in STATS}
            wenv = {st: 0.0 for st in STATS}
            wstatus = NEUTRAL_STATUS
            wsum = NEUTRAL_STATUS + (f" ({wctx['reason']})" if wctx.get("reason") else "")
        if any(abs(v) > 0 for v in cs["adj"].values()):
            n_course += 1
        if any(abs(v) > 0 for v in wadj.values()):
            n_weather += 1
        adjusted = {st: (None if base[st] is None else base[st] + cs["adj"][st] + wadj[st]) for st in STATS}
        drivers = cs["drivers"] or [c["label"] for c in constraints][:3]
        rec = {
            "course_constraints": " \u00b7 ".join(drivers),
            "course_constraints_active": " \u00b7 ".join(c["label"] for c in constraints),
            "weather_summary": wsum,
            "weather_status": wstatus,
            "weather_day": wctx.get("day") or "",
            "weather_round": wctx.get("round") or "",
            "tee_wave": wave if live else "",
            "tee_time": tee,
            "weather_tough_rounds": tough["n_tough"],
            "base_projection": _jdump(base),
            "course_specialist_adj": _jdump(cs["adj"]),
            "weather_adj": _jdump(wadj),
            "adjusted_projection": _jdump(adjusted),
        }
        for st in STATS:
            rec["base_projection_" + st] = "" if base[st] is None else round(base[st], 3)
            rec["course_specialist_adj_" + st] = cs["adj"][st]
            rec["weather_env_adj_" + st] = wenv[st]
            rec["weather_adj_" + st] = wadj[st]
            rec["adjusted_projection_" + st] = "" if adjusted[st] is None else round(adjusted[st], 3)
        out_rows.append(rec)

    add = pd.DataFrame(out_rows, columns=NEW_COLS) if out_rows else pd.DataFrame(columns=NEW_COLS)
    merged = pd.concat([board[orig_cols].reset_index(drop=True), add.reset_index(drop=True)], axis=1)
    merged.to_csv(board_path, index=False)

    def _r(v):
        return round(v, 2) if isinstance(v, float) else v

    context = {
        "course_name": course,
        "event_name": event,
        "course_constraints": [{"key": c["key"], "value": c["value"], "label": c["label"], "weight": c["weight"]} for c in constraints],
        "course_constraints_source": csrc,
        "weather_status": "live forecast" if live else NEUTRAL_STATUS,
        "weather_summary": wctx["summary"] if live else (NEUTRAL_STATUS + (f" ({wctx['reason']})" if wctx.get("reason") else "")),
        "weather_day": wctx.get("day"),
        "weather_round": wctx.get("round"),
        "weather_windows": {k: ({kk: _r(vv) for kk, vv in v.items()} if v else None) for k, v in (wctx.get("windows") or {}).items()},
        "weather_env_adj": {k: {st: round(v, 3) for st, v in e["env"].items()} for k, e in env_cache.items()},
        "model": {
            "course": "field-relative golfer split on rounds matching each active constraint vs golfer baseline; shrink n/(n+30); capped",
            "weather": "wind/gust/rain/cold scoring-environment delta for the day/wave + severity-weighted tough-conditions golfer split (shrink n/(n+40))",
            "units": "birdies_plus/bogeys/pars counts; strokes = score-to-par delta; fw/gir holes; fantasy DK pts; sg strokes",
        },
    }
    base_path = data_dir / f"props_specialist_baselines{sfx}.json"
    try:
        payload = json.loads(base_path.read_text()) if base_path.exists() else {}
        if not isinstance(payload, dict):
            payload = {}
    except Exception:
        payload = {}
    payload["context"] = context
    base_path.write_text(json.dumps(payload, indent=2))
    print(
        f"[props-context] scope={scope} course={course!r} constraints={[c['label'] for c in constraints]} "
        f"({csrc}) weather={context['weather_status']} {context['weather_summary']!r} "
        f"players={len(board)} course_adj_nonzero={n_course} weather_adj_nonzero={n_weather}"
    )
    return context


if __name__ == "__main__":
    import sys
    scopes = sys.argv[1:] or ["current", "upcoming"]
    for sc in scopes:
        apply_context_adjustments(sc)
