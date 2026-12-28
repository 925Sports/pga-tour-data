#!/usr/bin/env python3
"""Build the weekly slate CSVs for the Fantasy Golf Hub from Data Golf + pga-props-data.

Primary sources (no Google Sheets):
  - data/dg_dfs_projections.csv (+ data/dg_field_updates -> data/dg_field.csv)
        -> data/dk_salaries.csv, data/fantasy_points.csv
  - data/dg_outrights.csv (+ data/dg_pre_tournament.csv model probabilities)
        -> data/betting_odds.csv
  - 925Sports/pga-props-data raw CSVs
        data/underdog/underdog_lines.csv, data/prizepicks/prizepicks_golf.csv
        -> data/underdog.csv, data/prizepicks.csv, data/props_combined.csv

Every output keeps the exact column schema the hub already reads.

Safety:
  - A feed that is empty (off-season) never wipes an existing file; the
    committed CSV is kept.
  - Off-season guard: when the Data Golf DFS / odds event has already finished
    and the target file already has rows, the existing file is kept.
  - --fallback-sheets restores the legacy Google Sheet pulls, used only for a
    feed whose Data Golf / props source is empty.
"""
from __future__ import annotations

import argparse
import csv
import os
import re
import sys
import unicodedata
from datetime import datetime, timedelta, timezone
from io import StringIO
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"

PROPS_BASE = os.environ.get(
    "PROPS_DATA_BASE",
    "https://raw.githubusercontent.com/925Sports/pga-props-data/main/data",
).rstrip("/")
PROPS_URLS = {
    "underdog": f"{PROPS_BASE}/underdog/underdog_lines.csv",
    "prizepicks": f"{PROPS_BASE}/prizepicks/prizepicks_golf.csv",
    "status": f"{PROPS_BASE}/source_status.json",
}

SHEET_BASE = (
    "https://docs.google.com/spreadsheets/d/e/2PACX-1vTYFnwmt5yHygXP28HHRrg47ARQgV0IKm3wnaxoIz8MnGJH_mcIj6HUY96tbl1j7vD2r8JRDgR1wVxD/pub?"
)
LEGACY_SHEET_URLS = {
    "draftable": SHEET_BASE + "gid=0&single=true&output=csv",
    "betting": SHEET_BASE + "gid=749430247&single=true&output=csv",
    "combined": SHEET_BASE + "gid=2034553651&single=true&output=csv",
    "underdog": SHEET_BASE + "gid=1306744503&single=true&output=csv",
    "prizepicks": SHEET_BASE + "gid=849548751&single=true&output=csv",
    "fantasy_points": SHEET_BASE + "gid=654148847&single=true&output=csv",
}

DK_SALARIES_FIELDS = [
    "player_name", "salary", "tournament", "slate_type", "player_image",
    "player_id", "draftable_id", "game_start", "updated_at",
]
BETTING_FIELDS = [
    "tour", "market", "player_name", "player_name_raw", "average_odds",
    "implied_probability", "true_implied_probability",
    "odds_draftkings", "odds_fanduel", "odds_bet365",
    "odds_datagolf_baseline", "updated_at",
]
PROPS_COMBINED_FIELDS = [
    "player_name", "stat_type", "prizepicks_line", "underdog_line",
    "average_line", "higher_price_ud", "lower_price_ud", "headshot",
    "date", "updated_at",
]
FANTASY_FIELDS = [
    "player_name", "Player Name", "Slate-Tournament", "Headshot", "Player ID",
    "Draftable ID", "Tournament", "Game Start Time", "Salary", "Fantasy Points",
    "Ownership", "Made Cut", "MC", "Win", "Top 5", "Top 10", "Top 20",
    "Teetime", "Course", "updated_at",
]
UNDERDOG_FIELDS = [
    "ID", "Player Name", "Stat Value", "Stat Description", "Higher Price",
    "Lower Price", "Sport ID", "Match Title", "Game Short Title", "Scheduled At",
    "Match Progress", "Venue Name", "Venue Type", "Weather Condition",
    "Weather Temperature", "Away Team Probable Starting Pitcher",
    "Away Team Probable Starting Pitcher Hand",
    "Home Team Probable Starting Pitcher",
    "Home Team Probable Starting Pitcher Hand", "Broadcasts",
    "Player Position Display Name", "Player Position Name", "Player Image URL",
    "Appearance Badge Text", "Appearance Badge Label", "Appearance Badge Value",
    "Match Date",
]
PRIZEPICKS_FIELDS = [
    "Source", "Sport", "Player ID", "Player Name", "Position", "Team",
    "Stat Type", "Line Score", "Adjusted Odds", "Implied Probability", "Date",
    "Start Time (CST)", "Status", "League", "Odds Type", "Headshot URL", "Data ID",
]

BOOK_COLUMNS = [
    "bet365", "betmgm", "betonline", "betway", "bovada", "caesars", "draftkings",
    "fanduel", "pinnacle", "pointsbet", "skybet", "unibet", "williamhill",
]


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def today_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)


# ---------------------------------------------------------------- helpers

def norm_name(name: str) -> str:
    if not name:
        return ""
    s = str(name).strip()
    # "Young, Cameron" -> "Cameron Young"
    if "," in s and not s.lower().startswith("de "):
        parts = [p.strip() for p in s.split(",", 1)]
        if len(parts) == 2 and parts[0] and parts[1]:
            s = f"{parts[1]} {parts[0]}"
    return re.sub(r"\s+", " ", s)


def norm_key(name: str) -> str:
    s = unicodedata.normalize("NFKD", norm_name(name))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]", "", s)


def norm_stat(stat: str) -> str:
    """Normalize stat labels so PP and UD keys join cleanly."""
    s = re.sub(r"\s+", " ", str(stat or "").strip())
    aliases = {
        "birdies or better": "Birdies Or Better",
        "birdie or better": "Birdies Or Better",
        "birdies+": "Birdies Or Better",
        "bogeys or worse": "Bogeys or Worse",
        "bogey or worse": "Bogeys or Worse",
        "fairways hit": "Fairways Hit",
        "fairway hit": "Fairways Hit",
        "greens in regulation": "Greens In Regulation",
        "greens_in_regulation": "Greens In Regulation",
        "gir": "Greens In Regulation",
        "pars": "Pars",
        "round strokes": "Round Strokes",
        "round_strokes": "Round Strokes",
        "strokes": "Strokes",
        "tourney finishing position": "Tourney Finishing Position",
        "tournament finishing position": "Tourney Finishing Position",
        "finishing position": "Tourney Finishing Position",
        "r3 leaderboard position": "R3 Leaderboard Position",
        "r4 leaderboard position": "R4 Leaderboard Position",
        "r2 leaderboard position": "R2 Leaderboard Position",
        "r1 leaderboard position": "R1 Leaderboard Position",
        "birdies or better matchup": "Birdies or Better Matchup",
    }
    key = s.lower().replace("_", " ") if s.lower() not in aliases else s.lower()
    return aliases.get(key, aliases.get(s.lower(), s))


def clean(v: Any) -> str:
    if v is None:
        return ""
    s = str(v).strip()
    return "" if s.lower() in ("nan", "none", "null", "n/a") else s


def read_csv(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        return []
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))
    except Exception as exc:
        print(f"  [warn] could not read {path}: {exc}")
        return []


def header_of(path: Path) -> List[str]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return next(csv.reader(f), [])


def write_rows(path: Path, rows: Sequence[Dict[str, Any]], fieldnames: Sequence[str]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(fieldnames), extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    os.replace(tmp, path)
    print(f"  wrote {len(rows)} -> {path}")


def fetch_text(url: str, timeout: int = 60) -> str:
    req = Request(url, headers={"User-Agent": "925Sports-Hub/1.0"})
    with urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    return raw.lstrip("\ufeff")


def fetch_csv(url: str) -> List[Dict[str, str]]:
    raw = fetch_text(url)
    if raw.lstrip()[:1] == "<":
        raise ValueError("response is HTML, not CSV")
    return list(csv.DictReader(StringIO(raw)))


def parse_american(v: Any) -> Optional[float]:
    s = clean(v).replace(",", "").replace("+", "")
    if not s:
        return None
    try:
        n = float(s)
    except ValueError:
        return None
    if n == 0 or -100 < n < 100:
        return None
    return n


def fmt_american(n: Optional[float]) -> str:
    if n is None:
        return ""
    if abs(n - round(n)) < 1e-9:
        i = int(round(n))
        return f"+{i}" if i > 0 else str(i)
    return f"+{n}" if n > 0 else str(n)


def implied(n: Optional[float]) -> Optional[float]:
    if n is None or n == 0:
        return None
    return 100.0 / (n + 100.0) if n > 0 else abs(n) / (abs(n) + 100.0)


def american_from_prob(p: Optional[float]) -> Optional[float]:
    if p is None or p <= 0 or p >= 1:
        return None
    return -100.0 * p / (1.0 - p) if p >= 0.5 else 100.0 * (1.0 - p) / p


def pct(p: Optional[float]) -> str:
    return "" if p is None else f"{p * 100:.2f}%"


def _num_str(v: Any) -> str:
    s = clean(v)
    if not s or s.upper() in ("NA", "-"):
        return ""
    try:
        f = float(s.replace(",", ""))
        if f != f:
            return ""
        if abs(f - round(f)) < 1e-9:
            return str(int(round(f)))
        return str(f)
    except Exception:
        return s


def _float(v: Any) -> Optional[float]:
    s = clean(v).replace(",", "").replace("%", "")
    if not s:
        return None
    try:
        f = float(s)
        return None if f != f else f
    except ValueError:
        return None


def _parse_date(s: str) -> Optional[datetime]:
    s = clean(s)[:10]
    try:
        return datetime.strptime(s, "%Y-%m-%d")
    except ValueError:
        return None


def _tokens(name: str) -> set:
    stop = {"the", "presented", "by", "in", "of", "championship", "tour", "pga", "golf"}
    return {t for t in re.findall(r"[a-z0-9]+", str(name or "").lower()) if t not in stop and len(t) > 1}


def events_match(a: str, b: str) -> bool:
    if not a or not b:
        return False
    ka = re.sub(r"[^a-z0-9]", "", a.lower())
    kb = re.sub(r"[^a-z0-9]", "", b.lower())
    if ka == kb or ka in kb or kb in ka:
        return True
    return len(_tokens(a) & _tokens(b)) >= 1


def event_window(event_name: str, data_dir: Path) -> Tuple[Optional[datetime], Optional[datetime], Dict[str, str]]:
    """Return (start, end, field_meta) for an event using dg_field / upcoming_field / dg_schedule."""
    meta: Dict[str, str] = {}
    for fname in ("dg_field.csv", "upcoming_field.csv"):
        for r in read_csv(data_dir / fname):
            if events_match(r.get("event_name", ""), event_name):
                meta = r
                break
        if meta:
            break
    start = _parse_date(meta.get("date_start", ""))
    end = _parse_date(meta.get("date_end", ""))
    if start is None:
        for s in read_csv(data_dir / "dg_schedule.csv"):
            if str(s.get("tour") or "pga").strip().lower() in ("euro", "kft"):
                continue
            if events_match(s.get("event_name", ""), event_name):
                start = _parse_date(s.get("start_date", ""))
                if not meta:
                    meta = {"course_name": s.get("course", "")}
                break
    if start and not end:
        end = start + timedelta(days=3)
    return start, end, meta


def event_finished(event_name: str, data_dir: Path, today: Optional[datetime] = None) -> bool:
    today = today or today_utc()
    _, end, _ = event_window(event_name, data_dir)
    return bool(end and end < today)


def has_rows(path: Path) -> bool:
    return len(read_csv(path)) > 0


# ---------------------------------------------------------------- headshots / ids

def build_image_lookup(data_dir: Path) -> Dict[str, Dict[str, str]]:
    """name key -> {image, player_id, draftable_id} from existing DK files, props and player_info."""
    lut: Dict[str, Dict[str, str]] = {}

    def put(name: str, image: str = "", player_id: str = "", draftable_id: str = "") -> None:
        k = norm_key(name)
        if not k:
            return
        cur = lut.setdefault(k, {"image": "", "player_id": "", "draftable_id": ""})
        image = clean(image)
        if image.startswith("http") and not cur["image"]:
            cur["image"] = image
        if clean(player_id) and not cur["player_id"]:
            cur["player_id"] = clean(player_id)
        if clean(draftable_id) and not cur["draftable_id"]:
            cur["draftable_id"] = clean(draftable_id)

    for r in read_csv(data_dir / "dk_salaries.csv"):
        put(r.get("player_name", ""), r.get("player_image", ""), r.get("player_id", ""), r.get("draftable_id", ""))
    for r in read_csv(data_dir / "drafttable.csv"):
        put(r.get("Player Name", ""), r.get("Player Image", ""), r.get("Player ID", ""), r.get("Draftable ID", ""))
    for r in read_csv(data_dir / "fantasy_points.csv"):
        put(r.get("player_name", "") or r.get("Player Name", ""), r.get("Headshot", ""), r.get("Player ID", ""), r.get("Draftable ID", ""))
    for r in read_csv(data_dir / "props_combined.csv"):
        put(r.get("player_name", ""), r.get("headshot", ""))
    for r in read_csv(data_dir / "underdog.csv"):
        put(r.get("Player Name", ""), r.get("Player Image URL", ""))
    for r in read_csv(data_dir / "prizepicks.csv"):
        put(r.get("Player Name", ""), r.get("Headshot URL", ""))
    for r in read_csv(data_dir / "player_info.csv"):
        put(r.get("Player's Name", ""), r.get("Headshot Link", ""))
    return lut


# ---------------------------------------------------------------- salaries

def _draftkings_rows(dfs_rows: Sequence[Dict[str, str]]) -> List[Dict[str, str]]:
    rows = [r for r in dfs_rows if clean(r.get("site")).lower() in ("", "draftkings")]
    main = [r for r in rows if clean(r.get("slate")).lower() in ("", "main")]
    return main or rows


def build_dk_salaries(dfs_rows: Sequence[Dict[str, str]], images: Dict[str, Dict[str, str]], stamp: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen = set()
    for r in _draftkings_rows(dfs_rows):
        raw = clean(r.get("player_name"))
        if not raw:
            continue
        k = norm_key(raw)
        if k in seen:
            continue
        sal = _float(r.get("salary"))
        if sal is None or sal <= 0:
            continue
        seen.add(k)
        info = images.get(k, {})
        draftable = info.get("draftable_id", "")
        m = re.search(r"\((\d+)\)\s*$", clean(r.get("site_name_id")))
        if m:
            draftable = m.group(1)
        out.append({
            "player_name": norm_name(raw),
            "salary": int(round(sal)),
            "tournament": clean(r.get("event_name")),
            "slate_type": "Classic",
            "player_image": info.get("image", ""),
            "player_id": info.get("player_id", ""),
            "draftable_id": draftable,
            "game_start": clean(r.get("r1_teetime")),
            "updated_at": stamp,
        })
    out.sort(key=lambda x: x["salary"], reverse=True)
    return out


# ---------------------------------------------------------------- fantasy points

def _prob_cell(odds: Optional[float], prob: Optional[float]) -> str:
    if prob is None and odds is None:
        return ""
    if prob is None:
        prob = implied(odds)
    if odds is None:
        odds = american_from_prob(prob)
    left = "" if odds is None else f"{odds:.1f}"
    return f"{left} ({prob:.2f})" if prob is not None else left


def build_fantasy_points(
    dfs_rows: Sequence[Dict[str, str]],
    odds_rows: Sequence[Dict[str, str]],
    pred_rows: Sequence[Dict[str, str]],
    images: Dict[str, Dict[str, str]],
    data_dir: Path,
    stamp: str,
) -> List[Dict[str, Any]]:
    odds_by: Dict[Tuple[str, str], Dict[str, str]] = {}
    for o in odds_rows:
        # Fantasy points are PGA DFS; ignore DP World / Korn Ferry odds rows.
        if clean(o.get("tour")).upper() in ("DP WORLD", "EUR", "EURO", "KFT"):
            continue
        odds_by[(clean(o.get("market")).lower(), norm_key(o.get("player_name", "")))] = o
    preds_event = clean(pred_rows[0].get("event_name")) if pred_rows else ""
    pred_by = {norm_key(p.get("player_name", "")): p for p in pred_rows}

    field_course: Dict[str, str] = {}
    field_tee: Dict[str, str] = {}
    for f in read_csv(data_dir / "upcoming_field.csv") + read_csv(data_dir / "dg_field.csv"):
        k = norm_key(f.get("player_name", ""))
        if k and clean(f.get("course_name")) and k not in field_course:
            field_course[k] = clean(f.get("course_name"))

    out: List[Dict[str, Any]] = []
    seen = set()
    for r in _draftkings_rows(dfs_rows):
        raw = clean(r.get("player_name"))
        if not raw:
            continue
        k = norm_key(raw)
        if k in seen:
            continue
        seen.add(k)
        event = clean(r.get("event_name"))
        start, _, meta = event_window(event, data_dir)
        info = images.get(k, {})
        draftable = info.get("draftable_id", "")
        m = re.search(r"\((\d+)\)\s*$", clean(r.get("site_name_id")))
        if m:
            draftable = m.group(1)
        name = norm_name(raw)
        pred = pred_by.get(k, {}) if preds_event and events_match(preds_event, event) else {}

        def market_cell(market: str) -> str:
            o = odds_by.get((market, k))
            if o:
                avg = _float(str(o.get("average_odds", "")).replace("+", ""))
                p = implied(avg)
                if p is not None:
                    return _prob_cell(avg, p)
            p = _float(pred.get(market)) if pred else None
            return _prob_cell(None, p) if p is not None else ""

        cut = _float(pred.get("make_cut")) if pred else None
        sal = _float(r.get("salary"))
        out.append({
            "player_name": name,
            "Player Name": name,
            "Slate-Tournament": f"Classic: {event}" if event else "Classic",
            "Headshot": info.get("image", ""),
            "Player ID": info.get("player_id", ""),
            "Draftable ID": draftable,
            "Tournament": event,
            "Game Start Time": f"{start.month}/{start.day}/{start.year}" if start else "",
            "Salary": int(round(sal)) if sal else "",
            "Fantasy Points": _num_str(r.get("proj_points_total")),
            "Ownership": _num_str(r.get("proj_ownership")),
            "Made Cut": "" if cut is None else f"{cut:g}",
            "MC": "" if cut is None else f"{cut:g}",
            "Win": market_cell("win"),
            "Top 5": market_cell("top_5"),
            "Top 10": market_cell("top_10"),
            "Top 20": market_cell("top_20"),
            "Teetime": clean(r.get("r1_teetime")),
            "Course": "",
            "updated_at": stamp,
        })
    return out


# ---------------------------------------------------------------- betting odds

def build_betting_odds(
    outright_rows: Sequence[Dict[str, str]],
    pred_rows: Sequence[Dict[str, str]],
    stamp: str,
) -> List[Dict[str, Any]]:
    preds_event = clean(pred_rows[0].get("event_name")) if pred_rows else ""
    pred_by = {norm_key(p.get("player_name", "")): p for p in pred_rows}
    out: List[Dict[str, Any]] = []
    for r in outright_rows:
        raw = clean(r.get("player_name"))
        market = clean(r.get("market")).lower()
        if not raw or not market:
            continue
        books = [parse_american(r.get(b)) for b in BOOK_COLUMNS]
        books = [b for b in books if b is not None]
        baseline = parse_american(r.get("dg_baseline")) or parse_american(r.get("dg_baseline_history_fit"))
        avg = sum(books) / len(books) if books else baseline
        if avg is None:
            continue
        k = norm_key(raw)
        true_p: Optional[float] = None
        ev = clean(r.get("event_name"))
        if preds_event and ev and events_match(preds_event, ev):
            true_p = _float(pred_by.get(k, {}).get(market))
        if true_p is None and baseline is not None:
            true_p = implied(baseline)
        tour = clean(r.get("tour")).upper() or "PGA"
        if tour in ("EURO", "EUR", "DP WORLD TOUR"):
            tour = "DP WORLD"
        elif tour in ("KORN FERRY", "KORN FERRY TOUR"):
            tour = "KFT"
        out.append({
            "tour": tour,
            "market": market,
            "player_name": norm_name(raw),
            "player_name_raw": raw,
            "average_odds": _fmt_avg(avg),
            "implied_probability": pct(implied(avg)),
            "true_implied_probability": pct(true_p),
            "odds_draftkings": fmt_american(parse_american(r.get("draftkings"))),
            "odds_fanduel": fmt_american(parse_american(r.get("fanduel"))),
            "odds_bet365": fmt_american(parse_american(r.get("bet365"))),
            "odds_datagolf_baseline": fmt_american(baseline),
            "updated_at": stamp,
        })
    return out


def _fmt_avg(n: float) -> str:
    s = f"{n:.7f}".rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"


# ---------------------------------------------------------------- props

def _mdy(iso: str) -> str:
    d = _parse_date(iso)
    return f"{d.month}/{d.day}/{d.year}" if d else clean(iso)


def _price(v: Any) -> str:
    s = clean(v)
    if not s or s.upper() in ("NA",):
        return ""
    n = _float(s)
    if n is None:
        return s
    return fmt_american(n) if abs(n) >= 100 else s


def usable_underdog(rows: Sequence[Dict[str, str]]) -> List[Dict[str, str]]:
    return [r for r in rows if clean(r.get("player_name")) and clean(r.get("stat_type")) and _num_str(r.get("line"))]


def usable_prizepicks(rows: Sequence[Dict[str, str]]) -> List[Dict[str, str]]:
    return [r for r in rows if clean(r.get("player_name")) and clean(r.get("stat_type")) and _num_str(r.get("line_score"))]


def map_underdog(rows: Sequence[Dict[str, str]], images: Dict[str, Dict[str, str]]) -> List[Dict[str, Any]]:
    out = []
    for r in rows:
        name = norm_name(r.get("player_name", ""))
        sport = clean(r.get("sport_id")).upper() or "PGA"
        out.append({
            "ID": clean(r.get("id")),
            "Player Name": name,
            "Stat Value": _num_str(r.get("line")),
            "Stat Description": norm_stat(r.get("stat_type", "")),
            "Higher Price": _price(r.get("over_odds")) or "N/A",
            "Lower Price": _price(r.get("under_odds")) or "N/A",
            "Sport ID": sport,
            "Match Title": clean(r.get("match_title")) or "N/A",
            "Game Short Title": "N/A",
            "Scheduled At": clean(r.get("scheduled_at")) or "N/A",
            "Match Progress": "N/A",
            "Venue Name": "N/A",
            "Venue Type": "N/A",
            "Weather Condition": "N/A",
            "Weather Temperature": "N/A",
            "Away Team Probable Starting Pitcher": "N/A",
            "Away Team Probable Starting Pitcher Hand": "N/A",
            "Home Team Probable Starting Pitcher": "N/A",
            "Home Team Probable Starting Pitcher Hand": "N/A",
            "Broadcasts": "N/A",
            "Player Position Display Name": "Golfer",
            "Player Position Name": "G",
            "Player Image URL": images.get(norm_key(name), {}).get("image", ""),
            "Appearance Badge Text": "N/A",
            "Appearance Badge Label": "N/A",
            "Appearance Badge Value": "N/A",
            "Match Date": _mdy(r.get("scheduled_at", "")),
        })
    return out


def map_prizepicks(rows: Sequence[Dict[str, str]], images: Dict[str, Dict[str, str]]) -> List[Dict[str, Any]]:
    out = []
    for r in rows:
        name = norm_name(r.get("player_name", ""))
        start = clean(r.get("start_time"))
        d = _parse_date(start)
        league = clean(r.get("league")).upper() or "PGA"
        out.append({
            "Source": clean(r.get("source")) or "PrizePicks",
            "Sport": league,
            "Player ID": clean(r.get("player_id")),
            "Player Name": name,
            "Position": clean(r.get("position")) or "G",
            "Team": clean(r.get("team")),
            "Stat Type": norm_stat(r.get("stat_type", "")),
            "Line Score": _num_str(r.get("line_score")),
            "Adjusted Odds": "N/A",
            "Implied Probability": "N/A",
            "Date": d.strftime("%Y-%m-%d") if d else "",
            "Start Time (CST)": "",
            "Status": clean(r.get("status")),
            "League": league,
            "Odds Type": clean(r.get("odds_type")),
            "Headshot URL": images.get(norm_key(name), {}).get("image", ""),
            "Data ID": clean(r.get("data_id")),
        })
    return out


def build_props_combined_from_books(data_dir: Path, stamp: Optional[str] = None) -> List[Dict[str, Any]]:
    """Outer-join data/prizepicks.csv + data/underdog.csv into props_combined rows."""
    stamp = stamp or now_iso()
    pp_rows = read_csv(data_dir / "prizepicks.csv")
    ud_rows = read_csv(data_dir / "underdog.csv")
    merged: Dict[Tuple[str, str], Dict[str, Any]] = {}

    def ensure(player: str, stat: str) -> Dict[str, Any]:
        key = (norm_key(player), norm_stat(stat).lower())
        if key not in merged:
            merged[key] = {
                "player_name": norm_name(player), "stat_type": norm_stat(stat),
                "prizepicks_line": "", "underdog_line": "", "average_line": "",
                "higher_price_ud": "", "lower_price_ud": "", "headshot": "",
                "date": "", "updated_at": stamp,
            }
        return merged[key]

    for r in pp_rows:
        player = r.get("Player Name") or r.get("player_name") or ""
        stat = r.get("Stat Type") or r.get("stat_type") or ""
        if not player.strip() or not str(stat).strip():
            continue
        row = ensure(player, stat)
        line = _num_str(r.get("Line Score") or r.get("line_score") or r.get("Line"))
        if line:
            row["prizepicks_line"] = line
        hs = clean(r.get("Headshot URL") or r.get("Headshot URL (PrizePicks)"))
        if hs and not row["headshot"]:
            row["headshot"] = hs
        dt = clean(r.get("Date"))
        if dt and not row["date"]:
            row["date"] = dt

    for r in ud_rows:
        player = r.get("Player Name") or r.get("player_name") or ""
        stat = r.get("Stat Description") or r.get("Stat Type") or r.get("stat_type") or ""
        if not player.strip() or not str(stat).strip():
            continue
        row = ensure(player, stat)
        line = _num_str(r.get("Stat Value") or r.get("Line") or r.get("underdog_line"))
        if line:
            row["underdog_line"] = line
        hi = clean(r.get("Higher Price") or r.get("higher_price_ud"))
        lo = clean(r.get("Lower Price") or r.get("lower_price_ud"))
        if hi and hi.upper() not in ("N/A", "NA"):
            row["higher_price_ud"] = hi
        if lo and lo.upper() not in ("N/A", "NA"):
            row["lower_price_ud"] = lo
        hs = clean(r.get("Player Image URL") or r.get("Player Image URL (Underdog)"))
        if hs and not row["headshot"]:
            row["headshot"] = hs
        dt = clean(r.get("Match Date") or r.get("Date"))
        if dt and not row["date"]:
            row["date"] = dt

    out = []
    for row in merged.values():
        pp, ud = row["prizepicks_line"], row["underdog_line"]
        try:
            if pp != "" and ud != "":
                row["average_line"] = str(round((float(pp) + float(ud)) / 2, 2))
            else:
                row["average_line"] = pp or ud
        except Exception:
            row["average_line"] = pp or ud
        out.append(row)
    out.sort(key=lambda r: (r["player_name"].lower(), r["stat_type"].lower()))
    return out


def load_props_sources(props_dir: Optional[Path]) -> Tuple[List[Dict[str, str]], List[Dict[str, str]], Dict[str, str]]:
    """Return (underdog_rows, prizepicks_rows, status_by_source)."""
    import json
    status: Dict[str, str] = {}
    if props_dir:
        ud = read_csv(props_dir / "underdog" / "underdog_lines.csv") or read_csv(props_dir / "underdog_lines.csv")
        pp = read_csv(props_dir / "prizepicks" / "prizepicks_golf.csv") or read_csv(props_dir / "prizepicks_golf.csv")
        sp = props_dir / "source_status.json"
        if sp.exists():
            try:
                status = {k: str(v.get("status", "")) for k, v in json.loads(sp.read_text()).get("sources", {}).items()}
            except Exception:
                status = {}
        return ud, pp, status
    ud, pp = [], []
    try:
        ud = fetch_csv(PROPS_URLS["underdog"])
        print(f"  fetched {len(ud)} Underdog rows from pga-props-data")
    except Exception as exc:
        print(f"  [warn] Underdog props fetch failed: {exc}")
    try:
        pp = fetch_csv(PROPS_URLS["prizepicks"])
        print(f"  fetched {len(pp)} PrizePicks rows from pga-props-data")
    except Exception as exc:
        print(f"  [warn] PrizePicks props fetch failed: {exc}")
    try:
        status = {k: str(v.get("status", "")) for k, v in json.loads(fetch_text(PROPS_URLS["status"])).get("sources", {}).items()}
    except Exception as exc:
        print(f"  [info] props source_status unavailable: {exc}")
    return ud, pp, status


# ---------------------------------------------------------------- legacy sheets

def _legacy_sheet_salaries(data_dir: Path, stamp: str) -> bool:
    try:
        rows = fetch_csv(LEGACY_SHEET_URLS["draftable"])
    except Exception as exc:
        print(f"  [fallback] draftable sheet failed: {exc}")
        return False
    out, seen = [], set()
    rows = sorted(rows, key=lambda r: 0 if "classic" in str(r.get("Slate Type") or "").lower() else 1)
    for r in rows:
        name = r.get("Player Name") or ""
        if not name.strip() or norm_key(name) in seen:
            continue
        seen.add(norm_key(name))
        sal = _float(r.get("Salary"))
        out.append({
            "player_name": norm_name(name), "salary": int(sal) if sal else "",
            "tournament": r.get("Tournament") or r.get("Game") or "",
            "slate_type": r.get("Slate Type") or "", "player_image": r.get("Player Image") or "",
            "player_id": r.get("Player ID") or "", "draftable_id": r.get("Draftable ID") or "",
            "game_start": r.get("Game Start Time") or "", "updated_at": stamp,
        })
    if not out:
        return False
    write_rows(data_dir / "dk_salaries.csv", out, DK_SALARIES_FIELDS)
    return True


def _legacy_sheet_betting(data_dir: Path, stamp: str) -> bool:
    try:
        rows = fetch_csv(LEGACY_SHEET_URLS["betting"])
    except Exception as exc:
        print(f"  [fallback] betting sheet failed: {exc}")
        return False
    out = []
    for r in rows:
        name = r.get("player_name") or ""
        if not name:
            continue
        out.append({
            "tour": (r.get("tour") or "").upper(),
            "market": (r.get("market") or "").lower().strip(),
            "player_name": norm_name(name), "player_name_raw": name,
            "average_odds": r.get("average_odds") or "",
            "implied_probability": r.get("implied_probability") or "",
            "true_implied_probability": r.get("true_implied_probability") or "",
            "odds_draftkings": r.get("odds.draftkings") or "",
            "odds_fanduel": r.get("odds.fanduel") or "",
            "odds_bet365": r.get("odds.bet365") or "",
            "odds_datagolf_baseline": r.get("odds.datagolf.baseline") or "",
            "updated_at": stamp,
        })
    if not out:
        return False
    write_rows(data_dir / "betting_odds.csv", out, BETTING_FIELDS)
    return True


def _legacy_sheet_fantasy(data_dir: Path, stamp: str) -> bool:
    try:
        rows = fetch_csv(LEGACY_SHEET_URLS["fantasy_points"])
    except Exception as exc:
        print(f"  [fallback] fantasy points sheet failed: {exc}")
        return False
    rows = [r for r in rows if any(clean(v) for v in r.values())]
    if not rows:
        return False
    fields = list(rows[0].keys())
    for r in rows:
        for cand in ["Player Name", "player_name", "Name", "PLAYER"]:
            if cand in r and r[cand]:
                r["player_name"] = norm_name(r[cand])
                break
        r["updated_at"] = stamp
    if "player_name" not in fields:
        fields = ["player_name"] + fields
    if "updated_at" not in fields:
        fields.append("updated_at")
    write_rows(data_dir / "fantasy_points.csv", rows, fields)
    return True


def _legacy_sheet_props(data_dir: Path) -> bool:
    ok = False
    for key in ("underdog", "prizepicks"):
        try:
            rows = fetch_csv(LEGACY_SHEET_URLS[key])
        except Exception as exc:
            print(f"  [fallback] {key} sheet failed: {exc}")
            continue
        rows = [r for r in rows if any(clean(v) for v in r.values())]
        if rows:
            write_rows(data_dir / f"{key}.csv", rows, list(rows[0].keys()))
            ok = True
    if ok:
        combined = build_props_combined_from_books(data_dir)
        if combined:
            write_rows(data_dir / "props_combined.csv", combined, PROPS_COMBINED_FIELDS)
    return ok


# ---------------------------------------------------------------- orchestration

def generate(
    data_dir: Path = DATA_DIR,
    props_dir: Optional[Path] = None,
    fallback_sheets: bool = False,
    allow_finished: bool = False,
    skip_props: bool = False,
    today: Optional[datetime] = None,
) -> Dict[str, str]:
    data_dir.mkdir(parents=True, exist_ok=True)
    stamp = now_iso()
    today = today or today_utc()
    status: Dict[str, str] = {}
    images = build_image_lookup(data_dir)

    dfs_rows = read_csv(data_dir / "dg_dfs_projections.csv")
    outright_rows = read_csv(data_dir / "dg_outrights.csv")
    pred_rows = read_csv(data_dir / "dg_pre_tournament.csv")

    # ---- DK salaries
    print("\n[dk_salaries] source: data/dg_dfs_projections.csv")
    target = data_dir / "dk_salaries.csv"
    sal_rows = build_dk_salaries(dfs_rows, images, stamp)
    dfs_event = clean(_draftkings_rows(dfs_rows)[0].get("event_name")) if _draftkings_rows(dfs_rows) else ""
    if sal_rows and not allow_finished and has_rows(target) and event_finished(dfs_event, data_dir, today):
        print(f"  [skip] Data Golf DFS event '{dfs_event}' already finished; keeping existing dk_salaries.csv")
        status["dk_salaries"] = "kept-offseason"
    elif sal_rows:
        write_rows(target, sal_rows, DK_SALARIES_FIELDS)
        status["dk_salaries"] = "datagolf"
    elif fallback_sheets and _legacy_sheet_salaries(data_dir, stamp):
        status["dk_salaries"] = "sheet-fallback"
    else:
        print("  [skip] no Data Golf DFS projections; keeping existing dk_salaries.csv")
        status["dk_salaries"] = "kept-empty"

    # ---- betting odds
    print("\n[betting_odds] source: data/dg_outrights.csv + data/dg_pre_tournament.csv")
    target = data_dir / "betting_odds.csv"
    odds_rows = build_betting_odds(outright_rows, pred_rows, stamp)
    # Judge "already finished" from the primary-tour event, not a DP World / KFT row.
    primary_outrights = [r for r in outright_rows if clean(r.get("tour")).lower() not in ("euro", "kft")]
    odds_event = clean((primary_outrights or outright_rows)[0].get("event_name")) if outright_rows else ""
    if odds_rows and not allow_finished and has_rows(target) and event_finished(odds_event, data_dir, today):
        print(f"  [skip] Data Golf odds event '{odds_event}' already finished; keeping existing betting_odds.csv")
        status["betting_odds"] = "kept-offseason"
    elif odds_rows:
        write_rows(target, odds_rows, BETTING_FIELDS)
        status["betting_odds"] = "datagolf"
    elif fallback_sheets and _legacy_sheet_betting(data_dir, stamp):
        status["betting_odds"] = "sheet-fallback"
    else:
        print("  [skip] no Data Golf outrights; keeping existing betting_odds.csv")
        status["betting_odds"] = "kept-empty"

    # ---- fantasy points (uses betting_odds.csv written above when fresh)
    print("\n[fantasy_points] source: data/dg_dfs_projections.csv")
    target = data_dir / "fantasy_points.csv"
    fp_rows = build_fantasy_points(dfs_rows, read_csv(data_dir / "betting_odds.csv"), pred_rows, images, data_dir, stamp)
    if fp_rows and not allow_finished and has_rows(target) and event_finished(dfs_event, data_dir, today):
        print(f"  [skip] Data Golf DFS event '{dfs_event}' already finished; keeping existing fantasy_points.csv")
        status["fantasy_points"] = "kept-offseason"
    elif fp_rows:
        fields = FANTASY_FIELDS
        existing_header = header_of(target)
        if existing_header and set(FANTASY_FIELDS) <= set(existing_header):
            fields = existing_header
        write_rows(target, fp_rows, fields)
        status["fantasy_points"] = "datagolf"
    elif fallback_sheets and _legacy_sheet_fantasy(data_dir, stamp):
        status["fantasy_points"] = "sheet-fallback"
    else:
        print("  [skip] no Data Golf DFS projections; keeping existing fantasy_points.csv")
        status["fantasy_points"] = "kept-empty"

    # ---- props
    print("\n[props] source: 925Sports/pga-props-data")
    if skip_props:
        status["props"] = "skipped"
    else:
        ud_src, pp_src, src_status = load_props_sources(props_dir)
        ud = usable_underdog(ud_src)
        pp = usable_prizepicks(pp_src)
        if src_status.get("underdog") in ("off_season_empty", "error"):
            print(f"  Underdog source_status={src_status.get('underdog')}; ignoring saved Underdog snapshot")
            ud = []
        if src_status.get("prizepicks") in ("off_season_empty", "error"):
            print(f"  PrizePicks source_status={src_status.get('prizepicks')}; ignoring saved PrizePicks snapshot")
            pp = []
        updated = False
        if ud:
            write_rows(data_dir / "underdog.csv", map_underdog(ud, images), UNDERDOG_FIELDS)
            updated = True
        else:
            print("  [skip] no usable Underdog golf lines; keeping existing underdog.csv")
        if pp:
            write_rows(data_dir / "prizepicks.csv", map_prizepicks(pp, images), PRIZEPICKS_FIELDS)
            updated = True
        else:
            print("  [skip] no usable PrizePicks golf projections; keeping existing prizepicks.csv")
        if updated:
            combined = build_props_combined_from_books(data_dir, stamp)
            if combined:
                write_rows(data_dir / "props_combined.csv", combined, PROPS_COMBINED_FIELDS)
            status["props"] = "pga-props-data"
        elif fallback_sheets and _legacy_sheet_props(data_dir):
            status["props"] = "sheet-fallback"
        else:
            print("  [skip] props feeds empty (off-season); keeping existing props_combined.csv")
            status["props"] = "kept-empty"

    print("\nSlate status: " + ", ".join(f"{k}={v}" for k, v in status.items()))
    return status


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data-dir", default=str(DATA_DIR))
    p.add_argument("--props-dir", default="", help="Local checkout of pga-props-data/data (default: fetch from GitHub)")
    p.add_argument("--fallback-sheets", action="store_true", help="Use legacy Google Sheet tabs only for feeds whose Data Golf / props source is empty")
    p.add_argument("--allow-finished", action="store_true", help="Write even when the Data Golf event has already finished")
    p.add_argument("--skip-props", action="store_true")
    args = p.parse_args(argv)
    print("Generating slate CSVs from Data Golf + pga-props-data...")
    generate(
        Path(args.data_dir),
        Path(args.props_dir) if args.props_dir else None,
        args.fallback_sheets,
        args.allow_finished,
        args.skip_props,
    )
    print("\nDone.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
