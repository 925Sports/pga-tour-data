#!/usr/bin/env python3
"""Pull tournament weather from Google Sheets → data/weather.csv

The sheet itself can contain an upstream error message (e.g.
"Error fetching weather: Open-Meteo HTTP 429") when the Apps Script that
fills it fails. Such payloads must never overwrite the last good
data/weather.csv, so they are rejected and the script exits non-zero.
"""
from __future__ import annotations

import csv
import io
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = DATA / "weather.csv"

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
            # Show the offending line for debugging.
            line = next((ln for ln in stripped.splitlines() if marker in ln.lower()), "")
            return False, f"error marker {marker!r} found: {line.strip()[:160]!r}"

    try:
        rows = [r for r in csv.reader(io.StringIO(stripped)) if any(c.strip() for c in r)]
    except csv.Error as e:
        return False, f"not parseable as CSV: {e}"
    if len(rows) < 2:
        return False, "no data rows"

    # The sheet has a title/location preamble, then a header row containing "Date".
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


def fetch_weather_text(url: str = WEATHER_URL, timeout: int = 60) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "925Sports-weather-bot/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    # Google sometimes serves UTF-8 BOM
    return raw.decode("utf-8-sig", errors="replace")


def main() -> int:
    DATA.mkdir(parents=True, exist_ok=True)
    try:
        text = fetch_weather_text()
    except Exception as e:
        print("Weather fetch failed:", e)
        print(f"Keeping existing {OUT} unchanged")
        return 1

    ok, reason = validate_weather_csv(text)
    if not ok:
        print(f"Weather payload rejected: {reason}")
        print(f"Keeping existing {OUT} unchanged")
        return 1

    OUT.write_text(text, encoding="utf-8")
    print(f"Wrote {OUT} ({len(text)} bytes, {text.count(chr(10))} lines)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
