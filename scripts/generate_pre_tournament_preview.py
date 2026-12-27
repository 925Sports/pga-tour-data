#!/usr/bin/env python3
"""Generate weekly Pre-Tournament Preview CSVs for PGA, DP World (euro), and KFT.

Outputs:
  - data/pre_tournament_preview.csv       (PGA — exact 48-column schema expected by index.html)
  - data/pre_tournament_preview_euro.csv  (DP World Tour — same 48-column schema)
  - data/pre_tournament_preview_kft.csv   (Korn Ferry Tour — same 48-column schema)

When DATAGOLF_API_KEY is set:
  1. Pulls upcoming/current tournament schedule & field from Data Golf API for pga, euro, kft.
  2. Joins static course traits, key stats, and coordinates from data/course_metadata.csv.
  3. Computes historical course scoring expectations (CUT, WINNING SCORE, SCORING difficulty)
     from data/pga_tour_player_logs_*.csv when not already populated.
  4. Pulls live 7-day forecast from Open-Meteo to populate WEATHER, WEATHER DETAILS, and RAIN.
  5. Preserves historical rows in data/pre_tournament_preview.csv (refreshing from the legacy
     Google Sheet when available) and upserts the current/upcoming event row cleanly.

When DATAGOLF_API_KEY is NOT set:
  Falls back to fetching the legacy Google Sheet for data/pre_tournament_preview.csv.

Usage:
  python scripts/generate_pre_tournament_preview.py
  python scripts/generate_pre_tournament_preview.py --tours pga,euro,kft
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT_PGA = DATA / "pre_tournament_preview.csv"
COURSE_METADATA_PATH = DATA / "course_metadata.csv"

DATAGOLF_BASE = "https://feeds.datagolf.com"
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"

LEGACY_SHEET_URL = (
    "https://docs.google.com/spreadsheets/d/e/"
    "2PACX-1vTAvsaoeBBocLCwCz8bqHJnTOgXd55ObC2lCnbu-hikUp_OHGCrOyTNLZlzxQWdhJl5x__28UAUDCdq"
    "/pub?gid=1157787536&single=true&output=csv"
)

# Exact 48-column header order of data/pre_tournament_preview.csv.
# Note: "GREEN SPEEDS" appears at both index 10 and index 31.
PREVIEW_HEADERS: list[str] = [
    "TOURNAMENT FINISHING DATE",
    "SEASON",
    "TOURNAMENT",
    "COURSE NAME",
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
    "FAIRWAY WIDTH",
    "GREEN WIDTH",
    "GREEN SPEEDS",
    "ROUGH LENGTH",
    "WATER HAZARDS",
    "ROUGH AMOUNT",
    "BUNKERS",
    "RAIN",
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

DEFAULT_KEY_STATS = [
    "STROKES GAINED APPROACH",
    "BALL STRIKING",
    "BIRDIE OR BETTER %",
    "TOTAL DRIVING",
    "BOGEY AVOIDANCE",
]

DEFAULT_WEEKLY_KEY_STATS = [
    "STROKES GAINED DIFFERENTIAL",
    "STROKES GAINED TOTAL LAST 20 ROUNDS",
    "STROKES GAINED TEE TO GREEN LAST 20 ROUNDS",
    "STROKES GAINED PUTTING LAST 20 ROUNDS",
]

# Mapping from PREVIEW_HEADERS index to course_metadata.csv column name
META_TO_PREVIEW_IDX: list[tuple[int, str]] = [
    (4, "LOCATION"),
    (5, "DESIGNER"),
    (6, "Redesigned"),
    (7, "STYLE"),
    (8, "GREENS"),
    (9, "GREENS (2)"),
    (10, "GREEN SPEEDS"),
    (11, "GREEN SIZE"),
    (12, "FAIRWAYS"),
    (13, "FAIRWAY LENGTH (sg.ft.)"),
    (14, "ROUGH LENGH"),
    (15, "ROUGH ACRES (sg.ft.)"),
    (16, "DRAINAGE"),
    (17, "YARDAGE"),
    (18, "LENGTH"),
    (19, "PAR"),
    (20, "Bunkers"),
    (21, "Water Hazards"),
    (22, "Water Hazards in Play"),
    (23, "SCORING"),
    (26, "TYPE"),
    (29, "FAIRWAY WIDTH"),
    (30, "GREEN WIDTH"),
    (31, "GREEN SPEEDS_2"),
    (32, "ROUGH LENGTH"),
    (33, "WATER HAZARDS"),
    (34, "ROUGH AMOUNT"),
    (35, "BUNKERS"),
    (37, "KEY STAT 1"),
    (38, "KEY STAT 2"),
    (39, "KEY STAT 3"),
    (40, "KEY STAT 4"),
    (41, "KEY STAT 5"),
    (42, "WEEKLY KEY STAT 1"),
    (43, "WEEKLY KEY STAT 2"),
    (44, "WEEKLY KEY STAT 3"),
    (45, "WEEKLY KEY STAT 4"),
    (46, "Latitude Tournament"),
    (47, "Longitude Tournament"),
]


def norm_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").strip().lower()).strip()


def parse_coord(val: Any) -> float | None:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().upper()
    if not s:
        return None
    sign = -1.0 if ("S" in s or "W" in s) else 1.0
    m = re.search(r"[-+]?\d+(?:\.\d+)?", s)
    if not m:
        return None
    num = float(m.group(0))
    if num < 0:
        return num
    return sign * num


def fmt_lat(lat: float) -> str:
    hemi = "N" if lat >= 0 else "S"
    return f"{abs(lat):.4f}°{hemi}"


def fmt_lon(lon: float) -> str:
    hemi = "E" if lon >= 0 else "W"
    return f"{abs(lon):.4f}°{hemi}"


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


def read_csv_rows(path: Path) -> tuple[list[str], list[list[str]]]:
    if not path.exists():
        return [], []
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            with open(path, "r", encoding=enc, newline="") as f:
                rd = csv.reader(f)
                return next(rd, []), list(rd)
        except UnicodeDecodeError:
            continue
    return [], []


def fetch_json(url: str, api_key: str = "", timeout: float = 45.0) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "925Sports-preview-bot/2.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as e:
        msg = str(e).replace(api_key, "[REDACTED]") if api_key else str(e)
        raise RuntimeError(msg) from None


def fix_date_typo(date_str: str) -> str:
    s = date_str.strip()
    if re.search(r"/220\d{2}$", s):
        return re.sub(r"/2(20\d{2})$", lambda m: "/" + m.group(1), s)
    return s


def fetch_legacy_sheet() -> tuple[list[str], list[list[str]]] | None:
    try:
        req = urllib.request.Request(LEGACY_SHEET_URL, headers={"User-Agent": "925Sports-preview-bot/2.0"})
        with urllib.request.urlopen(req, timeout=45) as resp:
            raw = resp.read()
        text = raw.decode("utf-8-sig", errors="replace").strip()
        if len(text) < 20 or text.startswith("<"):
            return None
        rd = csv.reader(io.StringIO(text))
        hdr = next(rd, [])
        rows = list(rd)
        if len(hdr) < 10 or not rows:
            return None
        for r in rows:
            if r:
                r[0] = fix_date_typo(r[0])
        return hdr, rows
    except Exception as e:
        print(f"[preview] Legacy Google Sheet fetch skipped: {e}")
        return None


def load_course_metadata() -> list[dict[str, str]]:
    if not COURSE_METADATA_PATH.exists():
        return []
    with open(COURSE_METADATA_PATH, "r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def match_course_meta(
    records: list[dict[str, str]],
    course_name: str,
    event_name: str,
) -> dict[str, str] | None:
    cn = norm_key(course_name)
    en = norm_key(event_name)
    for r in records:
        if cn and r.get("course_name_norm") == cn:
            return r
    for r in records:
        if en and r.get("event_name_norm") == en:
            return r
    if cn and len(cn) >= 6:
        for r in records:
            rcn = r.get("course_name_norm") or ""
            if len(rcn) >= 6 and (cn in rcn or rcn in cn):
                return r
    if en and len(en) >= 6:
        for r in records:
            ren = r.get("event_name_norm") or ""
            if len(ren) >= 6 and (en in ren or ren in en):
                return r
    return None


def historical_course_scoring(course_name: str, event_name: str, suffix: str) -> dict[str, str]:
    """Compute recent historical CUT, WINNING SCORE, and SCORING rating from local yearly logs."""
    cn = norm_key(course_name)
    en = norm_key(event_name)
    if not cn and not en:
        return {}
    cuts: list[str] = []
    wins: list[str] = []
    diffs: list[float] = []

    log_paths = sorted(DATA.glob(f"pga_tour_player_logs_*_{suffix}.csv"), reverse=True)[:5]
    for p in log_paths:
        _, rows = read_csv_rows(p)
        seen_ev: set[str] = set()
        for r in rows:
            if len(r) < 116:
                continue
            rcn = norm_key(r[10])
            ren = norm_key(r[4])
            matched = (cn and rcn == cn) or (en and ren == en)
            if not matched:
                continue
            try:
                sc = float(r[15])
                par = float(r[12])
                diffs.append(sc - par)
            except (ValueError, TypeError):
                pass
            ev_key = f"{p.name}:{r[5]}"
            if ev_key not in seen_ev:
                seen_ev.add(ev_key)
                if r[114].strip():
                    cuts.append(r[114].strip())
                if r[115].strip():
                    wins.append(r[115].strip())

    out: dict[str, str] = {}
    if cuts:
        out["CUT"] = cuts[0]
    if wins:
        out["WINNING SCORE"] = wins[0]
    if len(diffs) >= 40:
        avg_to_par = sum(diffs) / len(diffs)
        if avg_to_par <= -0.8:
            out["SCORING"] = "EASY"
        elif avg_to_par >= 0.8:
            out["SCORING"] = "HARD"
        else:
            out["SCORING"] = "NORMAL"
    return out


def fetch_weather_summary(lat: float | None, lon: float | None) -> tuple[str, str, str]:
    """Return (WEATHER, WEATHER DETAILS, RAIN) from Open-Meteo 7-day forecast."""
    if lat is None or lon is None:
        return "", "", ""
    params = urllib.parse.urlencode(
        {
            "latitude": f"{lat:.4f}",
            "longitude": f"{lon:.4f}",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum,wind_speed_10m_max",
            "temperature_unit": "fahrenheit",
            "wind_speed_unit": "mph",
            "precipitation_unit": "inch",
            "forecast_days": 7,
            "timezone": "auto",
        }
    )
    try:
        data = fetch_json(f"{OPEN_METEO_URL}?{params}", timeout=20.0)
        daily = data.get("daily") or {}
        t_max = [x for x in (daily.get("temperature_2m_max") or []) if x is not None]
        t_min = [x for x in (daily.get("temperature_2m_min") or []) if x is not None]
        precip = [x for x in (daily.get("precipitation_sum") or []) if x is not None]
        wind = [x for x in (daily.get("wind_speed_10m_max") or []) if x is not None]
        if not t_max:
            return "", "", ""
        max_wind = max(wind) if wind else 0.0
        total_rain = sum(precip) if precip else 0.0
        rain_flag = "YES" if total_rain >= 0.25 else "NO"
        if max_wind >= 22 or total_rain >= 1.0:
            rating = "POOR"
        elif max_wind >= 15 or total_rain >= 0.25:
            rating = "FAIR"
        else:
            rating = "GOOD"
        details = (
            f"7-day forecast: highs {min(t_max):.0f}-{max(t_max):.0f}F, "
            f"lows {min(t_min):.0f}-{max(t_min):.0f}F, "
            f"max wind {max_wind:.0f} mph, total rain {total_rain:.2f} in."
        )
        return rating, details, rain_flag
    except Exception as e:
        print(f"[preview] Weather lookup skipped: {e}")
        return "", "", ""


def pick_upcoming_event(schedule: list[dict[str, Any]], today: date) -> dict[str, Any] | None:
    """Pick the active or next upcoming tournament from a Data Golf schedule list."""
    parsed: list[tuple[date, dict[str, Any]]] = []
    for ev in schedule:
        ds = str(ev.get("start_date") or "").strip()
        try:
            d = date.fromisoformat(ds[:10])
        except ValueError:
            continue
        parsed.append((d, ev))
    if not parsed:
        return None
    parsed.sort(key=lambda x: x[0])
    window_start = today - timedelta(days=4)
    for d, ev in parsed:
        if d >= window_start:
            return ev
    return parsed[-1][1]


# Only stamp the live 7-day Open-Meteo forecast on tournaments whose finishing date is
# near today; finished off-season events (e.g. last season's tour championship picked as
# the fallback "latest" event) must not get this week's forecast.
WEATHER_WINDOW_DAYS_BEFORE = 3
WEATHER_WINDOW_DAYS_AFTER = 14


def parse_finish_date(finish_date_str: str) -> date | None:
    """Parse the preview's M/D/YYYY finishing date (also accepts ISO)."""
    s = fix_date_typo(str(finish_date_str or "").strip())
    for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return None


def forecast_window_applies(finish: date | None, today: date) -> bool:
    """True when the finishing date is within [-3, +14] days of today."""
    if finish is None:
        return False
    delta = (finish - today).days
    return -WEATHER_WINDOW_DAYS_BEFORE <= delta <= WEATHER_WINDOW_DAYS_AFTER


def build_preview_row(
    tour: str,
    event: dict[str, Any],
    meta_records: list[dict[str, str]],
    fetch_weather: bool = True,
    today: date | None = None,
) -> list[str]:
    row = [""] * len(PREVIEW_HEADERS)
    event_name = str(event.get("event_name") or "").strip()
    course_name = str(event.get("course") or event.get("course_name") or "").strip()
    start_str = str(event.get("start_date") or "").strip()
    season = str(event.get("season") or start_str[:4] or datetime.now().year).strip()

    finish_date_str = ""
    try:
        sd = date.fromisoformat(start_str[:10])
        fd = sd + timedelta(days=3)
        finish_date_str = f"{fd.month}/{fd.day}/{fd.year}"
    except ValueError:
        finish_date_str = start_str

    row[0] = finish_date_str
    row[1] = season
    row[2] = event_name.upper()
    row[3] = course_name.upper()

    meta = match_course_meta(meta_records, course_name, event_name)
    if meta:
        for idx, mcol in META_TO_PREVIEW_IDX:
            val = (meta.get(mcol) or "").strip()
            if val:
                row[idx] = val

    if not row[4] and event.get("location"):
        row[4] = str(event["location"]).strip().upper()
    lat = parse_coord(event.get("latitude"))
    lon = parse_coord(event.get("longitude"))
    if lat is None:
        lat = parse_coord(row[46])
    if lon is None:
        lon = parse_coord(row[47])
    if lat is not None and not row[46]:
        row[46] = fmt_lat(lat)
    if lon is not None and not row[47]:
        row[47] = fmt_lon(lon)

    suffix = "PGA" if tour == "pga" else "OTHER"
    hist = historical_course_scoring(course_name, event_name, suffix)
    if not row[23] and hist.get("SCORING"):
        row[23] = hist["SCORING"]
    if not row[27] and hist.get("CUT"):
        row[27] = hist["CUT"]
    if not row[28] and hist.get("WINNING SCORE"):
        row[28] = hist["WINNING SCORE"]

    if fetch_weather and not forecast_window_applies(parse_finish_date(finish_date_str), today or datetime.now(timezone.utc).date()):
        fetch_weather = False
        print(
            f"[preview:{tour}] {event_name}: finishing date {finish_date_str} is outside the live forecast window "
            f"(-{WEATHER_WINDOW_DAYS_BEFORE} to +{WEATHER_WINDOW_DAYS_AFTER} days); skipping Open-Meteo and keeping existing weather"
        )
    if fetch_weather:
        w_rating, w_details, w_rain = fetch_weather_summary(lat, lon)
        if w_rating:
            row[24] = w_rating
        if w_details:
            row[25] = w_details
        if w_rain:
            row[36] = w_rain

    for i, ks in enumerate(DEFAULT_KEY_STATS):
        if not row[37 + i]:
            row[37 + i] = ks
    for i, wks in enumerate(DEFAULT_WEEKLY_KEY_STATS):
        if not row[42 + i]:
            row[42 + i] = wks

    return row


FORECAST_DETAILS_PREFIX = "7-day forecast:"


def clear_stale_forecast_weather(rows: list[list[str]], today: date) -> int:
    """Blank WEATHER / WEATHER DETAILS on rows outside the live forecast window whose
    WEATHER DETAILS is an auto-generated "7-day forecast:" string (left over from when the
    event was inside the window). Hand-written weather notes are preserved."""
    cleared = 0
    for r in rows:
        if len(r) <= 25:
            continue
        details = (r[25] or "").strip()
        if not details.startswith(FORECAST_DETAILS_PREFIX):
            continue
        if forecast_window_applies(parse_finish_date(r[0]), today):
            continue
        r[24] = ""
        r[25] = ""
        cleared += 1
    return cleared


def upsert_preview_row(existing_rows: list[list[str]], new_row: list[str]) -> list[list[str]]:
    """Upsert new_row by (SEASON, normalized TOURNAMENT), placing latest event at top."""
    new_season = new_row[1].strip()
    new_tourn = norm_key(new_row[2])
    out: list[list[str]] = []
    replaced = False
    for r in existing_rows:
        padded = r + [""] * max(0, len(PREVIEW_HEADERS) - len(r))
        if padded[1].strip() == new_season and norm_key(padded[2]) == new_tourn:
            merged = [new_row[i] if new_row[i] else padded[i] for i in range(len(PREVIEW_HEADERS))]
            out.append(merged)
            replaced = True
        else:
            out.append(padded[: len(PREVIEW_HEADERS)])
    if not replaced:
        out.insert(0, new_row)
    return out


def sync_tour_preview(
    tour: str,
    api_key: str,
    meta_records: list[dict[str, str]],
    today: date,
) -> Path | None:
    out_path = OUT_PGA if tour == "pga" else DATA / f"pre_tournament_preview_{tour}.csv"
    existing_rows: list[list[str]] = []

    if tour == "pga":
        sheet = fetch_legacy_sheet()
        if sheet:
            _, existing_rows = sheet
        elif out_path.exists():
            _, existing_rows = read_csv_rows(out_path)
    elif out_path.exists():
        _, existing_rows = read_csv_rows(out_path)

    schedule_events: list[dict[str, Any]] = []
    for yr in (today.year, today.year + 1):
        params = urllib.parse.urlencode(
            {"tour": tour, "season": yr, "upcoming_only": "no", "file_format": "json", "key": api_key}
        )
        try:
            payload = fetch_json(f"{DATAGOLF_BASE}/get-schedule?{params}", api_key=api_key)
            evs = payload.get("schedule") if isinstance(payload, dict) else payload
            if isinstance(evs, list):
                for ev in evs:
                    ev.setdefault("season", yr)
                schedule_events.extend(evs)
        except Exception as e:
            print(f"[preview:{tour}] Schedule fetch for {yr} failed: {e}")

    upcoming = pick_upcoming_event(schedule_events, today)
    if upcoming is None:
        if tour == "pga" and existing_rows:
            write_csv_atomic(out_path, PREVIEW_HEADERS, existing_rows)
            print(f"[preview:{tour}] No upcoming schedule event; preserved {len(existing_rows)} rows in {out_path.name}")
            return out_path
        print(f"[preview:{tour}] No upcoming event found; skipping.")
        return None

    new_row = build_preview_row(tour, upcoming, meta_records, today=today)
    updated_rows = upsert_preview_row(existing_rows, new_row)
    stale = clear_stale_forecast_weather(updated_rows, today)
    if stale:
        print(f"[preview:{tour}] Cleared {stale} stale off-season 7-day forecast weather value(s)")
    write_csv_atomic(out_path, PREVIEW_HEADERS, updated_rows)
    print(
        f"[preview:{tour}] Wrote {out_path.name} ({len(updated_rows)} rows; "
        f"active event: {new_row[2]} @ {new_row[3]}, finish {new_row[0]})"
    )
    return out_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate Pre-Tournament Preview CSVs.")
    parser.add_argument("--tours", type=str, default="pga,euro,kft", help="Comma-separated tours (default: pga,euro,kft)")
    args = parser.parse_args(argv)

    DATA.mkdir(parents=True, exist_ok=True)
    api_key = os.environ.get("DATAGOLF_API_KEY", "").strip()

    if not api_key:
        print("[preview] DATAGOLF_API_KEY not set — falling back to legacy Google Sheet.")
        sheet = fetch_legacy_sheet()
        if not sheet:
            print("[preview] Legacy Google Sheet unavailable — keeping existing pre_tournament_preview.csv")
            return 0
        hdr, rows = sheet
        write_csv_atomic(OUT_PGA, hdr if len(hdr) == len(PREVIEW_HEADERS) else PREVIEW_HEADERS, rows)
        print(f"[preview] Wrote {OUT_PGA} from legacy Google Sheet ({len(rows)} rows)")
        return 0

    meta_records = load_course_metadata()
    today = datetime.now(timezone.utc).date()
    tours = [t.strip().lower() for t in args.tours.split(",") if t.strip()]
    for tour in tours:
        sync_tour_preview(tour, api_key, meta_records, today)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
