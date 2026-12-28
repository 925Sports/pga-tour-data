#!/usr/bin/env python3
"""Fetch hourly tournament weather directly from Open-Meteo → data/weather.csv.

Resolution order for tournament course coordinates:
  1. Explicit CLI overrides (--lat / --lon)
  2. data/dg_schedule.csv (from Data Golf /get-schedule, which includes latitude & longitude)
  3. data/pre_tournament_preview.csv (Latitude Tournament / Longitude Tournament)
  4. Built-in PGA Tour course coordinate lookup
  5. Open-Meteo Geocoding API (https://geocoding-api.open-meteo.com/v1/search)

If direct Open-Meteo fetch fails for any reason, falls back to the legacy
Google Sheet as a last resort — still guarded by validate_weather_csv() so
upstream error messages (e.g. HTTP 429) can never overwrite data/weather.csv.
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
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = DATA / "weather.csv"

OPEN_METEO_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"

WEATHER_URL = (
    "https://docs.google.com/spreadsheets/d/e/"
    "2PACX-1vTAvsaoeBBocLCwCz8bqHJnTOgXd55ObC2lCnbu-hikUp_OHGCrOyTNLZlzxQWdhJl5x__28UAUDCdq"
    "/pub?gid=353419593&single=true&output=csv"
)

MIN_BYTES = 20

# Case-insensitive markers that mean the payload is an error, not weather data.
ERROR_MARKERS = (
    "error fetching",
    "http 429",
    "http 4",
    "http 5",
    "too many requests",
    "service unavailable",
    "quota exceeded",
    "<html",
    "<!doctype",
    "#n/a",
    "#error",
    "#ref!",
)

WEATHER_HEADERS = [
    "Date",
    "Time",
    "Temp (°F)",
    "Feels Like (°F)",
    "Precip %",
    "Precip (in)",
    "Conditions",
    "Wind (mph)",
    "Gusts (mph)",
    "Wind Dir",
    "Cloud Cover %",
    "Humidity %",
]

# Built-in lookup of major PGA Tour venues: normalized_key -> (display_name, lat, lon)
PGA_COURSE_COORDS: Dict[str, Tuple[str, float, float]] = {
    "kapalua": ("Plantation Course at Kapalua", 21.0014, -156.6531),
    "plantation course": ("Plantation Course at Kapalua", 21.0014, -156.6531),
    "waialae": ("Waialae Country Club", 21.2722, -157.7755),
    "pga west": ("PGA WEST (Stadium Course)", 33.6426, -116.2695),
    "la quinta": ("La Quinta Country Club", 33.6634, -116.3100),
    "torrey pines": ("Torrey Pines Golf Course", 32.8997, -117.2525),
    "pebble beach": ("Pebble Beach Golf Links", 36.5683, -121.9506),
    "spyglass hill": ("Spyglass Hill Golf Course", 36.5820, -121.9585),
    "tpc scottsdale": ("TPC Scottsdale", 33.6403, -111.9089),
    "riviera": ("The Riviera Country Club", 34.0497, -118.5008),
    "pga national": ("PGA National Resort (Champion)", 26.8322, -80.1419),
    "bay hill": ("Arnold Palmer's Bay Hill Club & Lodge", 28.4581, -81.5125),
    "tpc sawgrass": ("TPC Sawgrass", 30.1975, -81.3959),
    "innisbrook": ("Innisbrook Resort (Copperhead)", 28.1117, -82.7536),
    "copperhead": ("Innisbrook Resort (Copperhead)", 28.1117, -82.7536),
    "memorial park": ("Memorial Park Golf Course", 29.7764, -95.4366),
    "tpc san antonio": ("TPC San Antonio (Oaks Course)", 29.6626, -98.3999),
    "augusta national": ("Augusta National Golf Club", 33.5021, -82.0232),
    "harbour town": ("Harbour Town Golf Links", 32.1361, -80.8087),
    "tpc louisiana": ("TPC Louisiana", 29.8989, -90.1950),
    "quail hollow": ("Quail Hollow Club", 35.1153, -80.8423),
    "tpc craig ranch": ("TPC Craig Ranch", 33.1517, -96.7128),
    "colonial": ("Colonial Country Club", 32.7176, -97.3728),
    "muirfield village": ("Muirfield Village Golf Club", 40.1394, -83.1417),
    "tpc river highlands": ("TPC River Highlands", 41.6322, -72.6368),
    "detroit golf club": ("Detroit Golf Club", 42.4263, -83.1262),
    "tpc deere run": ("TPC Deere Run", 41.4775, -90.3917),
    "sedgefield": ("Sedgefield Country Club", 36.0140, -79.8870),
    "tpc southwind": ("TPC Southwind", 35.0570, -89.7790),
    "bellerive": ("Bellerive Country Club", 38.6600, -90.4830),
    "castle pines": ("Castle Pines Golf Club", 39.4422, -104.8965),
    "caves valley": ("Caves Valley Golf Club", 39.4370, -76.7520),
    "east lake": ("East Lake Golf Club", 33.7434, -84.3026),
    "albany": ("Albany GC", 25.0020, -77.5030),
    "silverado": ("Silverado Resort", 38.3489, -122.2644),
    "tpc summerlin": ("TPC Summerlin", 36.1837, -115.3016),
    "sea island": ("Sea Island Golf Club (Seaside)", 31.1407, -81.3918),
    "el cardonal": ("El Cardonal at Diamante", 22.8905, -109.9746),
    "vidanta": ("Vidanta Vallarta", 20.6928, -105.2916),
    "corales": ("Corales Golf Course", 18.5453, -68.3456),
    "port royal": ("Port Royal Golf Course", 32.2603, -64.8732),
    "rsm": ("Sea Island Golf Club (Seaside)", 31.1407, -81.3918),
    "pinehurst": ("Pinehurst No. 2", 35.1897, -79.4682),
    "oakmont": ("Oakmont Country Club", 40.5262, -79.8266),
    "shinnecock": ("Shinnecock Hills Golf Club", 40.8936, -72.4397),
    "valhalla": ("Valhalla Golf Club", 38.2442, -85.4718),
    "bethpage": ("Bethpage Black", 40.7445, -73.4557),
    "aronimink": ("Aronimink Golf Club", 39.9964, -75.4177),
}

WMO_CODES: Dict[int, str] = {
    0: "Clear Sky",
    1: "Mainly Clear",
    2: "Partly Cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing Rime Fog",
    51: "Light Drizzle",
    53: "Moderate Drizzle",
    55: "Dense Drizzle",
    56: "Freezing Drizzle",
    57: "Dense Freezing Drizzle",
    61: "Light Rain",
    63: "Moderate Rain",
    65: "Heavy Rain",
    66: "Light Freezing Rain",
    67: "Heavy Freezing Rain",
    71: "Light Snow",
    73: "Moderate Snow",
    75: "Heavy Snow",
    77: "Snow Grains",
    80: "Light Rain Showers",
    81: "Moderate Rain Showers",
    82: "Heavy Rain Showers",
    85: "Light Snow Showers",
    86: "Heavy Snow Showers",
    95: "Thunderstorm",
    96: "Thunderstorm w/ Hail",
    99: "Heavy Thunderstorm w/ Hail",
}

COMPASS_16 = (
    "N", "NNE", "NE", "ENE",
    "E", "ESE", "SE", "SSE",
    "S", "SSW", "SW", "WSW",
    "W", "WNW", "NW", "NNW",
)


def deg_to_compass(deg: Optional[float]) -> str:
    if deg is None:
        return ""
    idx = int(((float(deg) % 360) + 11.25) // 22.5) % 16
    return COMPASS_16[idx]


def wmo_to_conditions(code: Optional[int]) -> str:
    if code is None:
        return "Unknown"
    return WMO_CODES.get(int(code), f"Code {code}")


def parse_coord(val: Any) -> Optional[float]:
    """Parse numeric or directional coordinate strings like '42.4263°N', '83.1262° W', '-81.3959'."""
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None
    m = re.search(r"(-?\d+(?:\.\d+)?)\s*°?\s*([NSEW])?", s, re.I)
    if not m:
        return None
    num = float(m.group(1))
    hemi = (m.group(2) or "").upper()
    if hemi in ("S", "W") and num > 0:
        num = -num
    return num


def _fmt_num(val: Any, decimals: int = 1) -> str:
    if val is None or val == "":
        return ""
    v = round(float(val), decimals)
    if decimals == 0 or v == int(v):
        return str(int(v))
    return f"{v:.{decimals}f}".rstrip("0").rstrip(".")


def validate_weather_csv(text: str) -> tuple[bool, str]:
    """Return (ok, reason). ok=False means the payload must not be written."""
    stripped = (text or "").strip()
    if not stripped:
        return False, "empty payload"
    if len(stripped) < MIN_BYTES:
        return False, f"payload too short ({len(stripped)} chars)"

    lowered = stripped.lower()
    for marker in ERROR_MARKERS:
        if marker in lowered:
            line = next((ln for ln in stripped.splitlines() if marker in ln.lower()), "")
            return False, f"error marker {marker!r} found: {line.strip()[:160]!r}"

    try:
        rows = [r for r in csv.reader(io.StringIO(stripped)) if any(c.strip() for c in r)]
    except csv.Error as e:
        return False, f"not parseable as CSV: {e}"
    if len(rows) < 2:
        return False, "no data rows"

    header_idx = None
    for i, row in enumerate(rows[:10]):
        cells = [c.strip().lower() for c in row]
        if "date" in cells and any(c.startswith("temp") for c in cells):
            header_idx = i
            break
    if header_idx is None:
        return False, "missing weather header row (Date / Temp)"
    if len(rows) <= header_idx + 1:
        return False, "weather header present but no forecast rows"
    return True, "ok"


# ------------------------------------------------------------------
# Course / tournament resolution
# ------------------------------------------------------------------

def _pick_event_from_dg_schedule(data_dir: Path, today: datetime) -> Optional[Dict[str, Any]]:
    sched_path = data_dir / "dg_schedule.csv"
    if not sched_path.exists():
        return None
    with sched_path.open("r", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return None

    today_str = today.strftime("%Y-%m-%d")
    parsed: List[Tuple[str, Dict[str, Any]]] = []
    for r in rows:
        # dg_schedule.csv can also carry DP World / Korn Ferry events; weather is PGA only.
        if str(r.get("tour") or "pga").strip().lower() not in ("pga", "opp", ""):
            continue
        sd = str(r.get("start_date") or "").strip()[:10]
        if sd:
            parsed.append((sd, r))
    if not parsed:
        return None
    parsed.sort(key=lambda x: x[0])

    # Prefer in-progress (started within last 4 days) or soonest upcoming
    for sd, r in parsed:
        try:
            dt = datetime.strptime(sd, "%Y-%m-%d")
            end_str = (dt.toordinal() + 3)
            if dt.toordinal() <= today.toordinal() <= end_str:
                return r
        except ValueError:
            continue
    for sd, r in parsed:
        if sd >= today_str:
            return r
    return parsed[-1][1]


def _pick_event_from_upcoming_field(data_dir: Path) -> Tuple[str, str]:
    field_path = data_dir / "upcoming_field.csv"
    if not field_path.exists():
        return "", ""
    try:
        if str(ROOT / "scripts") not in sys.path:
            sys.path.insert(0, str(ROOT / "scripts"))
        from field_utils import load_current_pga_field  # type: ignore

        df = load_current_pga_field(field_path)
        if df is not None and not df.empty:
            ev = str(df["event_name"].dropna().iloc[0]) if "event_name" in df.columns else ""
            course = str(df["course_name"].dropna().iloc[0]) if "course_name" in df.columns else ""
            return ev.strip(), course.strip()
    except Exception:
        pass

    # Lightweight pure-CSV fallback (no pandas required)
    with field_path.open("r", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            ev = str(r.get("event_name") or "").strip()
            course = str(r.get("course_name") or "").strip()
            if ev or course:
                return ev, course
    return "", ""


def _lookup_preview_coords(data_dir: Path, course_name: str, event_name: str) -> Optional[Tuple[str, float, float]]:
    preview_path = data_dir / "pre_tournament_preview.csv"
    if not preview_path.exists():
        return None
    course_low = course_name.strip().lower()
    event_low = event_name.strip().lower()
    if not course_low and not event_low:
        return None

    with preview_path.open("r", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            c = str(r.get("COURSE NAME") or r.get("Course Name") or "").strip()
            t = str(r.get("TOURNAMENT") or r.get("Tournament") or "").strip()
            lat = parse_coord(r.get("Latitude Tournament"))
            lon = parse_coord(r.get("Longitude Tournament"))
            if lat is None or lon is None:
                continue
            c_low, t_low = c.lower(), t.lower()
            if (course_low and c_low and (course_low in c_low or c_low in course_low)) or (
                event_low and t_low and (event_low in t_low or t_low in event_low)
            ):
                return (c or course_name, lat, lon)
    return None


def _lookup_builtin_coords(course_name: str, event_name: str = "") -> Optional[Tuple[str, float, float]]:
    haystack = f"{course_name} {event_name}".lower()
    for key, val in PGA_COURSE_COORDS.items():
        if key in haystack:
            return val
    return None


def geocode_open_meteo(query: str, timeout: int = 20) -> Optional[Tuple[str, float, float]]:
    """Resolve a course/city name to (name, lat, lon) via Open-Meteo's free geocoding API."""
    q = (query or "").strip()
    if not q:
        return None
    url = f"{OPEN_METEO_GEOCODE_URL}?{urllib.parse.urlencode({'name': q, 'count': 1, 'language': 'en', 'format': 'json'})}"
    req = urllib.request.Request(url, headers={"User-Agent": "925Sports-weather-bot/2.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    results = data.get("results") or []
    if not results:
        return None
    top = results[0]
    lat, lon = top.get("latitude"), top.get("longitude")
    if lat is None or lon is None:
        return None
    return (str(top.get("name") or q), float(lat), float(lon))


def resolve_course_target(
    data_dir: Path,
    event_override: str = "",
    course_override: str = "",
    lat_override: Optional[float] = None,
    lon_override: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """Resolve {event_name, course_name, lat, lon, source} for the target tournament."""
    today = datetime.now(timezone.utc)
    event_name = event_override.strip()
    course_name = course_override.strip()
    location_hint = ""

    # 1. Explicit lat/lon override
    if lat_override is not None and lon_override is not None:
        return {
            "event_name": event_name or course_name or "PGA Tour Event",
            "course_name": course_name or event_name or f"{lat_override:.4f}, {lon_override:.4f}",
            "lat": float(lat_override),
            "lon": float(lon_override),
            "source": "cli-override",
        }

    # 2. Data Golf schedule (carries exact latitude & longitude)
    sched = _pick_event_from_dg_schedule(data_dir, today)
    if sched:
        if not event_name:
            event_name = str(sched.get("event_name") or "").strip()
        if not course_name:
            course_name = str(sched.get("course") or sched.get("course_name") or "").strip()
        location_hint = str(sched.get("location") or "").strip()
        lat = parse_coord(sched.get("latitude"))
        lon = parse_coord(sched.get("longitude"))
        if lat is not None and lon is not None and not course_override:
            return {
                "event_name": event_name or course_name,
                "course_name": course_name or event_name,
                "lat": lat,
                "lon": lon,
                "source": "dg_schedule",
            }

    # 3. upcoming_field.csv for current event/course name
    if not event_name or not course_name:
        uf_ev, uf_course = _pick_event_from_upcoming_field(data_dir)
        event_name = event_name or uf_ev
        course_name = course_name or uf_course

    # 4. pre_tournament_preview.csv coordinates
    prev = _lookup_preview_coords(data_dir, course_name, event_name)
    if prev:
        return {
            "event_name": event_name or prev[0],
            "course_name": course_name or prev[0],
            "lat": prev[1],
            "lon": prev[2],
            "source": "pre_tournament_preview",
        }

    # 5. Built-in PGA Tour course coordinates
    builtin = _lookup_builtin_coords(course_name, event_name)
    if builtin:
        return {
            "event_name": event_name or builtin[0],
            "course_name": course_name or builtin[0],
            "lat": builtin[1],
            "lon": builtin[2],
            "source": "builtin-lookup",
        }

    # 6. Open-Meteo geocoding API fallback
    for query in (course_name, location_hint, event_name):
        if not query:
            continue
        try:
            geo = geocode_open_meteo(query)
            if geo:
                return {
                    "event_name": event_name or geo[0],
                    "course_name": course_name or geo[0],
                    "lat": geo[1],
                    "lon": geo[2],
                    "source": "open-meteo-geocode",
                }
        except Exception as exc:
            print(f"Open-Meteo geocode failed for {query!r}: {exc}")

    return None


# ------------------------------------------------------------------
# Open-Meteo forecast fetch & CSV formatting
# ------------------------------------------------------------------

def fetch_open_meteo_forecast(lat: float, lon: float, forecast_days: int = 7, timeout: int = 30) -> Dict[str, Any]:
    params = {
        "latitude": f"{lat:.4f}",
        "longitude": f"{lon:.4f}",
        "hourly": ",".join([
            "temperature_2m",
            "apparent_temperature",
            "precipitation_probability",
            "precipitation",
            "weather_code",
            "wind_speed_10m",
            "wind_gusts_10m",
            "wind_direction_10m",
            "cloud_cover",
            "relative_humidity_2m",
        ]),
        "temperature_unit": "fahrenheit",
        "wind_speed_unit": "mph",
        "precipitation_unit": "inch",
        "timezone": "auto",
        "forecast_days": str(forecast_days),
    }
    url = f"{OPEN_METEO_FORECAST_URL}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "925Sports-weather-bot/2.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def format_open_meteo_csv(
    forecast: Dict[str, Any],
    course_name: str,
    event_name: str = "",
    updated_dt: Optional[datetime] = None,
) -> str:
    """Format Open-Meteo hourly JSON into the exact CSV schema expected by index.html."""
    hourly = forecast.get("hourly") or {}
    times = hourly.get("time") or []
    if not times:
        raise ValueError("Open-Meteo response missing hourly.time")

    temps = hourly.get("temperature_2m") or []
    feels = hourly.get("apparent_temperature") or []
    precip_pct = hourly.get("precipitation_probability") or []
    precip_in = hourly.get("precipitation") or []
    wcodes = hourly.get("weather_code") or []
    winds = hourly.get("wind_speed_10m") or []
    gusts = hourly.get("wind_gusts_10m") or []
    wdirs = hourly.get("wind_direction_10m") or []
    clouds = hourly.get("cloud_cover") or []
    humids = hourly.get("relative_humidity_2m") or []

    now = updated_dt or datetime.now(timezone.utc)
    updated_str = f"{now.month}/{now.day}/{now.year}, {now.hour % 12 or 12}:{now.minute:02d}:{now.second:02d} {'AM' if now.hour < 12 else 'PM'} UTC"
    title = f"{event_name} Weather Forecast" if event_name else f"{course_name} Weather Forecast"
    meta = f"Location: {course_name} | Updated: {updated_str}"

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    empty_tail = [""] * (len(WEATHER_HEADERS) - 1)
    writer.writerow([title] + empty_tail)
    writer.writerow([meta] + empty_tail)
    writer.writerow([""] * len(WEATHER_HEADERS))
    writer.writerow(WEATHER_HEADERS)

    def _at(arr: Sequence[Any], idx: int) -> Any:
        return arr[idx] if idx < len(arr) else None

    for i, ts in enumerate(times):
        dt = datetime.fromisoformat(str(ts))
        date_str = f"{dt.strftime('%a %b')} {dt.day}"
        time_str = f"{dt.hour % 12 or 12}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"
        writer.writerow([
            date_str,
            time_str,
            _fmt_num(_at(temps, i), 1),
            _fmt_num(_at(feels, i), 1),
            _fmt_num(_at(precip_pct, i), 0),
            _fmt_num(_at(precip_in, i), 2),
            wmo_to_conditions(_at(wcodes, i)),
            _fmt_num(_at(winds, i), 1),
            _fmt_num(_at(gusts, i), 1),
            deg_to_compass(_at(wdirs, i)),
            _fmt_num(_at(clouds, i), 0),
            _fmt_num(_at(humids, i), 0),
        ])

    return buf.getvalue()


def fetch_weather_text(url: str = WEATHER_URL, timeout: int = 60) -> str:
    """Legacy Google Sheet fallback."""
    req = urllib.request.Request(url, headers={"User-Agent": "925Sports-weather-bot/2.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    return raw.decode("utf-8-sig", errors="replace")


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Fetch tournament weather CSV from Open-Meteo (with Sheet fallback).")
    p.add_argument("--data-dir", default=str(DATA), help="Data directory (default: data/)")
    p.add_argument("--out", default="", help="Output CSV path (default: <data-dir>/weather.csv)")
    p.add_argument("--event", default="", help="Override event name")
    p.add_argument("--course", default="", help="Override course name")
    p.add_argument("--lat", type=float, default=None, help="Override latitude")
    p.add_argument("--lon", type=float, default=None, help="Override longitude")
    p.add_argument("--days", type=int, default=7, help="Forecast days (default: 7)")
    p.add_argument("--no-sheet-fallback", action="store_true", help="Disable legacy Google Sheet fallback")
    return p.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    data_dir = Path(args.data_dir)
    out_path = Path(args.out) if args.out else data_dir / "weather.csv"
    data_dir.mkdir(parents=True, exist_ok=True)

    text: Optional[str] = None
    source_used = ""

    # Primary path: direct Open-Meteo API (free, no key, avoids shared Apps Script 429s)
    target = resolve_course_target(
        data_dir,
        event_override=args.event,
        course_override=args.course,
        lat_override=args.lat,
        lon_override=args.lon,
    )
    if target:
        try:
            print(
                f"Fetching Open-Meteo forecast for {target['course_name']} "
                f"({target['lat']:.4f}, {target['lon']:.4f}) via {target['source']}..."
            )
            forecast = fetch_open_meteo_forecast(target["lat"], target["lon"], forecast_days=args.days)
            text = format_open_meteo_csv(
                forecast,
                course_name=target["course_name"],
                event_name=target["event_name"],
            )
            source_used = f"open-meteo ({target['source']})"
        except Exception as exc:
            print(f"Direct Open-Meteo fetch failed: {exc}")
    else:
        print("Could not resolve course coordinates for direct Open-Meteo fetch.")

    # Last-resort fallback: legacy Google Sheet (still strictly validated)
    if text is None and not args.no_sheet_fallback:
        print("Falling back to legacy weather Google Sheet...")
        try:
            text = fetch_weather_text()
            source_used = "google-sheet-fallback"
        except Exception as exc:
            print(f"Legacy weather sheet fetch failed: {exc}")

    if text is None:
        print(f"All weather sources failed; keeping existing {out_path} unchanged")
        return 1

    ok, reason = validate_weather_csv(text)
    if not ok:
        print(f"Weather payload rejected ({source_used}): {reason}")
        print(f"Keeping existing {out_path} unchanged")
        return 1

    _atomic_write_text(out_path, text)
    print(f"Wrote {out_path} via {source_used} ({len(text)} bytes, {text.count(chr(10))} lines)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
