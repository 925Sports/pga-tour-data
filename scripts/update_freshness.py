#!/usr/bin/env python3
"""Write data/freshness.json describing how fresh each data file really is.

For every data/*.csv (plus data/*.json except freshness.json itself) record:
  - rows:            data row count (CSV only, header excluded)
  - bytes:           file size
  - git_commit:      short SHA of the last commit that touched the file
  - git_updated_at:  committer time of that commit (UTC ISO-8601)
  - source_updated_at / source_column:
        newest value of a source timestamp column (updated_at, last_updated,
        "Last Update", ...) when the file has one. NOTE: several slate scripts
        stamp updated_at with the run time, so compare with content dates.
  - latest_date / latest_date_column:
        newest parseable date in a content date column (date, date_start,
        event_completed, "Match Date", "Game Start Time", ...)
  - event / event_column:
        most common event/tournament name (generic DK slate labels such as
        "Round 3" / "Showdown" are ignored)
  - status:          "ok", "empty", or "error" (file content is an error message)
  - notes:           human-readable warnings (e.g. error payload, stale content)

Standard library only. Usage: python scripts/update_freshness.py
"""
from __future__ import annotations

import csv
import io
import json
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = DATA / "freshness.json"

SOURCE_TS_COLUMNS = ["updated_at", "last_updated", "last update", "updated", "generated_at", "fetched_at"]
DATE_COLUMNS = [
    "date", "date_start", "event_completed", "match date", "game start time",
    "game_start", "tournament finishing date", "start_date", "event_date",
]
EVENT_COLUMNS = ["field_event_name", "event_name", "tournament", "event", "event name", "slate-tournament"]

GENERIC_SLATE_RE = re.compile(
    r"^\s*(?:(?:early\s+|late\s+)?showdown(?:\s*[:\-]\s*round(?:\s*\d+)?)?|"
    r"(?:round|rd)\s*\.?\s*[1-4]|classic|main(?:\s+slate)?)\s*$",
    re.I,
)
ERROR_MARKERS = ("error fetching", "http 429", "too many requests", "<html", "<!doctype")

DATE_FORMATS = [
    "%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
    "%m/%d/%Y", "%m/%d/%y", "%m/%d/%Y %I:%M %p", "%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %H:%M",
    "%b %d, %Y", "%B %d, %Y", "%Y-%m-%d %H:%M UTC",
]


def decode_bytes(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def parse_dt(value: str) -> datetime | None:
    v = (value or "").strip()
    if not v:
        return None
    iso = v.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(iso)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(v, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    # Excel serial dates (e.g. 45662) seen in some log exports
    if re.fullmatch(r"4\d{4}(?:\.\d+)?", v):
        try:
            serial = float(v)
            return datetime.fromordinal(datetime(1899, 12, 30).toordinal() + int(serial)).replace(tzinfo=timezone.utc)
        except (ValueError, OverflowError):
            return None
    return None


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def git_info(path: Path) -> tuple[str | None, str | None]:
    rel = path.relative_to(ROOT).as_posix()
    try:
        out = subprocess.run(
            ["git", "log", "-1", "--format=%h|%cI", "--", rel],
            cwd=ROOT, capture_output=True, text=True, timeout=30, check=False,
        ).stdout.strip()
    except Exception:
        return None, None
    if not out or "|" not in out:
        return None, None
    sha, when = out.split("|", 1)
    dt = parse_dt(when)
    return sha or None, iso(dt) or when


def find_col(header: list[str], candidates: list[str]) -> str | None:
    lower = {h.strip().lower(): h for h in header}
    for c in candidates:
        if c in lower:
            return lower[c]
    return None


def analyze_csv(path: Path) -> dict:
    text = decode_bytes(path.read_bytes())
    info: dict = {"rows": 0, "status": "ok", "notes": []}

    head = text[:2000].lower()
    for marker in ERROR_MARKERS:
        if marker in head:
            info["status"] = "error"
            info["notes"].append(f"file contains error text ({marker!r})")
            break

    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        info["status"] = "empty"
        info["notes"].append("file is empty")
        return info
    header = rows[0]
    body = [r for r in rows[1:] if any(c.strip() for c in r)]
    info["rows"] = len(body)
    if not body and info["status"] == "ok":
        info["status"] = "empty"
        info["notes"].append("header only, no data rows")

    def col_values(col: str) -> list[str]:
        i = header.index(col)
        return [r[i].strip() for r in body if len(r) > i and r[i].strip()]

    src_col = find_col(header, SOURCE_TS_COLUMNS)
    if src_col:
        parsed = [d for d in (parse_dt(v) for v in col_values(src_col)) if d]
        if parsed:
            info["source_column"] = src_col
            info["source_updated_at"] = iso(max(parsed))

    date_col = find_col(header, DATE_COLUMNS)
    if date_col:
        parsed = [d for d in (parse_dt(v) for v in col_values(date_col)) if d]
        if parsed:
            info["latest_date_column"] = date_col
            info["latest_date"] = max(parsed).strftime("%Y-%m-%d")

    ev_col = find_col(header, EVENT_COLUMNS)
    if ev_col:
        vals = [v for v in col_values(ev_col) if v.lower() not in {"nan", "none"} and not GENERIC_SLATE_RE.match(v)]
        tour_col = find_col(header, ["tour"])
        if tour_col and ev_col != "field_event_name":
            ti, ei = header.index(tour_col), header.index(ev_col)
            pga_vals = [
                r[ei].strip() for r in body
                if len(r) > max(ti, ei) and r[ti].strip().lower() in {"pga", "pgat", "pga tour"}
                and r[ei].strip() and not GENERIC_SLATE_RE.match(r[ei].strip())
            ]
            if pga_vals:
                vals = pga_vals
        if vals:
            info["event_column"] = ev_col
            info["event"] = Counter(vals).most_common(1)[0][0]
            others = sorted(set(vals) - {info["event"]})
            if others:
                info["events_all"] = [info["event"]] + others[:9]

    # Weather-style sheets keep "Updated: ..." in a preamble cell
    if "source_updated_at" not in info:
        m = re.search(r"Updated:\s*([0-9]{1,2}/[0-9]{1,2}/[0-9]{4},?\s*[0-9]{1,2}:[0-9]{2}(?::[0-9]{2})?\s*[AP]M)", text[:2000], re.I)
        if m:
            dt = parse_dt(m.group(1).replace(",", ""))
            if dt:
                info["source_column"] = "Updated (sheet preamble)"
                info["source_updated_at"] = iso(dt)
    return info


def analyze_json(path: Path) -> dict:
    info: dict = {"status": "ok", "notes": []}
    try:
        obj = json.loads(decode_bytes(path.read_bytes()) or "null")
    except json.JSONDecodeError as e:
        info["status"] = "error"
        info["notes"].append(f"invalid JSON: {e}")
        return info
    if isinstance(obj, list):
        info["rows"] = len(obj)
    elif isinstance(obj, dict):
        info["rows"] = len(obj)
    else:
        info["rows"] = 0
    return info


def main() -> int:
    if not DATA.exists():
        print(f"{DATA} not found")
        return 1
    files = sorted(p for p in DATA.iterdir() if p.is_file() and p.suffix.lower() in {".csv", ".json"} and p.name != OUT.name)
    result: dict = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "note": (
            "git_updated_at = last commit touching the file. source_updated_at = timestamp "
            "column inside the file (may be the pipeline run time). latest_date / event = "
            "content-based signals of which slate/date the data actually covers."
        ),
        "files": {},
    }
    for path in files:
        entry: dict = {"bytes": path.stat().st_size}
        try:
            entry.update(analyze_csv(path) if path.suffix.lower() == ".csv" else analyze_json(path))
        except Exception as e:  # never let one bad file break the manifest
            entry.update({"status": "error", "notes": [f"could not analyze: {e}"]})
        sha, when = git_info(path)
        entry["git_commit"] = sha
        entry["git_updated_at"] = when
        entry["notes"] = entry.get("notes") or []
        # Order keys nicely
        ordered = {k: entry.get(k) for k in (
            "status", "rows", "bytes", "git_commit", "git_updated_at",
            "source_updated_at", "source_column", "latest_date", "latest_date_column",
            "event", "event_column", "events_all", "notes",
        ) if k in entry and not (k in {"events_all"} and not entry.get(k))}
        result["files"][path.name] = ordered

    # Keep the previous generated_at when nothing else changed, so an unchanged
    # manifest does not create a commit on every workflow run.
    if OUT.exists():
        try:
            prev = json.loads(OUT.read_text(encoding="utf-8"))
            if prev.get("files") == result["files"] and prev.get("generated_at"):
                result["generated_at"] = prev["generated_at"]
        except Exception:
            pass

    OUT.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    bad = [n for n, f in result["files"].items() if f.get("status") != "ok"]
    print(f"Wrote {OUT.relative_to(ROOT)} ({len(files)} files)" + (f"; attention: {', '.join(bad)}" if bad else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
