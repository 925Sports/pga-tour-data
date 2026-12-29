#!/usr/bin/env python3
"""
Generate compact, pre-built preview JSON for the 925 Fantasy Golf Hub.

Outputs (read-only inputs; never touches Cheat Sheet / Course History / Key Stats /
Recent Form / Custom Model files):
  data/upcoming_event_previews.json  - next PGA Tour events with course profile,
                                       key-stat weights and Cheat Sheet-style golfer fits
  data/majors_previews.json          - preset for the 4 Majors

Methodology mirrors the Cheat Sheet:
  * Key stats  = KEY STAT 1-5 labels from pre_tournament_preview.csv (fallback
                 course_metadata.csv), ranked like generate_cheat_sheet.py does.
  * Course history = finishes / SG at the event's course from the season logs.
  * Recent form = event SG Total over the last 7 starts (Cheat Sheet "value").
The 925 Fit Score (0-100) blends those with the Data Golf skill rating.

Upcoming events come from data/dg_schedule.csv. When the Data Golf schedule has no
remaining events (off-season, before next season's schedule is published), the
next season's PGA events listed in data/pre_tournament_preview.csv are used.
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import os
import re
import sys
import tempfile
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"

UPCOMING_OUT = "upcoming_event_previews.json"
MAJORS_OUT = "majors_previews.json"

DEFAULT_KEY_STATS = [
    "STROKES GAINED APPROACH",
    "BIRDIE OR BETTER %",
    "BALL STRIKING",
    "TOTAL DRIVING",
    "PAR 5 SCORING",
]
KEY_STAT_SLOT_WEIGHTS = [0.30, 0.25, 0.20, 0.15, 0.10]

# Component weights for the 0-100 fit score.
UPCOMING_FIT_WEIGHTS = {"skill": 0.35, "stat_fit": 0.25, "course_history": 0.15, "recent_form": 0.25}
MAJORS_FIT_WEIGHTS = {"skill": 0.30, "stat_fit": 0.20, "major_history": 0.15, "all_majors": 0.15, "recent_form": 0.20}

MAJORS = [
    {
        "key": "masters",
        "name": "The Masters",
        "event_re": re.compile(r"^(the )?masters( tournament)?( #\d+)?$", re.I),
        "default_course": "Augusta National Golf Club",
        # Augusta: long par 5s, approach play and putting on fast bent greens.
        "weights": {"sg_app": 0.30, "sg_putt": 0.18, "par_5": 0.15, "sg_ott": 0.12,
                    "driving_dist": 0.10, "sg_arg": 0.08, "birdie_or_better": 0.07},
    },
    {
        "key": "pga",
        "name": "PGA Championship",
        "event_re": re.compile(r"^pga championship$", re.I),
        "default_course": "",
        # PGA setups reward ball striking and distance off the tee.
        "weights": {"sg_app": 0.28, "ball_striking": 0.20, "sg_ott": 0.15, "driving_dist": 0.12,
                    "sg_putt": 0.10, "sg_arg": 0.08, "bogey_avoidance": 0.07},
    },
    {
        "key": "us_open",
        "name": "U.S. Open",
        "event_re": re.compile(r"^u\.?s\.? open( #\d+)?$", re.I),
        "default_course": "",
        # U.S. Open: accuracy, iron play, scrambling and bogey avoidance.
        "weights": {"sg_app": 0.28, "driving_acc": 0.15, "sg_arg": 0.14, "bogey_avoidance": 0.12,
                    "ball_striking": 0.12, "sg_putt": 0.12, "sg_ott": 0.07},
    },
    {
        "key": "open",
        "name": "The Open Championship",
        "event_re": re.compile(r"^(the )?open championship$", re.I),
        "default_course": "",
        # Links golf: ball striking in wind, scrambling and putting.
        "weights": {"sg_app": 0.25, "ball_striking": 0.18, "sg_arg": 0.15, "sg_putt": 0.14,
                    "driving_acc": 0.12, "sg_ott": 0.10, "bogey_avoidance": 0.06},
    },
]

# Season-stat columns stored as ranks / rates where a smaller value is better.
LOWER_BETTER_METRICS = {"ball_striking", "total_driving", "bogey_avoidance", "par_5", "par_4", "scoring_avg"}

STAT_LABELS = {
    "sg_total": "SG Total", "sg_ott": "SG Off the Tee", "sg_app": "SG Approach",
    "sg_arg": "SG Around Green", "sg_putt": "SG Putting", "driving_dist": "Driving Distance",
    "driving_acc": "Driving Accuracy", "ball_striking": "Ball Striking",
    "total_driving": "Total Driving", "birdie_or_better": "Birdie or Better %",
    "bogey_avoidance": "Bogey Avoidance", "par_5": "Par 5 Scoring", "par_4": "Par 4 Scoring",
    "gir": "Greens in Regulation", "scrambling": "Scrambling",
}

LOG_COLS = ["tour", "season", "event_completed", "event_name", "event_id", "player_name", "dg_id",
            "fin_text", "course_name", "sg_total", "driving_dist"]


# --------------------------------------------------------------------------- utils
def read_csv(path: Path, **kw) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return pd.read_csv(path, encoding=enc, low_memory=False, **kw)
        except UnicodeDecodeError:
            continue
        except pd.errors.EmptyDataError:
            return pd.DataFrame()
    return pd.DataFrame()


_TRANSLIT = str.maketrans({"ø": "o", "Ø": "O", "æ": "ae", "Æ": "AE", "ß": "ss", "ł": "l", "Ł": "L",
                          "đ": "d", "ð": "d", "þ": "th"})


def strip_accents(s: str) -> str:
    s = s.translate(_TRANSLIT)
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def name_key(n) -> str:
    s = str(n or "").strip().lower()
    if not s or s == "nan":
        return ""
    if "," in s:
        parts = [p.strip() for p in s.split(",") if p.strip()]
        if len(parts) >= 2:
            suffix = ""
            if len(parts) >= 3 and re.fullmatch(r"(jr\.?|sr\.?|ii|iii|iv)", parts[2]):
                suffix = parts[2]
            s = parts[1] + " " + parts[0] + (" " + suffix if suffix else "")
    s = strip_accents(s)
    return re.sub(r"[^a-z0-9]", "", s)


def norm_text(s) -> str:
    s = strip_accents(str(s or "").lower())
    s = s.replace("&", " and ")
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s


EVENT_STOP = {"the", "presented", "by", "in", "of", "at", "a", "an"}


def event_key(s) -> str:
    toks = [t for t in norm_text(s).split() if t not in EVENT_STOP]
    return " ".join(toks)


WEAK_EVENT_TOKENS = {"pga", "masters", "tour", "tpc", "national"}


def events_match(a, b) -> bool:
    ka, kb = event_key(a), event_key(b)
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    ta, tb = set(ka.split()), set(kb.split())
    generic = {"championship", "classic", "open", "invitational", "tournament", "golf"}
    sa, sb = ta - generic, tb - generic
    if not sa or not sb:
        return False
    inter = sa & sb
    if not inter or not (sa <= sb or sb <= sa):
        return False
    # "Qatar Masters" must not match "Masters Tournament"; "Tulum ... PGA Riviera Maya"
    # must not match "PGA Championship".
    if inter <= WEAK_EVENT_TOKENS:
        return False
    return True


COURSE_STOP = {"golf", "club", "course", "the", "gc", "cc", "links", "country", "at", "and", "resort", "no"}
COURSE_ABBR = {"gl": "golf links", "gc": "golf club", "cc": "country club"}


DISPLAY_FIXES = [
    (re.compile(r"\bAt&T\b", re.I), "AT&T"), (re.compile(r"\bWm\b"), "WM"), (re.compile(r"\bRbc\b"), "RBC"),
    (re.compile(r"\bCj\b"), "CJ"), (re.compile(r"\bTpc\b"), "TPC"), (re.compile(r"\bPga\b"), "PGA"),
    (re.compile(r"\bGc\b"), "GC"), (re.compile(r"\bCc\b"), "CC"), (re.compile(r"\bOf\b"), "of"),
    (re.compile(r"\bThe\b"), "The"), (re.compile(r"\bCa\b"), "CA"),
]
US_STATES = {
    "al", "ak", "az", "ar", "ca", "co", "ct", "de", "fl", "ga", "hi", "id", "il", "in", "ia", "ks", "ky", "la",
    "me", "md", "ma", "mi", "mn", "ms", "mo", "mt", "ne", "nv", "nh", "nj", "nm", "ny", "nc", "nd", "oh",
    "ok", "or", "pa", "ri", "sc", "sd", "tn", "tx", "ut", "vt", "va", "wa", "wv", "wi", "wy", "on",
}


def display_name(s) -> str:
    s = str(s or "").strip()
    if not s or s.lower() == "nan":
        return ""
    if s.isupper() or s.islower():
        s = s.title()
    for rx, rep in DISPLAY_FIXES:
        s = rx.sub(rep, s)
    s = re.sub(r"'S\b", "'s", s)
    return s


def display_location(s) -> str:
    s = str(s or "").strip()
    if not s or s.lower() == "nan":
        return ""
    parts = [p.strip() for p in s.split(",")]
    out = []
    for i, p in enumerate(parts):
        if i > 0 and p.lower() in US_STATES:
            out.append(p.upper())
        else:
            out.append(p.title() if (p.isupper() or p.islower()) else p)
    return ", ".join(out)


def course_tokens(s) -> set[str]:
    txt = norm_text(s)
    toks = []
    for t in txt.split():
        if t in COURSE_ABBR:
            toks.extend(COURSE_ABBR[t].split())
        else:
            toks.append(t)
    out = {t for t in toks if t not in COURSE_STOP}
    # normalise common variants
    if "augusta" in out:
        out = {"augusta", "national"}
    return out


def split_courses(s) -> list[str]:
    parts = re.split(r"[;/]|\s\+\s", str(s or ""))
    return [p.strip() for p in parts if p and p.strip() and p.strip().lower() != "nan"]


def courses_match(a, b) -> bool:
    ta, tb = course_tokens(a), course_tokens(b)
    if not ta or not tb:
        return False
    if ta == tb:
        return True
    inter = ta & tb
    if not inter:
        return False
    small = min(len(ta), len(tb))
    return len(inter) >= small and len(inter) >= 1 and (small >= 2 or len(inter) == 1 and small == 1)


def parse_finish(fin):
    """Return (label, numeric or None, made_cut: bool|None)."""
    f = str(fin or "").strip().upper()
    if not f or f in {"NAN", "NONE", "N/A", "—"}:
        return "", None, None
    if "CUT" in f or f == "MC":
        return "CUT", None, False
    if re.search(r"\bWD\b|WITHDRAW", f):
        return "WD", None, None
    if re.search(r"\bDQ\b|DISQUAL", f):
        return "DQ", None, None
    m = re.search(r"T?(\d+)", f)
    if m:
        return f, int(m.group(1)), True
    return f, None, None


def to_date(v):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    s = str(v).strip()
    if not s or s.lower() == "nan":
        return None
    # Excel serial dates (some season log exports store 45298 instead of 1/7/2024)
    if re.fullmatch(r"\d{5}(\.0+)?", s):
        n = int(float(s))
        if 20000 < n < 80000:
            return (datetime(1899, 12, 30) + timedelta(days=n)).date()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%d-%b-%Y"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    try:
        ts = pd.to_datetime(s, errors="coerce")
        return None if pd.isna(ts) else ts.date()
    except Exception:
        return None


def num(v):
    if isinstance(v, str):
        t = v.strip()
        m = re.fullmatch(r"(\d+)'\s*(\d+(?:\.\d+)?)\W*", t)
        if m:  # feet/inches, e.g. Par 5 scoring "23' 0""
            return int(m.group(1)) * 12 + float(m.group(2))
        if t.endswith("%"):
            try:
                return float(t[:-1])
            except ValueError:
                return None
    try:
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except (TypeError, ValueError):
        return None


def rnd(v, d=2):
    v = num(v)
    return None if v is None else round(v, d)


def clean(obj):
    """Drop None values recursively to keep JSON compact."""
    if isinstance(obj, dict):
        return {k: clean(v) for k, v in obj.items() if v is not None and v != ""}
    if isinstance(obj, list):
        return [clean(v) for v in obj]
    return obj


def percentile_scores(values: dict) -> dict:
    """Map key -> 0..100 percentile (higher value = higher score). Missing -> None."""
    vals = [(k, v) for k, v in values.items() if v is not None]
    if not vals:
        return {k: None for k in values}
    s = pd.Series({k: v for k, v in vals}, dtype=float)
    if len(s) == 1:
        pct = pd.Series({s.index[0]: 100.0})
    else:
        pct = (s.rank(method="average") - 1) / (len(s) - 1) * 100.0
    out = {k: None for k in values}
    for k, v in pct.items():
        out[k] = float(v)
    return out


def write_json_atomic(path: Path, payload: dict) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(clean(payload), separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return len(text.encode("utf-8"))


# --------------------------------------------------------------------------- loading
def load_logs(data_dir: Path) -> pd.DataFrame:
    """PGA Tour season logs (round level -> event level done by caller)."""
    files = sorted(glob.glob(str(data_dir / "pga_tour_player_logs_*_PGA.csv")))
    if not files:
        # fall back to combined yearly files filtered to pga
        files = [f for f in sorted(glob.glob(str(data_dir / "pga_tour_player_logs_*.csv")))
                 if not f.endswith("_OTHER.csv")]
    frames = []
    for f in files:
        try:
            df = read_csv(Path(f), usecols=lambda c: c in LOG_COLS)
        except Exception as e:  # pragma: no cover - corrupt file
            print(f"  skip {Path(f).name}: {e}")
            continue
        if df.empty:
            continue
        df["_src"] = Path(f).name
        frames.append(df)
    if not frames:
        return pd.DataFrame(columns=LOG_COLS)
    logs = pd.concat(frames, ignore_index=True)
    if "tour" in logs.columns:
        logs = logs[logs["tour"].astype(str).str.lower().eq("pga")]
    return logs


def event_level(logs: pd.DataFrame) -> pd.DataFrame:
    if logs.empty or "player_name" not in logs.columns or "event_completed" not in logs.columns:
        return pd.DataFrame(columns=["dg_id", "pkey", "event_name", "course_name", "season", "dt",
                                     "fin", "fin_num", "made_cut", "sg_total", "rounds"])
    df = logs.copy()
    df["dt"] = pd.to_datetime(df["event_completed"].map(lambda v: to_date(v)), errors="coerce")
    df["dg_id"] = pd.to_numeric(df.get("dg_id"), errors="coerce")
    df["pkey"] = df["player_name"].map(name_key)
    df["sg_total"] = pd.to_numeric(df.get("sg_total"), errors="coerce")
    df["season"] = pd.to_numeric(df.get("season"), errors="coerce")
    grp_cols = ["pkey", "event_name", "dt"]
    g = df.groupby(grp_cols, dropna=False, sort=False)
    ev = g.agg(
        dg_id=("dg_id", "first"),
        player_name=("player_name", "first"),
        course_name=("course_name", lambda s: ";".join(sorted({str(x) for x in s.dropna()}))),
        season=("season", "first"),
        fin=("fin_text", "first"),
        sg_total=("sg_total", "mean"),
        rounds=("sg_total", "size"),
    ).reset_index()
    parsed = ev["fin"].map(parse_finish)
    ev["fin_label"] = [p[0] for p in parsed]
    ev["fin_num"] = [p[1] for p in parsed]
    ev["made_cut"] = [p[2] for p in parsed]
    return ev


def load_players(data_dir: Path) -> pd.DataFrame:
    rk = read_csv(data_dir / "dg_rankings.csv")
    sk = read_csv(data_dir / "dg_skill_ratings.csv")
    if rk.empty and sk.empty:
        return pd.DataFrame()
    if rk.empty:
        rk = sk[["dg_id", "player_name"]].copy()
        rk["datagolf_rank"] = range(1, len(rk) + 1)
    rk = rk.copy()
    rk["dg_id"] = pd.to_numeric(rk["dg_id"], errors="coerce")
    rk["datagolf_rank"] = pd.to_numeric(rk.get("datagolf_rank"), errors="coerce")
    if not sk.empty:
        sk = sk.copy()
        sk["dg_id"] = pd.to_numeric(sk["dg_id"], errors="coerce")
        cols = [c for c in ["dg_id", "sg_total", "sg_ott", "sg_app", "sg_arg", "sg_putt", "driving_dist", "driving_acc"] if c in sk.columns]
        rk = rk.merge(sk[cols], on="dg_id", how="left")
    rk["pkey"] = rk["player_name"].map(name_key)
    rk = rk.sort_values("datagolf_rank", na_position="last").drop_duplicates("pkey")
    return rk.reset_index(drop=True)


def load_season_stats(data_dir: Path) -> dict:
    """pkey -> dict of season stat values used by key-stat labels."""
    out: dict = {}
    for fname in ("pga_season_stats.csv", "dp_world_season_stats.csv"):
        df = read_csv(data_dir / fname)
        if df.empty or "player" not in df.columns:
            continue
        for _, r in df.iterrows():
            k = name_key(r.get("player"))
            if not k or k in out:
                continue
            out[k] = {c: num(r.get(c)) for c in df.columns}
    return out


# --------------------------------------------------------------------------- key stats
def key_stat_metric(label: str):
    """Map a Cheat Sheet KEY STAT label to (metric key, lower_is_better)."""
    L = re.sub(r"\s+", " ", str(label or "").strip().upper())
    if not L or L == "NAN":
        return None
    if re.search(r"BALL STRIKING|\bBS\b", L):
        return ("ball_striking", False)
    if re.search(r"TOTAL DRIVING|\bTD\b", L):
        return ("total_driving", False)
    if re.search(r"APPROACH", L):
        return ("sg_app", False)
    if re.search(r"OFF.?TEE", L):
        return ("sg_ott", False)
    if re.search(r"AROUND", L):
        return ("sg_arg", False)
    if re.search(r"PUTT", L):
        return ("sg_putt", False)
    if re.search(r"TEE TO GREEN|T2G", L):
        return ("sg_t2g", False)
    if re.search(r"BOGEY AVOID", L):
        return ("bogey_avoidance", False)
    if re.search(r"BIRDIE OR BETTER|BOB", L) and "RATIO" not in L:
        return ("birdie_or_better", False)
    if re.search(r"PAR 5", L):
        return ("par_5", True)
    if re.search(r"PAR 4", L):
        return ("par_4", True)
    if re.search(r"GIR|GREENS IN REG", L):
        return ("gir", False)
    if re.search(r"ACCURACY", L):
        return ("driving_acc", False)
    if re.search(r"DISTANCE", L):
        return ("driving_dist", False)
    if re.search(r"SCRAMBL", L):
        return ("scrambling", False)
    if re.search(r"SG TOTAL|STROKES GAINED TOTAL|DIFFERENTIAL", L):
        return ("sg_total", False)
    if re.search(r"SCORING AVG|SCORING AVERAGE", L):
        return ("scoring_avg", True)
    return None


SEASON_STAT_COLS = {
    "ball_striking": ["Ball_Striking"],
    "total_driving": ["Total_Driving"],
    "birdie_or_better": ["Birdie_or_Better_Percentage"],
    "bogey_avoidance": ["Bogey_Avoidance"],
    "par_5": ["Par_5_Scoring"],
    "par_4": ["Par_4_Scoring"],
    "gir": ["GIR"],
    "scrambling": ["Scrambling"],
    "scoring_avg": ["Scoring_Average"],
    "sg_t2g": ["SG_Tee_to_Green"],
}


class StatBook:
    """Per-player metric lookup combining DG skill ratings and PGA season stats."""

    def __init__(self, players: pd.DataFrame, season: dict):
        self.season = season
        self.skill: dict = {}
        for _, r in players.iterrows():
            self.skill[r["pkey"]] = {c: num(r.get(c)) for c in
                                     ["sg_total", "sg_ott", "sg_app", "sg_arg", "sg_putt", "driving_dist", "driving_acc"]}

    def get(self, pkey: str, metric: str):
        if metric in ("sg_total", "sg_ott", "sg_app", "sg_arg", "sg_putt", "driving_dist", "driving_acc"):
            v = self.skill.get(pkey, {}).get(metric)
            if v is not None:
                return v
            ss = self.season.get(pkey, {})
            alt = {"sg_total": "SG_Total", "sg_ott": "SG_OTT", "sg_app": "SG_APP", "sg_arg": "SG_ARG",
                   "sg_putt": "SG_PUTT", "driving_dist": "Driving_Distance", "driving_acc": "Driving_Accuracy"}[metric]
            return ss.get(alt)
        ss = self.season.get(pkey, {})
        for c in SEASON_STAT_COLS.get(metric, []):
            if ss.get(c) is not None:
                return ss.get(c)
        if metric == "sg_t2g":
            sk = self.skill.get(pkey, {})
            parts = [sk.get("sg_ott"), sk.get("sg_app"), sk.get("sg_arg")]
            if all(p is not None for p in parts):
                return sum(parts)
        return None


def metric_percentiles(book: StatBook, pool: list[str], metric: str, lower_better: bool) -> dict:
    vals = {}
    for k in pool:
        v = book.get(k, metric)
        if v is not None and lower_better:
            v = -v
        vals[k] = v
    return percentile_scores(vals)


# --------------------------------------------------------------------------- course profile
PROFILE_FIELDS = [
    ("STYLE", "style"), ("GREENS", "greens"), ("YARDAGE", "yardage"), ("LENGTH", "length"),
    ("PAR", "par"), ("LOCATION", "location"), ("DESIGNER", "designer"), ("SCORING", "scoring"),
    ("FAIRWAY WIDTH", "fairway_width"), ("GREEN SIZE", "green_size"), ("ROUGH LENGTH", "rough_length"),
    ("ROUGH AMOUNT", "rough_amount"), ("BUNKERS", "bunkers"),
]


def _row_val(row, col):
    if row is None:
        return None
    v = row.get(col)
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    s = str(v).strip()
    if not s or s.lower() == "nan":
        return None
    return s


def find_preview_row(preview: pd.DataFrame, event_name: str, course: str, season: int | None = None):
    if preview.empty:
        return None
    df = preview
    if season is not None and "SEASON" in df.columns:
        sub = df[pd.to_numeric(df["SEASON"], errors="coerce") == season]
        if not sub.empty:
            df = sub
    for _, r in df.iterrows():
        if events_match(r.get("TOURNAMENT"), event_name):
            return r
    if course:
        for c in split_courses(course):
            for _, r in df.iterrows():
                pc = _row_val(r, "COURSE NAME")
                if pc and any(courses_match(c, x) for x in split_courses(pc)):
                    if season is None or True:
                        return r
    return None


def find_metadata_row(meta: pd.DataFrame, event_name: str, course: str):
    if meta.empty:
        return None
    cands = []
    for c in split_courses(course):
        for _, r in meta.iterrows():
            if courses_match(c, r.get("course_name")):
                cands.append(r)
    if not cands and event_name:
        for _, r in meta.iterrows():
            if events_match(r.get("event_name"), event_name):
                cands.append(r)
    if not cands:
        return None
    # prefer rows that carry key stats / profile info
    cands.sort(key=lambda r: sum(1 for col, _ in PROFILE_FIELDS if _row_val(r, col)) +
               (3 if _row_val(r, "KEY STAT 1") else 0), reverse=True)
    return cands[0]


def course_profile(preview_row, meta_row) -> dict:
    prof = {}
    for col, key in PROFILE_FIELDS:
        v = _row_val(preview_row, col)
        if v is None:
            v = _row_val(meta_row, col)
        if v is None and col == "ROUGH LENGTH":
            v = _row_val(meta_row, "ROUGH LENGH")
        if v is not None:
            if key in ("yardage", "par"):
                n = num(v)
                v = int(n) if n is not None else v
            elif key == "green_size" and num(v) is not None:
                v = int(num(v))
            elif isinstance(v, str) and key == "location":
                v = display_location(v)
            elif isinstance(v, str):
                v = v.title() if v.isupper() else v
            prof[key] = v
    return prof


def key_stat_labels(preview_row, meta_row) -> list[str]:
    for row in (preview_row, meta_row):
        labs = []
        for i in range(1, 6):
            v = _row_val(row, f"KEY STAT {i}")
            if v:
                labs.append(v.upper())
        if labs:
            return labs
    return list(DEFAULT_KEY_STATS)


def upcoming_weights(labels: list[str], profile: dict) -> list[dict]:
    """Key-stat weights from Cheat Sheet labels, nudged by the course profile."""
    items = []
    for i, lab in enumerate(labels[:5]):
        m = key_stat_metric(lab)
        if not m:
            continue
        lower = m[1] or m[0] in LOWER_BETTER_METRICS
        items.append({"label": lab, "metric": m[0], "lower_better": lower,
                      "w": KEY_STAT_SLOT_WEIGHTS[i] if i < len(KEY_STAT_SLOT_WEIGHTS) else 0.05})
    if not items:
        return []
    length = str(profile.get("length", "")).upper()
    style = str(profile.get("style", "")).upper()
    yardage = num(profile.get("yardage"))
    long_course = length == "LONG" or (yardage is not None and yardage >= 7400)
    short_course = length == "SHORT" or (yardage is not None and yardage <= 7100)
    links = "LINK" in style or "SEASIDE" in style
    for it in items:
        if it["metric"] in ("total_driving", "driving_dist", "sg_ott"):
            if long_course:
                it["w"] *= 1.25
            elif short_course:
                it["w"] *= 0.85
        if links and it["metric"] in ("sg_arg", "driving_acc", "bogey_avoidance"):
            it["w"] *= 1.2
        if short_course and it["metric"] in ("driving_acc", "sg_arg"):
            it["w"] *= 1.15
    tot = sum(it["w"] for it in items) or 1.0
    for it in items:
        it["w"] = it["w"] / tot
    return items


# --------------------------------------------------------------------------- history helpers
def summarize_history(ev: pd.DataFrame, recent_n: int | None = None) -> dict:
    if ev is None or ev.empty:
        return {"starts": 0}
    ev = ev.sort_values("dt", ascending=False)
    if recent_n:
        ev = ev.head(recent_n)
    fins = [int(x) for x in ev["fin_num"].dropna().tolist()]
    made = int(sum(1 for x in ev["made_cut"].tolist() if x is True))
    out = {
        "starts": int(len(ev)),
        "made_cuts": made,
        "avg_finish": round(sum(fins) / len(fins), 1) if fins else None,
        "best_finish": min(fins) if fins else None,
        "top_10s": int(sum(1 for f in fins if f <= 10)),
        "avg_sg_total": rnd(ev["sg_total"].mean(), 2) if ev["sg_total"].notna().any() else None,
    }
    return out


def history_metric(h: dict) -> float | None:
    """Single comparable number for course/major history (higher = better)."""
    if not h or not h.get("starts"):
        return None
    parts = []
    if h.get("avg_sg_total") is not None:
        parts.append(("sg", h["avg_sg_total"], 0.6))
    if h.get("avg_finish") is not None:
        parts.append(("fin", -h["avg_finish"], 0.4))
    else:
        parts.append(("fin", -90.0, 0.4))
    return parts  # combined later after z-scoring components across players


def combine_history_scores(hists: dict) -> dict:
    """hists: pkey -> history summary. Returns pkey -> 0..100 (None if no starts)."""
    sg = {k: (h.get("avg_sg_total") if h.get("starts") else None) for k, h in hists.items()}
    fin = {}
    for k, h in hists.items():
        if not h.get("starts"):
            fin[k] = None
        elif h.get("avg_finish") is not None:
            fin[k] = -h["avg_finish"]
        else:
            fin[k] = -95.0  # missed every cut
    psg = percentile_scores(sg)
    pfin = percentile_scores(fin)
    out = {}
    for k, h in hists.items():
        if not h.get("starts"):
            out[k] = None
            continue
        comps = []
        if psg.get(k) is not None:
            comps.append((psg[k], 0.6))
        if pfin.get(k) is not None:
            comps.append((pfin[k], 0.4))
        if not comps:
            out[k] = None
            continue
        raw = sum(v * w for v, w in comps) / sum(w for _, w in comps)
        # shrink small samples toward neutral 50
        n = h["starts"]
        shrink = n / (n + 1.5)
        out[k] = 50 + (raw - 50) * shrink
    return out


def recent_form_table(ev: pd.DataFrame, n: int = 7) -> dict:
    """pkey -> recent form summary over last n starts (all tours in PGA logs)."""
    out = {}
    if ev.empty:
        return out
    ev = ev.sort_values("dt", ascending=False)
    for pkey, g in ev.groupby("pkey", sort=False):
        g = g.head(n)
        sgs = g["sg_total"].dropna()
        made = sum(1 for x in g["made_cut"].tolist() if x is True)
        out[pkey] = {
            "starts": int(len(g)),
            "sg_sum": rnd(sgs.sum(), 2) if len(sgs) else None,
            "avg_sg": rnd(sgs.mean(), 2) if len(sgs) else None,
            "made_cuts": int(made),
        }
    return out


# --------------------------------------------------------------------------- schedule
def schedule_events(data_dir: Path, today: date) -> tuple[list[dict], str]:
    sch = read_csv(data_dir / "dg_schedule.csv")
    events = []
    if not sch.empty:
        for _, r in sch.iterrows():
            if str(r.get("tour", "pga")).lower() not in ("pga", "nan", ""):
                continue
            sd = to_date(r.get("start_date"))
            status = str(r.get("status", "")).lower()
            if sd is None:
                continue
            # keep events that have not finished (start within last 4 days = in progress) and not completed
            if status == "completed" and sd < today:
                continue
            if sd + timedelta(days=4) < today:
                continue
            events.append({
                "event_id": r.get("event_id"),
                "event_name": str(r.get("event_name") or "").strip(),
                "course": str(r.get("course") or "").strip(),
                "location": str(r.get("location") or "").strip(),
                "start_date": sd.isoformat(),
                "end_date": (sd + timedelta(days=3)).isoformat(),
                "season": int(num(r.get("season")) or sd.year),
                "status": status or "upcoming",
                "source": "dg_schedule",
            })
    events.sort(key=lambda e: e["start_date"])
    if events:
        return events, "dg_schedule"

    # Off-season fallback: next season PGA events from the pre-tournament preview sheet.
    prev = read_csv(data_dir / "pre_tournament_preview.csv")
    if prev.empty:
        return [], "none"
    known = set()
    if not sch.empty:
        known = {event_key(x) for x in sch["event_name"].dropna()}
    aliases = {"sentry", "sompo championship", "go by raymond james", "sony open hawaii", "sony open in hawaii"}
    rows = []
    for _, r in prev.iterrows():
        fd = to_date(r.get("TOURNAMENT FINISHING DATE"))
        if fd is None or fd < today:
            continue
        name = str(r.get("TOURNAMENT") or "").strip()
        if not name or "TBD" in name.upper():
            continue
        k = event_key(name)
        is_pga = k in known or k in aliases or any(events_match(name, x) for x in (sch["event_name"].dropna() if not sch.empty else []))
        if "bmw pga" in k:
            is_pga = False
        if not is_pga:
            continue
        course = _row_val(r, "COURSE NAME") or ""
        rows.append({
            "event_id": None,
            "event_name": display_name(name),
            "course": display_name(course),
            "location": display_location(_row_val(r, "LOCATION") or ""),
            "start_date": (fd - timedelta(days=3)).isoformat(),
            "end_date": fd.isoformat(),
            "season": int(num(r.get("SEASON")) or fd.year),
            "status": "upcoming",
            "source": "pre_tournament_preview",
            "_preview_row": r,
        })
    rows.sort(key=lambda e: e["start_date"])
    return rows, "pre_tournament_preview"


def field_for_event(data_dir: Path, ev: dict) -> tuple[str, list[int], str]:
    """Return (status, dg_ids, field_event_name)."""
    for fname in ("dg_field.csv", "upcoming_field.csv"):
        df = read_csv(data_dir / fname)
        if df.empty or "event_name" not in df.columns:
            continue
        if "tour" in df.columns:
            df = df[df["tour"].astype(str).str.lower().eq("pga")]
        for en, g in df.groupby("event_name"):
            if not events_match(en, ev["event_name"]):
                continue
            ds = to_date(g.iloc[0].get("date_start")) if "date_start" in g.columns else None
            ev_start = to_date(ev["start_date"])
            if ds and ev_start and abs((ds - ev_start).days) > 10:
                continue
            ids = [int(x) for x in pd.to_numeric(g["dg_id"], errors="coerce").dropna().tolist()] if "dg_id" in g.columns else []
            if len(ids) >= 20:  # guard against partial/placeholder field files
                return "official", ids, str(en)
    return "projected", [], ""


def pre_tournament_probs(data_dir: Path, ev: dict) -> dict:
    df = read_csv(data_dir / "dg_pre_tournament.csv")
    if df.empty or "event_name" not in df.columns:
        return {}
    out = {}
    for en, g in df.groupby("event_name"):
        if events_match(en, ev["event_name"]):
            for _, r in g.iterrows():
                did = num(r.get("dg_id"))
                if did is None:
                    continue
                out[int(did)] = {
                    "win_prob": rnd(r.get("win"), 4),
                    "top10_prob": rnd(r.get("top_10"), 4),
                    "make_cut_prob": rnd(r.get("make_cut"), 4),
                }
            break
    return out


# --------------------------------------------------------------------------- likely field projection
# Projects the golfers most likely to play each upcoming event / Major from the
# season logs (recent attendance, past champions, tour activity) and the rankings.
MAJOR_NAME_RE = re.compile(
    r"^((the )?masters( tournament)?|pga championship|u\.?s\.? open|(the )?open championship)( #\d+)?$", re.I)
SCOTTISH_RE = re.compile(r"scottish open", re.I)

EVENT_ALIAS_GROUPS = [
    {"wm phoenix open", "waste management phoenix open"},
    {"cj cup byron nelson", "byron nelson", "at t byron nelson"},
    {"sentry", "sentry tournament of champions"},
    {"rocket classic", "rocket mortgage classic"},
    {"texas children s houston open", "houston open", "shell houston open", "vivint houston open",
     "cadence bank houston open", "hewlett packard enterprise houston open"},
]

SIGNATURE_RE = re.compile(
    r"sentry|pebble beach|genesis invitational|arnold palmer|players championship|rbc heritage|"
    r"truist|memorial tournament|travelers|cadillac championship|genesis scottish open", re.I)
PLAYOFF_LIMITED_RE = re.compile(
    r"fedex st\.? jude championship|bmw championship|tour championship|hero world challenge", re.I)
OPPOSITE_RE = re.compile(
    r"puerto rico|myrtle beach|barracuda|corales|isco championship|opposite", re.I)
TEAM_RE = re.compile(r"zurich classic|presidents cup|ryder cup", re.I)

FIELD_NOTES = {
    "confirmed": "Confirmed field published for this event.",
    "standard": "Projected likely field based on recent event attendance, active PGA Tour status and 925 rankings.",
    "signature": "Projected likely field for a Signature / limited-field event: top active PGA Tour players, past champions and recent starters.",
    "opposite": "Projected likely field for an opposite-field event: recent starters and active PGA Tour players outside the top tier, who usually play the opposite event.",
    "limited": "Projected likely field for a limited-field event based on recent starters, past champions and 925 rankings.",
    "team": "Projected likely field based on recent event attendance, active PGA Tour status and 925 rankings.",
    "masters": "Projected likely Masters field based on past champions, recent Masters appearances, top-50 925 rankings and recent form.",
    "pga": "Projected likely PGA Championship field based on past champions, recent appearances, top 925 rankings and active PGA Tour winners.",
    "us_open": "Projected likely U.S. Open field based on past champions, recent appearances, top 925 rankings and active tour form.",
    "open": "Projected likely Open Championship field based on past champions, recent appearances, top 925 rankings and leading international players.",
}


def is_major_name(name) -> bool:
    return bool(MAJOR_NAME_RE.match(str(name or "").strip()))


def major_key_for(name) -> str | None:
    s = str(name or "").strip()
    for m in MAJORS:
        if m["event_re"].match(s):
            return m["key"]
    return None


def same_event_family(a, b) -> bool:
    ka, kb = event_key(a), event_key(b)
    if not ka or not kb:
        return False
    # "Genesis Scottish Open" is a different event from "The Genesis Invitational" / "Genesis Open".
    if ("scottish" in ka.split()) != ("scottish" in kb.split()):
        return False
    if events_match(a, b):
        return True
    for grp in EVENT_ALIAS_GROUPS:
        if ka in grp and kb in grp:
            return True
    if is_major_name(a) or is_major_name(b):
        return is_major_name(a) and is_major_name(b) and major_key_for(a) is not None \
            and major_key_for(a) == major_key_for(b)
    return False


def classify_event(name: str, opposite_week: bool = False) -> str:
    s = str(name or "")
    if major_key_for(s) and is_major_name(s):
        return "major"
    if OPPOSITE_RE.search(s):
        return "opposite"
    if PLAYOFF_LIMITED_RE.search(s):
        return "limited"
    if SIGNATURE_RE.search(s):
        return "signature"
    if opposite_week:
        return "opposite"
    if TEAM_RE.search(s):
        return "team"
    return "standard"


def confirmed_field(data_dir: Path, ev: dict) -> tuple[list[dict], str]:
    """Return (rows, field_event_name) for a published field of >= 15 players, else ([], "").
    rows: dicts with dg_id / player_name."""
    ev_id = num(ev.get("event_id"))
    for fname in ("upcoming_field.csv", "dg_field.csv", "dg_field_updates.csv"):
        df = read_csv(data_dir / fname)
        if df.empty or "event_name" not in df.columns:
            continue
        if "tour" in df.columns:
            df = df[df["tour"].astype(str).str.lower().isin(["pga", "nan", ""])]
        for en, g in df.groupby("event_name"):
            id_match = False
            if ev_id is not None and "event_id" in g.columns:
                ids = pd.to_numeric(g["event_id"], errors="coerce").dropna()
                id_match = bool(len(ids)) and int(ids.iloc[0]) == int(ev_id)
            if not id_match and not events_match(en, ev["event_name"]) and not same_event_family(en, ev["event_name"]):
                continue
            ds = to_date(g.iloc[0].get("date_start")) if "date_start" in g.columns else None
            ev_start = to_date(ev.get("start_date"))
            if ds and ev_start and abs((ds - ev_start).days) > 10:
                continue
            rows = []
            for _, r in g.iterrows():
                did = num(r.get("dg_id"))
                rows.append({"dg_id": int(did) if did is not None else None,
                             "player_name": str(r.get("player_name") or "")})
            uniq = {(x["dg_id"], name_key(x["player_name"])) for x in rows}
            if len(uniq) >= 15:
                return rows, str(en)
    return [], ""


class FieldContext:
    """Pre-computed attendance / activity signals shared by every projection."""

    def __init__(self, players: pd.DataFrame, ev_logs: pd.DataFrame, base: dict):
        self.base = base
        self.ev = ev_logs
        self.tour: dict[str, str] = {}
        self.rank: dict[str, int] = {}
        self.owgr: dict[str, int] = {}
        if not players.empty:
            for _, r in players.iterrows():
                k = r["pkey"]
                if not k:
                    continue
                self.tour[k] = str(r.get("primary_tour") or "").upper()
                rk = num(r.get("datagolf_rank"))
                self.rank[k] = int(rk) if rk is not None else 9999
                ow = num(r.get("owgr_rank"))
                if ow is not None:
                    self.owgr[k] = int(ow)
        self.keys = [k for k in base]
        self.max_season = int(ev_logs["season"].max()) if not ev_logs.empty and ev_logs["season"].notna().any() else None
        self._event_cache: dict = {}
        self._activity: dict = {}
        # active-PGA rank: position by 925 ranking among active PGA Tour players
        self.active_rank: dict[str, int] = {}

    # ---- helpers
    def recent_seasons(self, target_season: int | None, n: int = 2) -> list[int]:
        if self.max_season is None:
            return []
        last = self.max_season if target_season is None else min(self.max_season, int(target_season) - 1)
        return [last - i for i in range(n)]

    def event_rows(self, name: str) -> pd.DataFrame:
        if name in self._event_cache:
            return self._event_cache[name]
        if self.ev.empty:
            out = self.ev
        else:
            names = self.ev["event_name"].fillna("").unique()
            matched = {u for u in names if same_event_family(u, name)}
            out = self.ev[self.ev["event_name"].fillna("").isin(matched)]
        self._event_cache[name] = out
        return out

    def activity(self, target_season: int | None) -> dict:
        """pkey -> dict(regular, any, major) start counts over the last 2 seasons."""
        key = target_season
        if key in self._activity:
            return self._activity[key]
        seasons = set(self.recent_seasons(target_season, 2))
        out: dict = {}
        if not self.ev.empty and seasons:
            sub = self.ev[self.ev["season"].isin(seasons)]
            for k, g in sub.groupby("pkey"):
                names = g["event_name"].fillna("").astype(str)
                major = names.map(is_major_name)
                sco = names.map(lambda s: bool(SCOTTISH_RE.search(s)))
                out[k] = {
                    "any": int(len(g)),
                    "major": int(major.sum()),
                    "regular": int((~major & ~sco).sum()),
                    "scottish": int(sco.sum()),
                }
        self._activity[key] = out
        return out

    def is_active_pga(self, k: str, target_season: int | None) -> bool:
        act = self.activity(target_season).get(k) or {}
        if self.tour.get(k) == "PGA" and act.get("regular", 0) >= 3:
            return True
        return act.get("regular", 0) >= 4

    def active_pga_rank(self, target_season: int | None) -> dict:
        cache_key = ("ar", target_season)
        if cache_key in self._activity:
            return self._activity[cache_key]
        act = [k for k in self.keys if self.is_active_pga(k, target_season)]
        act.sort(key=lambda k: self.rank.get(k, 9999))
        res = {k: i + 1 for i, k in enumerate(act)}
        self._activity[cache_key] = res
        return res

    def edition_sizes(self, name: str, target_season: int | None, n: int = 3) -> list[int]:
        rows = self.event_rows(name)
        if rows.empty:
            return []
        sizes = rows.groupby("season")["pkey"].nunique().sort_index()
        if target_season is not None:
            sizes = sizes[sizes.index < target_season]
        # ignore tiny partial editions
        sizes = sizes[sizes >= 10]
        return [int(x) for x in sizes.tail(n).tolist()]


def _median(vals: list[int]) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    m = len(s) // 2
    return float(s[m]) if len(s) % 2 else (s[m - 1] + s[m]) / 2.0


def _attendance(ctx: FieldContext, name: str, target_season: int | None) -> dict:
    """pkey -> dict(seasons_ago set, wins, top10, best)."""
    rows = ctx.event_rows(name)
    out: dict = {}
    if rows.empty:
        return out
    recent = ctx.recent_seasons(target_season, 6)
    if not recent:
        return out
    last = recent[0]
    for _, r in rows.iterrows():
        s = num(r.get("season"))
        if s is None:
            continue
        s = int(s)
        if target_season is not None and s >= target_season:
            continue
        ago = last - s + 1
        k = r["pkey"]
        d = out.setdefault(k, {"ago": set(), "wins": 0, "top10": 0, "best": None})
        if 1 <= ago <= 6:
            d["ago"].add(ago)
        fin = r.get("fin_num")
        if fin is not None and not pd.isna(fin):
            fin = int(fin)
            if fin == 1:
                d["wins"] += 1
            if fin <= 10 and 1 <= ago <= 4:
                d["top10"] += 1
            d["best"] = fin if d["best"] is None else min(d["best"], fin)
    return out


def _years_tag(ago: set) -> str:
    n3 = len([a for a in ago if a <= 3])
    if n3 >= 2:
        return f"{n3}/3 yrs"
    if 1 in ago:
        return "Played Last Year"
    if ago:
        return "Past Starter"
    return ""


def project_event_field(ctx: FieldContext, ev: dict, opposite_week: bool = False) -> dict:
    """Likely field for a regular / Signature / opposite / limited PGA Tour event."""
    name = ev["event_name"]
    season = ev.get("season")
    etype = classify_event(name, opposite_week)
    scottish = bool(SCOTTISH_RE.search(name))
    sizes = ctx.edition_sizes(name, season)
    med = _median(sizes)
    defaults = {"standard": 132, "signature": 72, "opposite": 132, "limited": 50, "team": 80}
    target = int(round(med)) if med else defaults.get(etype, 132)
    if etype == "signature" and med is None:
        target = 72
    target = max(20, min(target, 160))

    att = _attendance(ctx, name, season)
    act = ctx.activity(season)
    arank = ctx.active_pga_rank(season)
    scored = []
    for k in ctx.keys:
        a = att.get(k) or {"ago": set(), "wins": 0, "top10": 0}
        ago = a["ago"]
        ac = act.get(k) or {}
        active = ctx.is_active_pga(k, season)
        recent_here = bool(ago & {1, 2})
        # Eligibility: active PGA Tour players, recent starters at this event, or
        # (Scottish Open only) players who recently played it / are major regulars.
        if not active and not recent_here:
            if scottish and (ago or ac.get("major", 0) >= 2) and ctx.rank.get(k, 9999) <= 150:
                pass
            else:
                continue
        if not active and ctx.tour.get(k) in ("LIV",) and not recent_here:
            continue
        score = 0.0
        w = {1: 40, 2: 30, 3: 17, 4: 9, 5: 4, 6: 2}
        for x in ago:
            score += w.get(x, 0)
        if {1, 2} <= ago:
            score += 18
        if {1, 2, 3} <= ago:
            score += 8
        if a["wins"]:
            score += 22
        score += min(a["top10"], 3) * 5
        if active:
            score += 14
        rk = ctx.rank.get(k, 9999)
        ar = arank.get(k)
        if etype in ("signature", "limited"):
            if ar is not None:
                if ar <= 50:
                    score += 45
                elif ar <= 70:
                    score += 32
                elif ar <= 90:
                    score += 14
                else:
                    score += max(0, 8 - (ar - 90) * 0.1)
            else:
                score += max(0, 20 - rk * 0.1)
        elif etype == "opposite":
            if ar is not None and ar <= 60 and 1 not in ago:
                score -= 35
            elif ar is not None and ar <= 60:
                score -= 10
            if ar is not None and ar > 60:
                score += 14
            score += max(0, 10 - abs(rk - 140) * 0.05)
        else:
            score += max(0.0, 30.0 - rk * 0.12)
            if ar is not None and ar <= 30:
                score += 6
        scored.append((score, rk, k, ago, a, active, ar))
    scored.sort(key=lambda t: (-t[0], t[1]))
    chosen = scored[:target]
    top = chosen[0][0] if chosen else 1.0
    out = {}
    order = []
    for score, rk, k, ago, a, active, ar in chosen:
        if a["wins"]:
            reason = "Past Champ"
        else:
            tag = _years_tag(ago)
            if tag:
                reason = tag
            elif etype in ("signature", "limited") and ar is not None and ar <= 70:
                reason = "Top Active Player"
            elif rk <= 50:
                reason = "Top 50 Ranked"
            else:
                reason = "Likely Starter"
        like = round(max(1.0, min(99.0, 100.0 * score / top)), 1) if top > 0 else 50.0
        out[k] = {"field_likelihood": like, "field_reason": reason}
        order.append(k)
    return {"type": etype, "target": target, "order": order, "players": out,
            "note": FIELD_NOTES.get(etype, FIELD_NOTES["standard"]), "history_sizes": sizes}


def project_major_field(ctx: FieldContext, major_key: str, season: int | None) -> dict:
    m = next(x for x in MAJORS if x["key"] == major_key)
    name = "Masters Tournament" if major_key == "masters" else m["name"]
    sizes = ctx.edition_sizes(name, season)
    med = _median(sizes)
    if major_key == "masters":
        target = int(round(med)) if med else 91
        target = max(85, min(target, 96))
    else:
        target = int(round(med)) if med else 156
        target = max(140, min(target, 156))
    att = _attendance(ctx, name, season)
    # all majors
    all_major_rows = ctx.ev[ctx.ev["event_name"].fillna("").map(is_major_name)] if not ctx.ev.empty else ctx.ev
    recent = ctx.recent_seasons(season, 5)
    last = recent[0] if recent else None
    major_wins_recent: dict = {}
    major_starts_recent: dict = {}
    if last is not None and not all_major_rows.empty:
        for _, r in all_major_rows.iterrows():
            s = num(r.get("season"))
            if s is None or (season is not None and s >= season):
                continue
            ago = last - int(s) + 1
            if not 1 <= ago <= 5:
                continue
            k = r["pkey"]
            major_starts_recent[k] = major_starts_recent.get(k, 0) + 1
            fin = r.get("fin_num")
            if fin is not None and not pd.isna(fin) and int(fin) == 1:
                major_wins_recent[k] = major_wins_recent.get(k, 0) + 1
    # PGA Tour wins in last 2 seasons (active PGA Tour winners)
    tour_wins: dict = {}
    seasons2 = set(ctx.recent_seasons(season, 2))
    if not ctx.ev.empty:
        w = ctx.ev[(ctx.ev["fin_num"] == 1) & ctx.ev["season"].isin(seasons2)]
        for k in w["pkey"]:
            tour_wins[k] = tour_wins.get(k, 0) + 1
    act = ctx.activity(season)

    rank_cut = {"masters": 50, "pga": 100, "us_open": 70, "open": 60}[major_key]
    scored = []
    for k in ctx.keys:
        a = att.get(k) or {"ago": set(), "wins": 0, "top10": 0, "best": None}
        ago = a["ago"]
        rk = ctx.rank.get(k, 9999)
        ow = ctx.owgr.get(k)
        ac = act.get(k) or {}
        past_champ = a["wins"] > 0
        recent_major_champ = major_wins_recent.get(k, 0) > 0
        ms = major_starts_recent.get(k, 0)
        active_any = ac.get("any", 0) >= 1
        top_rank = rk <= rank_cut or (ow is not None and ow <= rank_cut)
        if major_key == "masters":
            eligible = (
                (past_champ and (active_any or rk <= 300))
                or recent_major_champ
                or bool(ago & {1, 2})
                or (top_rank and (active_any or ms > 0 or rk <= 50))
                or (ms >= 3 and rk <= 80)
            )
        else:
            eligible = (
                (past_champ and (active_any or rk <= 300))
                or recent_major_champ
                or bool(ago & {1, 2, 3})
                or (top_rank and (active_any or ms > 0))
                or (tour_wins.get(k, 0) > 0 and ctx.is_active_pga(k, season))
                or (ms >= 2 and rk <= 150)
            )
            if major_key == "open" and ctx.tour.get(k) == "EURO" and rk <= 110 and ac.get("any", 0) >= 1:
                eligible = True
        if not eligible:
            continue
        score = 0.0
        if past_champ:
            score += 60 if major_key == "masters" else 45
        if recent_major_champ:
            score += 30
        wts = {1: 38, 2: 26, 3: 12, 4: 6, 5: 3, 6: 2}
        for x in ago:
            score += wts.get(x, 0)
        if {1, 2} <= ago:
            score += 12
        if a.get("best") is not None and a["best"] <= 12 and (ago & {1, 2, 3}):
            score += 10
        score += min(ms, 8) * 2.5
        score += min(tour_wins.get(k, 0), 3) * 4
        score += max(0.0, 40.0 - rk * (0.5 if major_key == "masters" else 0.25))
        if ow is not None:
            score += max(0.0, 15.0 - ow * 0.15)
        if major_key == "open" and ctx.tour.get(k) == "EURO":
            score += 6
        if not active_any and ms == 0:
            score -= 20
        scored.append((score, rk, k, ago, a, past_champ, recent_major_champ, top_rank))
    scored.sort(key=lambda t: (-t[0], t[1]))
    chosen = scored[:target]
    top = chosen[0][0] if chosen else 1.0
    out, order = {}, []
    for score, rk, k, ago, a, past_champ, rmc, top_rank in chosen:
        if past_champ:
            reason = "Past Champ"
        elif rmc:
            reason = "Recent Major Champ"
        elif len([x for x in ago if x <= 3]) >= 2:
            reason = f"{len([x for x in ago if x <= 3])}x Recent Starter"
        elif 1 in ago:
            reason = "Played Last Year"
        elif top_rank:
            reason = f"Top {rank_cut} Qualifier"
        elif ago:
            reason = "Past Starter"
        else:
            reason = "Likely Starter"
        like = round(max(1.0, min(99.0, 100.0 * score / top)), 1) if top > 0 else 50.0
        out[k] = {"field_likelihood": like, "field_reason": reason}
        order.append(k)
    return {"type": "major", "target": target, "order": order, "players": out,
            "note": FIELD_NOTES[major_key], "history_sizes": sizes}


# --------------------------------------------------------------------------- build
def course_history_for(ev_logs: pd.DataFrame, course: str, event_name: str) -> pd.DataFrame:
    if ev_logs.empty:
        return ev_logs
    courses = split_courses(course)
    mask_course = pd.Series(False, index=ev_logs.index)
    if courses:
        uniq = ev_logs["course_name"].fillna("").unique()
        matched = set()
        for u in uniq:
            for part in split_courses(u):
                if any(courses_match(c, part) for c in courses):
                    matched.add(u)
                    break
        mask_course = ev_logs["course_name"].fillna("").isin(matched)
    # event-name match catches renamed course strings for the same event
    uniq_ev = ev_logs["event_name"].fillna("").unique()
    ev_matched = {u for u in uniq_ev if events_match(u, event_name)}
    mask_event = ev_logs["event_name"].fillna("").isin(ev_matched)
    return ev_logs[mask_course | mask_event]


def build_golfer_base(players: pd.DataFrame, book: StatBook) -> dict:
    base = {}
    for _, r in players.iterrows():
        k = r["pkey"]
        if not k:
            continue
        did = num(r.get("dg_id"))
        base[k] = {
            "name": str(r.get("player_name") or ""),
            "dg_id": int(did) if did is not None else None,
            "dg_rank": int(r["datagolf_rank"]) if num(r.get("datagolf_rank")) is not None else None,
            "country": _row_val(r, "country"),
            "owgr": int(num(r.get("owgr_rank"))) if num(r.get("owgr_rank")) is not None else None,
            "sg": {c: rnd(book.get(k, c), 3 if c != "driving_dist" else 1) for c in
                   ["sg_total", "sg_ott", "sg_app", "sg_arg", "sg_putt", "driving_dist", "driving_acc"]},
        }
    return base


def weighted_stat_fit(pool: list[str], weights: list[tuple[str, float, bool]], pct_cache: dict, book: StatBook) -> dict:
    out = {k: 0.0 for k in pool}
    wsum = {k: 0.0 for k in pool}
    for metric, w, lower in weights:
        ck = (metric, lower)
        if ck not in pct_cache:
            pct_cache[ck] = metric_percentiles(book, pct_cache["_pool"], metric, lower)
        pct = pct_cache[ck]
        for k in pool:
            v = pct.get(k)
            if v is None:
                continue
            out[k] += v * w
            wsum[k] += w
    return {k: (out[k] / wsum[k] if wsum[k] > 0 else None) for k in pool}


def fit_blend(components: dict, weights: dict) -> float:
    tot = 0.0
    ws = 0.0
    for key, w in weights.items():
        v = components.get(key)
        if v is None:
            v = 50.0 if key in ("course_history", "major_history", "all_majors") else 35.0
        tot += v * w
        ws += w
    return round(tot / ws, 1) if ws else 0.0


def build(data_dir: Path, today: date, max_events: int, top_n: int, major_top_n: int) -> tuple[dict, dict]:
    print("Loading players…")
    players = load_players(data_dir)
    season = load_season_stats(data_dir)
    book = StatBook(players, season)
    print(f"  players: {len(players)}  season stats: {len(season)}")
    print("Loading PGA season logs…")
    logs = load_logs(data_dir)
    ev_logs = event_level(logs)
    print(f"  rounds: {len(logs)}  player-events: {len(ev_logs)}")
    recent = recent_form_table(ev_logs, 7)
    preview = read_csv(data_dir / "pre_tournament_preview.csv")
    meta = read_csv(data_dir / "course_metadata.csv")

    base = build_golfer_base(players, book)
    fctx = FieldContext(players, ev_logs, base)
    ranked = [k for k in players["pkey"].tolist() if k] if "pkey" in players.columns else []
    dgid_to_key = {base[k]["dg_id"]: k for k in base if base[k]["dg_id"] is not None}

    # reference pool for percentiles: top 150 ranked golfers (stable scale across events)
    ref_pool = ranked[:150]
    rf_metric = {k: (recent.get(k) or {}).get("sg_sum") for k in ref_pool}
    rf_pct_ref = percentile_scores(rf_metric)
    skill_metric = {k: book.get(k, "sg_total") for k in ref_pool}
    skill_pct_ref = percentile_scores(skill_metric)
    # extend percentiles to everyone via rank position on reference distribution
    def pct_against_ref(metric_fn, ref_pct_unused, keys, lower=False):
        ref_vals = sorted([metric_fn(k) for k in ref_pool if metric_fn(k) is not None])
        out = {}
        for k in keys:
            v = metric_fn(k)
            if v is None or not ref_vals:
                out[k] = None
                continue
            below = sum(1 for x in ref_vals if x < v)
            equal = sum(1 for x in ref_vals if x == v)
            out[k] = (below + 0.5 * equal) / len(ref_vals) * 100.0
        return out

    generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    # ---------------- upcoming events
    events, sched_source = schedule_events(data_dir, today)
    all_events = list(events)
    events = events[:max_events]
    print(f"Upcoming events: {len(events)} (source={sched_source})")
    up_events = []
    for ev in events:
        prow = ev.pop("_preview_row", None)
        if prow is None:
            prow = find_preview_row(preview, ev["event_name"], ev["course"], ev.get("season"))
            if prow is None:
                prow = find_preview_row(preview, ev["event_name"], ev["course"])
        mrow = find_metadata_row(meta, ev["event_name"], ev["course"] or (_row_val(prow, "COURSE NAME") or ""))
        course = ev["course"] or (_row_val(prow, "COURSE NAME") or "") or (_row_val(mrow, "course_name") or "")
        prof = course_profile(prow, mrow)
        labels = key_stat_labels(prow, mrow)
        weights = upcoming_weights(labels, prof)
        field_rows, field_event = confirmed_field(data_dir, ev)
        field_meta: dict = {}
        proj_size = None
        if field_rows:
            status = "official"
            pool = []
            for fr in field_rows:
                k = dgid_to_key.get(fr["dg_id"]) if fr["dg_id"] is not None else None
                if k is None:
                    k = name_key(fr["player_name"])
                if k in base and k not in pool:
                    pool.append(k)
            pool = sorted(pool, key=lambda k: base[k]["dg_rank"] or 9999)
            for k in pool:
                field_meta[k] = {"field_likelihood": 100.0, "field_reason": "Confirmed"}
            proj_size = len(pool)
            ftype = "confirmed"
            fnote = FIELD_NOTES["confirmed"]
        else:
            status = "projected"
        if status == "projected" or not pool:
            status = "projected"
            mk = major_key_for(ev["event_name"]) if is_major_name(ev["event_name"]) else None
            if mk:
                proj = project_major_field(fctx, mk, ev.get("season"))
            else:
                sd = to_date(ev["start_date"])
                opp = False
                for other in all_events:
                    if other is ev or other.get("start_date") != ev["start_date"]:
                        continue
                    if classify_event(other["event_name"]) in ("major", "signature", "limited"):  
                        opp = True
                proj = project_event_field(fctx, ev, opp)
            order = proj["order"]
            cap = max(top_n, 0)
            pool = order[:cap] if cap else order
            field_meta = proj["players"]
            proj_size = len(order)
            ftype = proj["type"]
            fnote = proj["note"]
        if not pool:
            pool = ranked[:top_n]
            proj_size = len(pool)
        probs = pre_tournament_probs(data_dir, ev) if status == "official" else {}

        ch_logs = course_history_for(ev_logs, course, ev["event_name"])
        hists = {}
        for k in pool:
            hists[k] = summarize_history(ch_logs[ch_logs["pkey"] == k]) if not ch_logs.empty else {"starts": 0}
        hist_scores = combine_history_scores(hists)

        pct_cache = {"_pool": ref_pool}
        stat_fit = weighted_stat_fit(pool, [(w["metric"], w["w"], w["lower_better"]) for w in weights], pct_cache, book)
        rf_pct = pct_against_ref(lambda k: (recent.get(k) or {}).get("sg_sum"), rf_pct_ref, pool)
        sk_pct = pct_against_ref(lambda k: book.get(k, "sg_total"), skill_pct_ref, pool)

        golfers = []
        for k in pool:
            b = base[k]
            comps = {"skill": sk_pct.get(k), "stat_fit": stat_fit.get(k),
                     "course_history": hist_scores.get(k), "recent_form": rf_pct.get(k)}
            g = {
                "name": b["name"],
                "dg_rank": b["dg_rank"],
                "fit_score": fit_blend(comps, UPCOMING_FIT_WEIGHTS),
                "stat_fit_score": rnd(stat_fit.get(k), 1),
                "course_history": hists[k],
                "recent_form": recent.get(k) or {"starts": 0},
            }
            g.update(b["sg"])
            if b["dg_id"] in probs:
                g.update(probs[b["dg_id"]])
            if k in field_meta:
                g.update(field_meta[k])
            golfers.append(g)
        golfers.sort(key=lambda g: (-g["fit_score"], g["dg_rank"] or 9999))

        up_events.append({
            "event_name": ev["event_name"],
            "start_date": ev["start_date"],
            "end_date": ev["end_date"],
            "season": ev.get("season"),
            "course": course,
            "location": ev.get("location") or prof.get("location"),
            "schedule_source": ev.get("source"),
            "course_profile": prof,
            "key_stats": [{"label": w["label"], "metric": w["metric"], "weight": round(w["w"], 3)} for w in weights],
            "field_status": status,
            "field_status_label": "Confirmed Field" if status == "official" else "Likely Field",
            "field_type": ftype,
            "field_note": fnote,
            "field_event_name": field_event or None,
            "field_size": len(pool),
            "projected_field_size": proj_size,
            "has_probs": bool(probs),
            "golfers": golfers,
        })
        print(f"  {ev['event_name']} | {course} | field={status} ({len(pool)}) | golfers={len(golfers)}")

    upcoming = {
        "generated_at": generated_at,
        "as_of": today.isoformat(),
        "schedule_source": sched_source,
        "fit_weights": UPCOMING_FIT_WEIGHTS,
        "notes": {
            "fit_score": "0-100 Cheat Sheet-style blend of 925 Model skill, course key-stat fit, course history and last-7-start form.",
            "field_status": "official = confirmed field published for this event; projected = 925 likely-field projection.",
            "likely_field": "Likely fields are projected from recent attendance at the event, past champions, active PGA Tour status and 925 rankings; Signature, opposite-field and limited-field events are calibrated separately.",
        },
        "events": up_events,
    }

    # ---------------- majors
    majors_out = []
    sched = read_csv(data_dir / "dg_schedule.csv")
    major_mask_cache = {}
    if not ev_logs.empty:
        ev_names = ev_logs["event_name"].fillna("").astype(str)
        all_major_mask = pd.Series(False, index=ev_logs.index)
        for m in MAJORS:
            msk = ev_names.map(lambda s, rx=m["event_re"]: bool(rx.match(s.strip())))
            # Masters must not catch other "Masters" events; regex anchored handles it.
            major_mask_cache[m["key"]] = msk
            all_major_mask |= msk
        major_mask_cache["_all"] = all_major_mask

    for m in MAJORS:
        # venue: next edition from preview (future), else schedule, else default
        venue_row = None
        season_year = None
        end_date = None
        if not preview.empty:
            fut = []
            for _, r in preview.iterrows():
                nm = str(r.get("TOURNAMENT") or "").strip()
                if m["event_re"].match(nm):
                    fd = to_date(r.get("TOURNAMENT FINISHING DATE"))
                    if fd and fd >= today - timedelta(days=4):
                        fut.append((fd, r))
            if fut:
                fut.sort(key=lambda x: x[0])
                end_date, venue_row = fut[0]
                season_year = int(num(venue_row.get("SEASON")) or end_date.year)
        course = _row_val(venue_row, "COURSE NAME") or ""
        location = _row_val(venue_row, "LOCATION") or ""
        start_date = (end_date - timedelta(days=3)).isoformat() if end_date else None
        sched_status = None
        if not sched.empty:
            for _, r in sched.iterrows():
                if m["event_re"].match(str(r.get("event_name") or "").strip()):
                    sd = to_date(r.get("start_date"))
                    if sd and sd + timedelta(days=4) >= today and not course:
                        course = str(r.get("course") or "")
                        location = str(r.get("location") or "")
                        start_date = sd.isoformat()
                        end_date = sd + timedelta(days=3)
                        season_year = int(num(r.get("season")) or sd.year)
                    sched_status = str(r.get("status") or "")
        if not course:
            course = m["default_course"]
        mrow = find_metadata_row(meta, m["name"], course)
        prof = course_profile(venue_row, mrow)
        sheet_labels = key_stat_labels(venue_row, mrow)

        ev_stub = {"event_name": m["name"] if m["key"] != "masters" else "Masters Tournament",
                   "start_date": start_date or today.isoformat()}
        field_rows, field_event = confirmed_field(data_dir, ev_stub)
        field_meta = {}
        if field_rows:
            status = "official"
            pool = []
            for fr in field_rows:
                k = dgid_to_key.get(fr["dg_id"]) if fr["dg_id"] is not None else None
                if k is None:
                    k = name_key(fr["player_name"])
                if k in base and k not in pool:
                    pool.append(k)
            pool = sorted(pool, key=lambda k: base[k]["dg_rank"] or 9999)
            for k in pool:
                field_meta[k] = {"field_likelihood": 100.0, "field_reason": "Confirmed"}
            proj_size = len(pool)
            fnote = FIELD_NOTES["confirmed"]
        else:
            status = "projected"
            pool = []
        if not pool:
            status = "projected"
            proj = project_major_field(fctx, m["key"], season_year)
            pool = list(proj["order"])
            field_meta = proj["players"]
            proj_size = len(pool)
            fnote = proj["note"]
        if not pool:
            pool = ranked[:major_top_n]
            proj_size = len(pool)
            fnote = FIELD_NOTES[m["key"]]
        probs = pre_tournament_probs(data_dir, ev_stub) if status == "official" else {}

        mlogs = ev_logs[major_mask_cache.get(m["key"], pd.Series(False, index=ev_logs.index))] if not ev_logs.empty else ev_logs
        alllogs = ev_logs[major_mask_cache.get("_all", pd.Series(False, index=ev_logs.index))] if not ev_logs.empty else ev_logs
        vlogs = course_history_for(mlogs, course, "") if course else mlogs.iloc[0:0]
        mh, ah, vh = {}, {}, {}
        for k in pool:
            mh[k] = summarize_history(mlogs[mlogs["pkey"] == k]) if not mlogs.empty else {"starts": 0}
            ah[k] = summarize_history(alllogs[alllogs["pkey"] == k]) if not alllogs.empty else {"starts": 0}
            vh[k] = summarize_history(vlogs[vlogs["pkey"] == k]) if not vlogs.empty else {"starts": 0}
        mh_scores = combine_history_scores(mh)
        ah_scores = combine_history_scores(ah)

        weights = [(metric, w, metric in LOWER_BETTER_METRICS) for metric, w in m["weights"].items()]
        pct_cache = {"_pool": ref_pool}
        stat_fit = weighted_stat_fit(pool, weights, pct_cache, book)
        rf_pct = pct_against_ref(lambda k: (recent.get(k) or {}).get("sg_sum"), rf_pct_ref, pool)
        sk_pct = pct_against_ref(lambda k: book.get(k, "sg_total"), skill_pct_ref, pool)

        golfers = []
        for k in pool:
            b = base[k]
            comps = {"skill": sk_pct.get(k), "stat_fit": stat_fit.get(k), "major_history": mh_scores.get(k),
                     "all_majors": ah_scores.get(k), "recent_form": rf_pct.get(k)}
            g = {
                "name": b["name"],
                "dg_rank": b["dg_rank"],
                "fit_score": fit_blend(comps, MAJORS_FIT_WEIGHTS),
                "key_stat_fit": rnd(stat_fit.get(k), 1),
                "major_course_history": mh[k],
                "major_history_score": rnd(mh_scores.get(k), 1),
                "venue_history": vh[k],
                "all_majors_history": ah[k],
                "all_majors_score": rnd(ah_scores.get(k), 1),
                "recent_form": recent.get(k) or {"starts": 0},
                "recent_form_score": rnd(rf_pct.get(k), 1),
            }
            g.update(b["sg"])
            if b["dg_id"] in probs:
                g.update(probs[b["dg_id"]])
            if k in field_meta:
                g.update(field_meta[k])
            golfers.append(g)
        golfers.sort(key=lambda g: (-g["fit_score"], g["dg_rank"] or 9999))
        for i, g in enumerate(golfers, 1):
            g["fit_rank"] = i
        wtot = sum(m["weights"].values())
        editions = []
        if not mlogs.empty:
            eds = mlogs.groupby([mlogs["dt"].dt.year, "course_name"]).size().reset_index()
            for _, r in eds.sort_values("dt", ascending=False).iterrows():
                if pd.notna(r["dt"]):
                    editions.append({"year": int(r["dt"]), "course": str(r["course_name"])})
        majors_out.append({
            "key": m["key"],
            "name": m["name"],
            "season": season_year,
            "start_date": start_date,
            "end_date": end_date.isoformat() if end_date else None,
            "course": display_name(course),
            "location": display_location(location),
            "course_profile": prof,
            "key_stats": [{"label": STAT_LABELS.get(metric, metric), "metric": metric, "weight": round(w / wtot, 3)}
                          for metric, w in m["weights"].items()],
            "cheat_sheet_key_stats": sheet_labels,
            "field_status": status,
            "field_status_label": "Confirmed Field" if status == "official" else "Likely Field",
            "field_type": "major",
            "field_note": fnote,
            "field_event_name": field_event or None,
            "field_size": len(pool),
            "projected_field_size": proj_size,
            "has_probs": bool(probs),
            "past_editions": editions[:10],
            "golfers": golfers,
        })
        print(f"  {m['name']} | {course} | field={status} ({len(pool)}) | major starts logged={len(mlogs)}")

    majors = {
        "generated_at": generated_at,
        "as_of": today.isoformat(),
        "fit_weights": MAJORS_FIT_WEIGHTS,
        "notes": {
            "fit_score": "0-100 blend of 925 Model skill, Major key-stat fit, history at this Major, history across all Majors and last-7-start form.",
            "major_course_history": "Player's record in this Major (all venues).",
            "venue_history": "Player's record at the upcoming venue of this Major.",
        },
        "majors": majors_out,
    }
    return upcoming, majors



# --------------------------------------------------------------------------- other tours (DP World Tour / Korn Ferry Tour)
OTHER_TOURS = {
    "euro": {
        "label": "DP World Tour",
        "primary": "EURO",
        "preview": "pre_tournament_preview_euro.csv",
        "stats": ("dp_world_season_stats.csv", "pga_season_stats.csv", "korn_ferry_season_stats.csv"),
        "out": "upcoming_event_previews_euro.json",
        "default_field": 132,
    },
    "kft": {
        "label": "Korn Ferry Tour",
        "primary": "KFT",
        "preview": "pre_tournament_preview_kft.csv",
        "stats": ("korn_ferry_season_stats.csv", "pga_season_stats.csv", "dp_world_season_stats.csv"),
        "out": "upcoming_event_previews_kft.json",
        "default_field": 144,
    },
}
OTHER_FIELD_NOTES = {
    "euro": "Projected likely field based on recent attendance at this event, past champions, DP World Tour membership and recent DP World Tour starts, and 925 rankings.",
    "kft": "Projected likely field based on recent attendance at this event, past champions, Korn Ferry Tour membership and recent Korn Ferry Tour starts, and 925 rankings.",
}
NON_EVENT_RE = re.compile(r"qualifying|q-school|tour school", re.I)


def load_other_logs(data_dir: Path, tour: str) -> pd.DataFrame:
    """Round-level season logs for one non-PGA tour (euro / kft) from the *_OTHER.csv files."""
    files = sorted(glob.glob(str(data_dir / "pga_tour_player_logs_*_OTHER.csv")))
    frames = []
    for f in files:
        try:
            df = read_csv(Path(f), usecols=lambda c: c in LOG_COLS)
        except Exception as e:  # pragma: no cover
            print(f"  skip {Path(f).name}: {e}")
            continue
        if df.empty or "tour" not in df.columns:
            continue
        df = df[df["tour"].astype(str).str.lower().eq(tour)]
        if not df.empty:
            frames.append(df)
    if not frames:
        return pd.DataFrame(columns=LOG_COLS)
    return pd.concat(frames, ignore_index=True)


def load_tour_season_stats(data_dir: Path, files: tuple) -> dict:
    out: dict = {}
    for fname in files:
        df = read_csv(data_dir / fname)
        if df.empty or "player" not in df.columns:
            continue
        for _, r in df.iterrows():
            k = name_key(r.get("player"))
            if k and k not in out:
                out[k] = {c: num(r.get(c)) for c in df.columns}
    return out


def other_tour_schedule_events(data_dir: Path, tour: str, today: date) -> tuple[list[dict], str]:
    cfg = OTHER_TOURS[tour]
    events: list[dict] = []
    sch = read_csv(data_dir / "dg_schedule.csv")
    if not sch.empty and "tour" in sch.columns:
        for _, r in sch.iterrows():
            if str(r.get("tour", "")).strip().lower() != tour:
                continue
            sd = to_date(r.get("start_date"))
            status = str(r.get("status", "")).lower()
            name = str(r.get("event_name") or "").strip()
            if sd is None or not name or NON_EVENT_RE.search(name):
                continue
            if status == "completed" and sd < today:
                continue
            if sd + timedelta(days=4) < today:
                continue
            events.append({
                "event_id": r.get("event_id"),
                "event_name": display_name(name),
                "course": str(r.get("course") or "").strip(),
                "location": str(r.get("location") or "").strip(),
                "start_date": sd.isoformat(),
                "end_date": (sd + timedelta(days=3)).isoformat(),
                "season": int(num(r.get("season")) or sd.year),
                "status": status or "upcoming",
                "source": "dg_schedule",
            })
    if events:
        events.sort(key=lambda e: e["start_date"])
        return events, "dg_schedule"

    prev = read_csv(data_dir / cfg["preview"])
    if prev.empty:
        return [], "none"
    rows = []
    for _, r in prev.iterrows():
        fd = to_date(r.get("TOURNAMENT FINISHING DATE"))
        if fd is None or fd < today:
            continue
        name = str(r.get("TOURNAMENT") or "").strip()
        if not name or "TBD" in name.upper() or NON_EVENT_RE.search(name):
            continue
        rows.append({
            "event_id": None,
            "event_name": display_name(name),
            "course": display_name(_row_val(r, "COURSE NAME") or ""),
            "location": display_location(_row_val(r, "LOCATION") or ""),
            "start_date": (fd - timedelta(days=3)).isoformat(),
            "end_date": fd.isoformat(),
            "season": int(num(r.get("SEASON")) or fd.year),
            "status": "upcoming",
            "source": "pre_tournament_preview",
            "_preview_row": r,
        })
    rows.sort(key=lambda e: e["start_date"])
    return rows, ("pre_tournament_preview" if rows else "none")


class TourFieldContext:
    """Attendance / activity signals for DP World Tour or Korn Ferry Tour projections."""

    def __init__(self, players: pd.DataFrame, ev_logs: pd.DataFrame, base: dict, primary: str):
        self.ev = ev_logs
        self.primary = primary
        self.tour: dict[str, str] = {}
        self.rank: dict[str, int] = {}
        if not players.empty:
            for _, r in players.iterrows():
                k = r["pkey"]
                if not k:
                    continue
                self.tour[k] = str(r.get("primary_tour") or "").upper()
                rk = num(r.get("datagolf_rank"))
                self.rank[k] = int(rk) if rk is not None else 9999
        self.keys = [k for k in base]
        self.max_season = int(ev_logs["season"].max()) if not ev_logs.empty and ev_logs["season"].notna().any() else None
        self._event_cache: dict = {}
        self._starts: dict = {}

    def recent_seasons(self, target_season: int | None, n: int = 2) -> list[int]:
        if self.max_season is None:
            return []
        # The target season's edition has not been played yet, so "last year" is the
        # season before it (the target season may already hold earlier events).
        last = self.max_season if target_season is None else min(self.max_season, int(target_season) - 1)
        return [last - i for i in range(n)]

    def event_rows(self, name: str) -> pd.DataFrame:
        if name in self._event_cache:
            return self._event_cache[name]
        if self.ev.empty:
            out = self.ev
        else:
            names = self.ev["event_name"].fillna("").unique()
            matched = {u for u in names if same_event_family(u, name) or events_match(u, name)}
            out = self.ev[self.ev["event_name"].fillna("").isin(matched)]
        self._event_cache[name] = out
        return out

    def starts(self, target_season: int | None) -> dict:
        if target_season in self._starts:
            return self._starts[target_season]
        seasons = set(self.recent_seasons(target_season, 2))
        out: dict = {}
        if not self.ev.empty and seasons:
            sub = self.ev[self.ev["season"].isin(seasons)]
            out = {k: int(len(g)) for k, g in sub.groupby("pkey")}
        self._starts[target_season] = out
        return out

    def is_tour_regular(self, k: str, target_season: int | None) -> bool:
        st = self.starts(target_season).get(k, 0)
        if self.tour.get(k) == self.primary and st >= 2:
            return True
        return st >= 5

    def edition_sizes(self, name: str, target_season: int | None, n: int = 3) -> list[int]:
        rows = self.event_rows(name)
        if rows.empty:
            return []
        sizes = rows.groupby("season")["pkey"].nunique().sort_index()
        sizes = sizes[sizes >= 10]
        return [int(x) for x in sizes.tail(n).tolist()]


def project_other_tour_field(ctx: TourFieldContext, ev: dict, tour: str) -> dict:
    name = ev["event_name"]
    season = ev.get("season")
    sizes = ctx.edition_sizes(name, season)
    med = _median(sizes)
    target = int(round(med)) if med else OTHER_TOURS[tour]["default_field"]
    target = max(20, min(target, 160))

    # attendance: reuse PGA helper (it relies only on event_rows / recent_seasons)
    att = _attendance(ctx, name, season)
    starts = ctx.starts(season)
    scored = []
    for k in ctx.keys:
        a = att.get(k) or {"ago": set(), "wins": 0, "top10": 0}
        ago = a["ago"]
        regular = ctx.is_tour_regular(k, season)
        st = starts.get(k, 0)
        recent_here = bool(ago & {1, 2})
        if not regular and not recent_here and not (st >= 2 and ago):
            continue
        score = 0.0
        w = {1: 40, 2: 30, 3: 17, 4: 9, 5: 4, 6: 2}
        for x in ago:
            score += w.get(x, 0)
        if {1, 2} <= ago:
            score += 18
        if {1, 2, 3} <= ago:
            score += 8
        if a["wins"]:
            score += 22
        score += min(a["top10"], 3) * 5
        if regular:
            score += 14
        score += min(st, 20) * 0.8
        rk = ctx.rank.get(k, 9999)
        score += max(0.0, 30.0 - rk * 0.12)
        if ctx.tour.get(k) == ctx.primary:
            score += 6
        scored.append((score, rk, k, ago, a, regular))
    scored.sort(key=lambda t: (-t[0], t[1]))
    chosen = scored[:target]
    top = chosen[0][0] if chosen else 1.0
    out, order = {}, []
    tour_short = "DP World Tour" if tour == "euro" else "Korn Ferry Tour"
    for score, rk, k, ago, a, regular in chosen:
        if a["wins"]:
            reason = "Past Champ"
        else:
            tag = _years_tag(ago)
            if tag:
                reason = tag
            elif regular:
                reason = tour_short + " Regular"
            elif rk <= 50:
                reason = "Top 50 Ranked"
            else:
                reason = "Likely Starter"
        like = round(max(1.0, min(99.0, 100.0 * score / top)), 1) if top > 0 else 50.0
        out[k] = {"field_likelihood": like, "field_reason": reason}
        order.append(k)
    return {"type": tour, "target": target, "order": order, "players": out,
            "note": OTHER_FIELD_NOTES[tour], "history_sizes": sizes}


def build_other_tour(data_dir: Path, tour: str, today: date, max_events: int, top_n: int,
                     players: pd.DataFrame | None = None) -> dict:
    cfg = OTHER_TOURS[tour]
    if players is None:
        players = load_players(data_dir)
    season_stats = load_tour_season_stats(data_dir, cfg["stats"])
    book = StatBook(players, season_stats)
    logs = load_other_logs(data_dir, tour)
    ev_logs = event_level(logs)
    recent = recent_form_table(ev_logs, 7)
    preview = read_csv(data_dir / cfg["preview"])
    meta = read_csv(data_dir / "course_metadata.csv")
    base = build_golfer_base(players, book)
    ctx = TourFieldContext(players, ev_logs, base, cfg["primary"])
    ranked = [k for k in players["pkey"].tolist() if k] if "pkey" in players.columns else []
    tour_ranked = [k for k in ranked if ctx.tour.get(k) == cfg["primary"]]
    ref_pool = (tour_ranked + [k for k in ranked[:150] if k not in set(tour_ranked)])[:150] or ranked[:150]

    def pct_against_ref(metric_fn, keys):
        ref_vals = sorted([metric_fn(k) for k in ref_pool if metric_fn(k) is not None])
        out = {}
        for k in keys:
            v = metric_fn(k)
            if v is None or not ref_vals:
                out[k] = None
                continue
            below = sum(1 for x in ref_vals if x < v)
            equal = sum(1 for x in ref_vals if x == v)
            out[k] = (below + 0.5 * equal) / len(ref_vals) * 100.0
        return out

    events, sched_source = other_tour_schedule_events(data_dir, tour, today)
    events = events[:max_events]
    print(f"{cfg['label']} upcoming events: {len(events)} (source={sched_source}); log player-events={len(ev_logs)}")
    out_events = []
    for ev in events:
        prow = ev.pop("_preview_row", None)
        if prow is None:
            prow = find_preview_row(preview, ev["event_name"], ev["course"], ev.get("season"))
            if prow is None:
                prow = find_preview_row(preview, ev["event_name"], ev["course"])
        mrow = find_metadata_row(meta, ev["event_name"], ev["course"] or (_row_val(prow, "COURSE NAME") or ""))
        course = ev["course"] or (_row_val(prow, "COURSE NAME") or "") or (_row_val(mrow, "course_name") or "")
        prof = course_profile(prow, mrow)
        labels = key_stat_labels(prow, mrow)
        weights = upcoming_weights(labels, prof)

        proj = project_other_tour_field(ctx, ev, tour)
        order = proj["order"]
        pool = order[:top_n] if top_n else order
        if not pool:
            pool = tour_ranked[:top_n] or ranked[:top_n]
        field_meta = proj["players"]

        ch_logs = course_history_for(ev_logs, course, ev["event_name"])
        hists = {k: (summarize_history(ch_logs[ch_logs["pkey"] == k]) if not ch_logs.empty else {"starts": 0}) for k in pool}
        hist_scores = combine_history_scores(hists)
        pct_cache = {"_pool": ref_pool}
        stat_fit = weighted_stat_fit(pool, [(w["metric"], w["w"], w["lower_better"]) for w in weights], pct_cache, book)
        rf_pct = pct_against_ref(lambda k: (recent.get(k) or {}).get("sg_sum"), pool)
        sk_pct = pct_against_ref(lambda k: book.get(k, "sg_total"), pool)

        golfers = []
        for k in pool:
            if k not in base:
                continue
            b = base[k]
            comps = {"skill": sk_pct.get(k), "stat_fit": stat_fit.get(k),
                     "course_history": hist_scores.get(k), "recent_form": rf_pct.get(k)}
            g = {
                "name": b["name"],
                "dg_rank": b["dg_rank"],
                "fit_score": fit_blend(comps, UPCOMING_FIT_WEIGHTS),
                "stat_fit_score": rnd(stat_fit.get(k), 1),
                "course_history": hists[k],
                "recent_form": recent.get(k) or {"starts": 0},
            }
            # Two decimals matches the preview's SG display and keeps the lazy-loaded
            # tour file under the 500 KB payload budget.
            g.update({sk: (round(sv, 2) if isinstance(sv, float) else sv) for sk, sv in b["sg"].items()})
            if k in field_meta:
                g.update(field_meta[k])
            golfers.append(g)
        golfers.sort(key=lambda g: (-g["fit_score"], g["dg_rank"] or 9999))
        out_events.append({
            "event_name": ev["event_name"],
            "start_date": ev["start_date"],
            "end_date": ev["end_date"],
            "season": ev.get("season"),
            "course": course,
            "location": ev.get("location") or prof.get("location"),
            "schedule_source": ev.get("source"),
            "course_profile": prof,
            "key_stats": [{"label": w["label"], "metric": w["metric"], "weight": round(w["w"], 3)} for w in weights],
            "field_status": "projected",
            "field_status_label": "Likely Field",
            "field_type": tour,
            "field_note": proj["note"],
            "field_event_name": None,
            "field_size": len(golfers),
            "projected_field_size": len(order) or len(golfers),
            "has_probs": False,
            "golfers": golfers,
        })
        print(f"  {ev['event_name']} | {course} | likely field={len(order)} | shown={len(golfers)}")

    label = cfg["label"]
    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "as_of": today.isoformat(),
        "tour": tour,
        "tour_label": label,
        "schedule_source": sched_source,
        "fit_weights": UPCOMING_FIT_WEIGHTS,
        "notes": {
            "fit_score": "0-100 Cheat Sheet-style blend of 925 Model skill, course key-stat fit, course history and last-7-start form.",
            "likely_field": OTHER_FIELD_NOTES[tour],
            "empty": f"No upcoming {label} events are scheduled right now. Previews appear automatically when the next {label} schedule is published.",
        },
        "events": out_events,
    }

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data-dir", default=str(DATA))
    ap.add_argument("--today", default=None, help="Override today's date (YYYY-MM-DD)")
    ap.add_argument("--max-events", type=int, default=12)
    ap.add_argument("--top-n", type=int, default=100)
    ap.add_argument("--major-top-n", type=int, default=100)
    args = ap.parse_args(argv)
    data_dir = Path(args.data_dir)
    today = to_date(args.today) if args.today else datetime.now(timezone.utc).date()
    try:
        upcoming, majors = build(data_dir, today, args.max_events, args.top_n, args.major_top_n)
    except Exception as e:
        print(f"ERROR building previews: {e}", file=sys.stderr)
        raise
    n1 = write_json_atomic(data_dir / UPCOMING_OUT, upcoming)
    n2 = write_json_atomic(data_dir / MAJORS_OUT, majors)
    print(f"Wrote {UPCOMING_OUT}: {n1/1024:.1f} KB, events={len(upcoming['events'])}")
    print(f"Wrote {MAJORS_OUT}: {n2/1024:.1f} KB, majors={len(majors['majors'])}")
    # DP World Tour / Korn Ferry Tour previews: separate lazy-loaded files so the
    # PGA upcoming_event_previews.json stays untouched. Never fail the PGA build.
    for tour in ("euro", "kft"):
        try:
            payload = build_other_tour(data_dir, tour, today, args.max_events, args.top_n)
            n = write_json_atomic(data_dir / OTHER_TOURS[tour]["out"], payload)
            print(f"Wrote {OTHER_TOURS[tour]['out']}: {n/1024:.1f} KB, events={len(payload['events'])}")
        except Exception as e:
            print(f"  [warn] {tour} previews skipped: {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
