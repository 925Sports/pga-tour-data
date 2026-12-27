#!/usr/bin/env python3
"""Keep data/player_info.csv and data/player_ties.csv current automatically.

What it does
------------
1. Scans the current golfer universe:
     - data/dg_field_updates.csv (if present) or data/dg_field.csv (Data Golf field updates)
     - data/upcoming_field.csv
     - data/dg_skill_ratings.csv
     - the latest data/pga_tour_player_logs_<year>_PGA.csv
   and finds golfers who are missing from data/player_info.csv (accent-, order-,
   initial- and nickname-insensitive matching, so "Joe Dean" == "Joseph Dean").
2. Enriches each missing golfer from free/public sources:
     - Data Golf get-player-list / field files (name, dg_id, country, amateur flag, PGA Tour player id)
     - English Wikipedia (MediaWiki API): infobox birth_place, residence, college, height,
       weight, birth_date; the college article for the college city/state.
   Lookups are cached (data/player_bio_cache.json), rate limited and retried; a player
   who cannot be found is still appended with whatever is known (blanks use the
   sheet's own "N/A" / "None" conventions) so the run never fails because of one player.
3. Appends the new golfers to data/player_info.csv. Every existing byte is preserved:
   new rows are only appended after the existing content. With --backfill, blank
   cells of existing rows may be filled, but non-blank cells are never changed.
4. For data/player_ties.csv, builds BIRTH LOCATION / COLLEGE / PLAYS FROM / RECIDENCE
   rows (same schema, same "RECIDENCE" spelling) for scanned golfers that have no
   ties rows yet, geocoding locations from a local cache built out of the existing
   ties sheet plus OpenStreetMap Nominatim (polite User-Agent, <= 1 request/second).
   Distances are haversine miles (R = 3958.7613, same as the hub) to the upcoming
   tournament venue and labelled with the sheet's Excel formula:
     blank -> Not Listed, <15 Extremely Likely, <30 Very Likely, <60 Likely,
     <100 Possible, otherwise Not Likely.
   Existing ties rows are never modified.

Usage
-----
  python scripts/update_player_info.py                 # update files in place
  python scripts/update_player_info.py --dry-run       # report only, write nothing
  python scripts/update_player_info.py --offline       # no network (caches + local data only)
  python scripts/update_player_info.py --backfill      # also fill blank cells on existing info rows
  python scripts/update_player_info.py --max-players 25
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
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"

USER_AGENT = "925Sports-PGA-Tools/1.0 (https://github.com/925Sports/pga-tour-data; player info updater)"
EARTH_RADIUS_MILES = 3958.7613  # same constant as index.html haversineMiles()

INFO_FILE = "player_info.csv"
TIES_FILE = "player_ties.csv"
GEOCODE_CACHE = "geocode_cache.json"
BIO_CACHE = "player_bio_cache.json"

TIE_TYPES = ["BIRTH LOCATION", "COLLEGE", "PLAYS FROM", "RECIDENCE"]


# ---------------------------------------------------------------------------
# Name handling (mirrors index.html nameTokens / nameKey)
# ---------------------------------------------------------------------------

_SPECIAL_FOLD = str.maketrans({
    "ø": "o", "Ø": "O", "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE",
    "ß": "ss", "đ": "d", "Đ": "D", "ł": "l", "Ł": "L", "ð": "d", "þ": "th",
})

FIRST_NAME_ALIASES = {
    "matt": ["matthew"], "matthew": ["matt"],
    "mike": ["michael"], "michael": ["mike"],
    "chris": ["christopher", "christian"], "christopher": ["chris"], "christian": ["chris"],
    "nick": ["nicholas", "nicolas", "nico"], "nicholas": ["nick", "nico", "nicolas"],
    "nicolas": ["nico", "nick", "nicholas"], "nico": ["nicolas", "nicholas", "nick"],
    "alex": ["alexander", "alexis"], "alexander": ["alex"],
    "will": ["william", "bill", "billy"], "william": ["will", "bill", "billy"],
    "bill": ["william", "will", "billy"], "billy": ["william", "will", "bill"],
    "joe": ["joseph"], "joseph": ["joe"],
    "jim": ["james", "jimmy"], "james": ["jim", "jimmy"], "jimmy": ["jim", "james"],
    "tom": ["thomas", "tommy"], "thomas": ["tom", "tommy"], "tommy": ["tom", "thomas"],
    "tony": ["anthony"], "anthony": ["tony"],
    "andy": ["andrew"], "andrew": ["andy", "drew"], "drew": ["andrew", "andy"],
    "ben": ["benjamin"], "benjamin": ["ben"],
    "sam": ["samuel", "sammy"], "samuel": ["sam"],
    "rob": ["robert", "bob", "bobby"], "robert": ["rob", "bob", "bobby"],
    "bob": ["robert", "rob"], "bobby": ["robert", "rob", "bob"],
    "rick": ["richard", "ricky"], "richard": ["rick", "rich", "ricky"], "rich": ["richard"],
    "dan": ["daniel", "danny"], "daniel": ["dan", "danny"], "danny": ["dan", "daniel"],
    "steve": ["steven", "stephen"], "steven": ["steve", "stephen"], "stephen": ["steve", "steven"],
    "pat": ["patrick"], "patrick": ["pat"],
    "cam": ["cameron"], "cameron": ["cam"],
    "josh": ["joshua"], "joshua": ["josh"],
    "jon": ["jonathan", "john"], "jonathan": ["jon", "john"], "john": ["jon", "jonathan", "jack"],
    "jack": ["john", "jackson"],
    "phil": ["philip", "phillip"], "philip": ["phil"], "phillip": ["phil"],
    "ed": ["edward", "eddie"], "edward": ["ed", "eddie"], "eddie": ["ed", "edward"],
    "greg": ["gregory"], "gregory": ["greg"],
    "kris": ["kristoffer", "kristian", "kristopher"], "kristoffer": ["kris"],
    "zach": ["zachary"], "zachary": ["zach"],
    "nate": ["nathan", "nathaniel"], "nathan": ["nate"],
    "fred": ["frederick"], "frederick": ["fred"],
    "jeff": ["jeffrey", "jeffery"], "jeffrey": ["jeff"],
    "tim": ["timothy"], "timothy": ["tim"],
    "dave": ["david"], "david": ["dave"],
    "charlie": ["charles"], "charles": ["charlie", "chuck"],
    "ted": ["theodore"], "teddy": ["theodore"],
    "hennie": ["hendrik"], "hendrik": ["hennie"],
    "nacho": ["ignacio"], "ignacio": ["nacho"],
    "abe": ["abraham"],
    "vince": ["vincent"], "vincent": ["vince"],
    "ron": ["ronald"], "ronald": ["ron", "ronnie"],
    "don": ["donald"], "donald": ["don", "donnie"],
    "larry": ["lawrence"],
    "jerry": ["gerald", "jerome"],
    "freddy": ["frederick", "fred"],
}


def strip_diacritics(s: str) -> str:
    s = str(s or "").translate(_SPECIAL_FOLD)
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def name_tokens(n: str) -> List[str]:
    s = strip_diacritics(str(n or "").strip().lower())
    if not s:
        return []
    if "," in s:
        parts = [p.strip() for p in s.split(",") if p.strip()]
        if len(parts) >= 2:
            suffixes = [p for p in parts[1:] if re.fullmatch(r"(jr|sr|ii|iii|iv|v)\.?", p)]
            rest = [p for p in parts[1:] if p not in suffixes]
            if rest:
                s = " ".join(rest) + " " + parts[0] + " " + " ".join(suffixes)
    s = s.replace(".", " ")
    s = re.sub(r"\b(jr|sr|ii|iii|iv|v)\b\.?", " ", s)
    parts = [p for p in re.split(r"[^a-z0-9]+", s) if p]
    # "M J Daffue" (from "M.J. Daffue") -> "mj daffue" (before middle initials are dropped)
    if len(parts) >= 3 and all(len(p) == 1 for p in parts[:-1]):
        parts = ["".join(parts[:-1]), parts[-1]]
    elif len(parts) >= 4 and all(len(p) == 1 for p in parts[:-2]):
        # "S T Lee Smith" style: initials followed by a compound surname
        parts = ["".join(parts[:-2])] + parts[-2:]
    if len(parts) >= 3:
        first, last = parts[0], parts[-1]
        mid = [p for p in parts[1:-1] if len(p) > 1]
        parts = [first] + mid + [last]
    return parts


def name_key(n: str) -> str:
    return "".join(name_tokens(n))


def first_names_compatible(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    if b in FIRST_NAME_ALIASES.get(a, []) or a in FIRST_NAME_ALIASES.get(b, []):
        return True
    if len(a) >= 3 and len(b) >= 3 and (a.startswith(b) or b.startswith(a)):
        return True
    # Bare initials ("S. Lee", "T. Kim") are too ambiguous on their own; they are
    # resolved separately and only when exactly one existing player fits.
    return False


def _edit_distance_le1(a: str, b: str) -> bool:
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1 or min(len(a), len(b)) < 5:
        return False
    if len(a) == len(b):
        return sum(1 for x, y in zip(a, b) if x != y) == 1
    if len(a) > len(b):
        a, b = b, a
    for i in range(len(b)):
        if b[:i] + b[i + 1:] == a:
            return True
    return False


def names_equivalent(a: str, b: str) -> bool:
    """Conservative same-person check used to avoid duplicate curated rows."""
    ta, tb = name_tokens(a), name_tokens(b)
    if not ta or not tb:
        return False
    if "".join(ta) == "".join(tb):
        return True
    fa, fb = ta[0], tb[0]
    la, lb = ta[-1], tb[-1]
    # Same surname + compatible first name (nickname / initial)
    if la == lb and first_names_compatible(fa, fb):
        return True
    # Nickname vs full first name inside compound names ("Nacho Elvira" vs "Ignacio Elvira Mijares")
    if (la in tb[1:] or lb in ta[1:]) and (fb in FIRST_NAME_ALIASES.get(fa, []) or fa in FIRST_NAME_ALIASES.get(fb, [])):
        return True
    # Compound surnames: "Angel Hidalgo" vs "Angel Hidalgo Jordan",
    # "Yuvraj Singh Sandhu" vs "Yuvraj Sandhu", "Brandon Robinson Thompson" vs "Brandon R-Thompson" handled by key?
    sa, sb = set(ta), set(tb)
    if (sa <= sb or sb <= sa) and len(sa & sb) >= 2 and first_names_compatible(fa, fb):
        return True
    # Surname spelling variant (Follet-Smith vs Follett-Smith) with same first name
    if first_names_compatible(fa, fb) and fa == fb and _edit_distance_le1(la, lb):
        return True
    if fa == fb and len(ta) >= 2 and len(tb) >= 2:
        ja, jb = "".join(ta[1:]), "".join(tb[1:])
        if _edit_distance_le1(ja, jb):
            return True
    return False


def _initials_of(raw: str) -> str:
    """Leading initials written with periods, e.g. 'Kim, T.K.' -> 'tk', 'M.J. Daffue' -> 'mj'."""
    s = strip_diacritics(str(raw or "").lower())
    if "," in s:
        parts = [p.strip() for p in s.split(",") if p.strip()]
        if len(parts) >= 2:
            s = " ".join(parts[1:]) + " " + parts[0]
    m = re.match(r"\s*((?:[a-z]\.\s*){1,3})", s)
    if m:
        return re.sub(r"[^a-z]", "", m.group(1))
    m = re.match(r"\s*([a-z])\s+", s)
    return m.group(1) if m else ""


def initial_match(a: str, b: str) -> bool:
    """'T.K. Kim' vs 'Tom Kim': one side is written as initials and the other's first name starts with them."""
    ta, tb = name_tokens(a), name_tokens(b)
    if len(ta) < 2 or len(tb) < 2 or ta[-1] != tb[-1]:
        return False
    ia, ib = _initials_of(a), _initials_of(b)
    if ia and not ib and len(tb[0]) > len(ia) - 1 and tb[0].startswith(ia[0]):
        return True
    if ib and not ia and len(ta[0]) > len(ib) - 1 and ta[0].startswith(ib[0]):
        return True
    return False


def display_name_from_dg(raw: str) -> str:
    """'Scheffler, Scottie' -> 'Scottie Scheffler'; 'Card III, Jay' -> 'Jay Card III'."""
    raw = str(raw or "").strip()
    if "," not in raw:
        return raw
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if len(parts) < 2:
        return raw.replace(",", "").strip()
    last = parts[0]
    suffixes = [p for p in parts[1:] if re.fullmatch(r"(Jr\.?|Sr\.?|II|III|IV|V)", p, flags=re.I)]
    first = " ".join(p for p in parts[1:] if p not in suffixes)
    out = f"{first} {last}".strip()
    if suffixes:
        suf = suffixes[0]
        if suf.lower().startswith(("jr", "sr")) and not suf.endswith("."):
            suf += "."
        out += f" {suf}"
    return out


# ---------------------------------------------------------------------------
# Distance + labels
# ---------------------------------------------------------------------------

def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> Optional[float]:
    if any(v is None for v in (lat1, lon1, lat2, lon2)):
        return None
    r = math.radians
    dlat = r(lat2 - lat1)
    dlon = r(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(r(lat1)) * math.cos(r(lat2)) * math.sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * math.asin(min(1.0, math.sqrt(a)))


def local_ties_label(miles: Any) -> str:
    """Excel: =IF(ISBLANK(E2),"Not Listed",IF(E2<15,"Extremely Likely",IF(E2<30,"Very Likely",
    IF(E2<60,"Likely",IF(E2<100,"Possible","Not Likely")))))"""
    if miles is None or miles == "":
        return "Not Listed"
    try:
        d = float(miles)
    except (TypeError, ValueError):
        return "Not Listed"
    if math.isnan(d):
        return "Not Listed"
    if d < 15:
        return "Extremely Likely"
    if d < 30:
        return "Very Likely"
    if d < 60:
        return "Likely"
    if d < 100:
        return "Possible"
    return "Not Likely"


def parse_latlon(raw: Any) -> Optional[float]:
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    m = re.search(r"(-?\d+(?:\.\d+)?)\s*°?\s*([NSEW])?", s, flags=re.I)
    if not m:
        return None
    v = float(m.group(1))
    hemi = (m.group(2) or "").upper()
    if hemi in ("S", "W"):
        v = -abs(v)
    elif hemi in ("N", "E"):
        v = abs(v)
    return v


def fmt_player_lat(lat: float) -> str:
    return f"{abs(lat):.4f}° {'N' if lat >= 0 else 'S'}"


def fmt_player_lon(lon: float) -> str:
    return f"{abs(lon):.4f}° {'E' if lon >= 0 else 'W'}"


def fmt_tourn_lat(lat: float) -> str:
    return f"{abs(lat):.4f}°{'N' if lat >= 0 else 'S'}"


def fmt_tourn_lon(lon: float) -> str:
    return f"{abs(lon):.4f}°{'E' if lon >= 0 else 'W'}"


def fmt_miles(d: float) -> str:
    s = f"{d:.7f}".rstrip("0").rstrip(".")
    return s or "0"


# ---------------------------------------------------------------------------
# CSV helpers that preserve existing bytes
# ---------------------------------------------------------------------------

def read_csv_rows(path: Path) -> Tuple[List[str], List[List[str]]]:
    text = path.read_bytes().decode("utf-8")
    if text.startswith("\ufeff"):
        text = text[1:]
    rows = list(csv.reader(io.StringIO(text, newline="")))
    if not rows:
        return [], []
    return rows[0], rows[1:]


def serialize_rows(rows: Sequence[Sequence[str]]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    for r in rows:
        w.writerow(list(r))
    return buf.getvalue().encode("utf-8")


def append_rows_preserving_bytes(path: Path, rows: Sequence[Sequence[str]]) -> None:
    """Append rows so the original file content remains an exact byte prefix."""
    if not rows:
        return
    original = path.read_bytes()
    chunk = serialize_rows(rows)
    nl = b"\r\n" if b"\r\n" in original else b"\n"
    prefix = b"" if (not original or original.endswith(b"\n")) else nl
    # keep the original "no trailing newline" convention
    if original and not original.endswith(b"\n") and chunk.endswith(b"\r\n"):
        chunk = chunk[:-2]
    path.write_bytes(original + prefix + chunk)


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

class HttpClient:
    def __init__(self, offline: bool = False, timeout: int = 20, verbose: bool = True):
        self.offline = offline
        self.timeout = timeout
        self.verbose = verbose
        self._last: Dict[str, float] = {}
        self.min_interval = {"en.wikipedia.org": 0.25, "nominatim.openstreetmap.org": 1.1}
        self.calls = 0
        self.failures = 0

    def get_json(self, url: str, retries: int = 3) -> Optional[Any]:
        if self.offline:
            return None
        host = urllib.parse.urlparse(url).netloc
        for attempt in range(1, retries + 1):
            wait = self.min_interval.get(host, 0.2) - (time.monotonic() - self._last.get(host, 0.0))
            if wait > 0:
                time.sleep(wait)
            self._last[host] = time.monotonic()
            self.calls += 1
            try:
                req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    return None
                if exc.code in (429, 500, 502, 503, 504) and attempt < retries:
                    time.sleep(2.0 * attempt)
                    continue
                self.failures += 1
                return None
            except Exception:
                if attempt < retries:
                    time.sleep(1.5 * attempt)
                    continue
                self.failures += 1
                return None
        self.failures += 1
        return None


# ---------------------------------------------------------------------------
# Places / states
# ---------------------------------------------------------------------------

US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa",
    "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MI.": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire",
    "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee",
    "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming", "DC": "District of Columbia",
    "PR": "Puerto Rico",
}
STATE_ABBR = {v: k for k, v in US_STATES.items() if len(k) == 2}
CA_PROVINCES = {
    "AB": "Alberta", "BC": "British Columbia", "MB": "Manitoba", "NB": "New Brunswick",
    "NL": "Newfoundland and Labrador", "NS": "Nova Scotia", "ON": "Ontario",
    "PE": "Prince Edward Island", "QC": "Quebec", "SK": "Saskatchewan",
}
COUNTRY_NAMES = {
    "USA": "United States", "US": "United States", "CAN": "Canada", "ENG": "England",
    "SCO": "Scotland", "WAL": "Wales", "NIR": "Northern Ireland", "IRL": "Ireland",
    "RSA": "South Africa", "AUS": "Australia", "NZL": "New Zealand", "JPN": "Japan",
    "KOR": "South Korea", "CHN": "China", "TPE": "Taiwan", "THA": "Thailand",
    "IND": "India", "SWE": "Sweden", "DEN": "Denmark", "NOR": "Norway", "FIN": "Finland",
    "ESP": "Spain", "FRA": "France", "GER": "Germany", "ITA": "Italy", "AUT": "Austria",
    "BEL": "Belgium", "NED": "Netherlands", "SUI": "Switzerland", "POR": "Portugal",
    "ARG": "Argentina", "CHI": "Chile", "COL": "Colombia", "MEX": "Mexico", "VEN": "Venezuela",
    "BRA": "Brazil", "PAR": "Paraguay", "URU": "Uruguay", "ZIM": "Zimbabwe", "PHI": "Philippines",
    "MAS": "Malaysia", "SGP": "Singapore", "HKG": "Hong Kong", "POL": "Poland", "CZE": "Czech Republic",
    "SVK": "Slovakia", "FIJ": "Fiji", "PUR": "Puerto Rico", "BAH": "Bahamas", "JAM": "Jamaica",
    "ISR": "Israel", "TUR": "Turkey", "RUS": "Russia", "UKR": "Ukraine", "ISL": "Iceland",
    "KEN": "Kenya", "MAR": "Morocco", "CRC": "Costa Rica", "GUA": "Guatemala", "DOM": "Dominican Republic",
}
COUNTRY_ALIASES = {
    "u.s.": "United States", "us": "United States", "usa": "United States", "u.s.a.": "United States",
    "united states": "United States", "united states of america": "United States", "america": "United States",
    "uk": "England", "united kingdom": "England", "great britain": "England",
    "korea": "South Korea", "republic of korea": "South Korea", "south korea": "South Korea",
    "republic of ireland": "Ireland", "chinese taipei": "Taiwan",
}
US_STATE_SET = set(US_STATES.values())
CA_PROV_SET = set(CA_PROVINCES.values())


def normalize_region(region: str) -> str:
    r = re.sub(r"\s+", " ", str(region or "").strip()).strip(" .,")
    if not r:
        return ""
    up = r.upper().rstrip(".")
    if up in US_STATES:
        return US_STATES[up]
    if up in CA_PROVINCES:
        return CA_PROVINCES[up]
    low = r.lower()
    if low in COUNTRY_ALIASES:
        return COUNTRY_ALIASES[low]
    for full in list(US_STATE_SET) + list(CA_PROV_SET):
        if full.lower() == low:
            return full
    return r


def country_from_code(code: str) -> str:
    c = str(code or "").strip()
    if not c:
        return ""
    return COUNTRY_NAMES.get(c.upper(), c if len(c) > 3 else "")


def split_place(text: str) -> Tuple[str, str]:
    """'Aurora, Colorado, U.S.' -> ('Aurora', 'Colorado'); 'Billund, Denmark' -> ('Billund', 'Denmark')."""
    parts = [p.strip() for p in str(text or "").split(",") if p.strip()]
    if not parts:
        return "", ""
    if len(parts) == 1:
        only = normalize_region(parts[0])
        return parts[0], ""
    city = parts[0]
    tail = [normalize_region(p) for p in parts[1:]]
    # drop trailing country when a state/province precedes it
    if len(tail) >= 2 and tail[-1] in ("United States", "Canada") and (tail[-2] in US_STATE_SET or tail[-2] in CA_PROV_SET):
        tail = tail[:-1]
    region = tail[-1] if tail else ""
    if len(tail) >= 2 and tail[0] in US_STATE_SET:
        region = tail[0]
    # "County Antrim Northern Ireland" -> "Northern Ireland"
    if re.match(r"^County\s+", region, flags=re.I):
        for ctry in ("Northern Ireland", "Ireland", "England", "Scotland", "Wales"):
            if region.lower().endswith(" " + ctry.lower()):
                region = ctry
                break
    return city, region


# ---------------------------------------------------------------------------
# Wikipedia
# ---------------------------------------------------------------------------

WIKI_API = "https://en.wikipedia.org/w/api.php"


def _strip_wiki_markup(v: str) -> str:
    v = str(v or "")
    v = re.sub(r"<!--.*?-->", "", v, flags=re.S)
    # multi-valued fields (e.g. two residences) -> keep the first
    v = re.split(r"<br\s*/?>", v, flags=re.I)[0]
    v = re.sub(r"<ref[^>]*/>", "", v)
    v = re.sub(r"<ref.*?</ref>", "", v, flags=re.S)
    v = re.sub(r"<br\s*/?>", ", ", v, flags=re.I)
    v = re.sub(r"\{\{(?:flagicon|flag|nowrap|small|nobold|birth date and age|birth date|bda)[^{}]*\}\}", "", v, flags=re.I)
    # [[A|B]] -> B, [[A]] -> A
    for _ in range(3):
        v = re.sub(r"\[\[(?:[^\[\]|]*\|)?([^\[\]|]*)\]\]", r"\1", v)
    v = re.sub(r"\{\{[^{}]*\}\}", "", v)
    v = v.replace("'''", "").replace("''", "")
    v = re.sub(r"<[^>]+>", "", v)
    v = re.sub(r"\s+", " ", v).strip(" ,;")
    return v


def parse_infobox(wikitext: str, kind: str = "golfer") -> Dict[str, str]:
    """Return raw infobox fields (lower-case keys) of the first infobox."""
    m = re.search(r"\{\{\s*Infobox", wikitext or "", flags=re.I)
    if not m:
        return {}
    start = m.start()
    depth = 0
    i = start
    end = len(wikitext)
    while i < len(wikitext) - 1:
        two = wikitext[i:i + 2]
        if two == "{{":
            depth += 1
            i += 2
            continue
        if two == "}}":
            depth -= 1
            i += 2
            if depth == 0:
                end = i
                break
            continue
        i += 1
    body = wikitext[start + 2:end - 2]
    # split on top-level pipes
    fields: Dict[str, str] = {}
    depth_c = depth_l = 0
    cur = []
    parts = []
    j = 0
    while j < len(body):
        two = body[j:j + 2]
        if two == "{{":
            depth_c += 1
            cur.append(two)
            j += 2
            continue
        if two == "}}":
            depth_c -= 1
            cur.append(two)
            j += 2
            continue
        if two == "[[":
            depth_l += 1
            cur.append(two)
            j += 2
            continue
        if two == "]]":
            depth_l -= 1
            cur.append(two)
            j += 2
            continue
        ch = body[j]
        if ch == "|" and depth_c <= 0 and depth_l <= 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        j += 1
    parts.append("".join(cur))
    for p in parts[1:]:
        if "=" not in p:
            continue
        k, v = p.split("=", 1)
        fields[k.strip().lower()] = v.strip()
    return fields


def parse_birth_date(raw: str) -> str:
    raw = str(raw or "")
    m = re.search(r"\{\{\s*(?:birth date and age|birth date|bda|birth-date and age)\s*\|([^{}]*)\}\}", raw, flags=re.I)
    if m:
        nums = [int(x) for x in re.findall(r"\b\d+\b", m.group(1)) if not re.fullmatch(r"(19|20)\d\d", x) or True]
        parts = [p.strip() for p in m.group(1).split("|")]
        named = dict(p.split("=", 1) for p in parts if "=" in p)
        if named:
            try:
                y, mo, d = int(named.get("year", 0)), int(named.get("month", 0)), int(named.get("day", 0))
                if y and mo and d:
                    return f"{mo}/{d}/{y}"
            except ValueError:
                pass
        positional = [p for p in parts if "=" not in p and re.fullmatch(r"\d+", p)]
        if len(positional) >= 3:
            y, mo, d = int(positional[0]), int(positional[1]), int(positional[2])
            if 1850 < y < 2030 and 1 <= mo <= 12 and 1 <= d <= 31:
                return f"{mo}/{d}/{y}"
    text = _strip_wiki_markup(raw)
    m = re.search(r"([A-Z][a-z]+)\s+(\d{1,2}),\s*(\d{4})", text)
    months = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
    if m and m.group(1).lower() in months:
        return f"{months.index(m.group(1).lower()) + 1}/{int(m.group(2))}/{m.group(3)}"
    m = re.search(r"(\d{1,2})\s+([A-Z][a-z]+)\s+(\d{4})", text)
    if m and m.group(2).lower() in months:
        return f"{months.index(m.group(2).lower()) + 1}/{int(m.group(1))}/{m.group(3)}"
    return ""


def parse_height(raw: str) -> str:
    text = _strip_wiki_markup(raw)
    m = re.search(r"(\d)\s*(?:ft|feet|')\s*(\d{1,2})?\s*(?:in|inches|\")?", text, flags=re.I)
    if m:
        ft = int(m.group(1))
        inch = int(m.group(2) or 0)
        if 4 <= ft <= 7 and 0 <= inch <= 11:
            return f"{ft}'{inch}\""
    m = re.search(r"(\d\.\d+)\s*m\b", text)
    if m:
        inches = round(float(m.group(1)) * 39.3701)
        return f"{inches // 12}'{inches % 12}\""
    m = re.search(r"\b(1\d\d|2[0-2]\d)\s*cm\b", text)
    if m:
        inches = round(int(m.group(1)) / 2.54)
        return f"{inches // 12}'{inches % 12}\""
    return ""


def parse_weight(raw: str) -> str:
    text = _strip_wiki_markup(raw)
    m = re.search(r"(\d{2,3})\s*(?:lb|lbs|pounds)\b", text, flags=re.I)
    if m:
        return m.group(1)
    m = re.search(r"(\d{2,3})\s*kg\b", text, flags=re.I)
    if m:
        return str(round(int(m.group(1)) * 2.20462))
    return ""


def _hatnote_golfer(wikitext: str) -> str:
    """If the page points to a golfer page via a hatnote, return that title."""
    m = re.search(r"\{\{\s*(?:for|about|other people|distinguish)\s*\|.*?golfer.*?\}\}", (wikitext or "")[:1500], flags=re.I)
    if not m:
        return ""
    inner = m.group(0)[2:-2]
    args = [a.strip() for a in inner.split("|")][1:]
    for a in args:
        a = a.strip("[] ")
        if "=" in a:
            continue
        if "(golfer)" in a.lower():
            return a
    return ""


def _is_golfer_page(title: str, wikitext: str) -> bool:
    """Only trust pages that are actually about a golfer (Infobox golfer, or the lead
    sentence says 'golfer'). Pages that merely mention golf, e.g. an archaeologist whose
    page has a hatnote pointing at the golfer, are rejected."""
    text = wikitext or ""
    if re.search(r"\{\{\s*infobox\s+golfer", text[:6000], flags=re.I):
        return True
    body = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    for _ in range(4):
        body = re.sub(r"\{\{[^{}]*\}\}", "", body)
    lead = ""
    for para in body.split("\n"):
        if "'''" in para:
            lead = para
            break
    return bool(re.search(r"\bgolfer\b", lead, flags=re.I))


class Wikipedia:
    def __init__(self, http: HttpClient):
        self.http = http

    def page(self, title: str) -> Optional[Tuple[str, str, Optional[Tuple[float, float]]]]:
        params = {
            "action": "query", "prop": "revisions|coordinates|pageprops", "rvprop": "content",
            "rvslots": "main", "titles": title, "redirects": "1", "format": "json", "formatversion": "2",
        }
        data = self.http.get_json(WIKI_API + "?" + urllib.parse.urlencode(params))
        try:
            p = data["query"]["pages"][0]
        except Exception:
            return None
        if p.get("missing") or "revisions" not in p:
            return None
        content = p["revisions"][0]["slots"]["main"]["content"]
        coords = None
        if p.get("coordinates"):
            c = p["coordinates"][0]
            try:
                coords = (float(c["lat"]), float(c["lon"]))
            except Exception:
                coords = None
        return p.get("title", title), content, coords

    def search(self, query: str, limit: int = 5) -> List[str]:
        params = {"action": "query", "list": "search", "srsearch": query, "srlimit": str(limit), "format": "json"}
        data = self.http.get_json(WIKI_API + "?" + urllib.parse.urlencode(params))
        try:
            return [r["title"] for r in data["query"]["search"]]
        except Exception:
            return []

    def golfer_bio(self, name: str) -> Optional[Dict[str, Any]]:
        candidates = [name, f"{name} (golfer)"]
        tried = set()
        for t in candidates:
            tried.add(t.lower())
            pg = self.page(t)
            if not pg:
                continue
            title, content, _ = pg
            is_dab = bool(re.search(r"\{\{\s*(disambiguation|dab|hndis)", content[:2000], flags=re.I))
            hat = _hatnote_golfer(content)
            if is_dab or (hat and not _is_golfer_page(title, content)):
                alt = hat or f"{name} (golfer)"
                if alt.lower() not in tried:
                    candidates.append(alt)
                continue
            if _is_golfer_page(title, content) and names_equivalent(re.sub(r"\s*\(.*?\)\s*", " ", title), name):
                return self._bio_from(title, content)
        for t in self.search(f"{name} golfer", 5):
            if t.lower() in tried:
                continue
            clean = re.sub(r"\s*\(.*?\)\s*", " ", t).strip()
            if not names_equivalent(clean, name):
                continue
            pg = self.page(t)
            if not pg:
                continue
            title, content, _ = pg
            if _is_golfer_page(title, content):
                return self._bio_from(title, content)
        return None

    def _bio_from(self, title: str, content: str) -> Dict[str, Any]:
        f = parse_infobox(content)
        bio: Dict[str, Any] = {"wiki_title": title}
        bio["birth_place"] = _strip_wiki_markup(f.get("birth_place", ""))
        bio["residence"] = _strip_wiki_markup(f.get("residence", ""))
        college_raw = f.get("college", "")
        # split only on <br> / ';' / '/' so "University of California, Berkeley" stays intact
        colleges = [c.strip() for c in re.split(r"<br\s*/?>|;|\s/\s", college_raw) if c.strip()] if college_raw else []
        bio["college"] = _strip_wiki_markup(colleges[0]) if colleges else ""
        if bio["college"].lower() in ("none", "n/a", "no"):
            bio["college"] = ""
        bio["height"] = parse_height(f.get("height", ""))
        bio["weight"] = parse_weight(f.get("weight", ""))
        bio["birth_date"] = parse_birth_date(f.get("birth_date", ""))
        bio["year_pro"] = _strip_wiki_markup(f.get("year_pro", ""))
        bio["nationality"] = _strip_wiki_markup(f.get("nationality", ""))
        if bio["college"]:
            loc = self.college_location(bio["college"])
            bio["college_city"], bio["college_state"] = loc
        else:
            bio["college_city"], bio["college_state"] = "", ""
        return bio

    def college_location(self, college: str) -> Tuple[str, str]:
        for t in [college, f"{college} (university)"]:
            pg = self.page(t)
            if not pg:
                continue
            _, content, _ = pg
            f = parse_infobox(content)
            city = _strip_wiki_markup(f.get("city", "") or f.get("location", ""))
            state = _strip_wiki_markup(f.get("state", "") or f.get("province", ""))
            country = _strip_wiki_markup(f.get("country", ""))
            if city:
                c, r = split_place(city)
                if not r:
                    r = normalize_region(state) or normalize_region(country)
                r = re.sub(r"\s*\b(postal address|campus)\b.*$", "", r, flags=re.I).strip()
                return c, r
        return "", ""


# ---------------------------------------------------------------------------
# Geocoding
# ---------------------------------------------------------------------------

def location_key(s: str) -> str:
    s = strip_diacritics(str(s or "")).lower()
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s


class Geocoder:
    def __init__(self, cache_path: Path, http: HttpClient):
        self.cache_path = cache_path
        self.http = http
        self.cache: Dict[str, Any] = {}
        if cache_path.exists():
            try:
                self.cache = json.loads(cache_path.read_text(encoding="utf-8"))
            except Exception:
                self.cache = {}
        self.local: Dict[str, Tuple[float, float]] = {}
        self.dirty = False
        self.nominatim_calls = 0

    def seed_from_ties(self, ties_rows: Iterable[Dict[str, str]]) -> None:
        for r in ties_rows:
            loc = (r.get("LOCATION") or "").strip()
            lat = parse_latlon(r.get("Latitude"))
            lon = parse_latlon(r.get("Longitude"))
            if not loc or loc.upper() == "N/A" or lat is None or lon is None:
                continue
            k = location_key(loc)
            self.local.setdefault(k, (lat, lon))
            # also index "city, ST" variants
            city, region = split_place(loc)
            if city and region in STATE_ABBR:
                self.local.setdefault(location_key(f"{city}, {STATE_ABBR[region]}"), (lat, lon))

    def lookup(self, place: str, allow_network: bool = True) -> Optional[Tuple[float, float]]:
        place = str(place or "").strip()
        if not place or place.upper() in ("N/A", "NONE"):
            return None
        k = location_key(place)
        if not k:
            return None
        if k in self.local:
            return self.local[k]
        # expand "City, ST" to "City, State"
        city, region = split_place(place)
        if city and region:
            k2 = location_key(f"{city}, {region}")
            if k2 in self.local:
                return self.local[k2]
        cached = self.cache.get(k)
        if cached is not None:
            if cached.get("lat") is None:
                # retry misses after 60 days
                try:
                    checked = date.fromisoformat(cached.get("checked", "1970-01-01"))
                except ValueError:
                    checked = date(1970, 1, 1)
                if (date.today() - checked).days < 60 or not allow_network:
                    return None
            else:
                return float(cached["lat"]), float(cached["lon"])
        if not allow_network or self.http.offline:
            return None
        query = place
        if city and region:
            query = f"{city}, {region}"
        url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode({
            "q": query, "format": "json", "limit": "1", "addressdetails": "0",
        })
        self.nominatim_calls += 1
        data = self.http.get_json(url)
        today = date.today().isoformat()
        if isinstance(data, list) and data:
            try:
                lat, lon = float(data[0]["lat"]), float(data[0]["lon"])
                self.cache[k] = {"lat": lat, "lon": lon, "source": "nominatim", "checked": today,
                                 "display": data[0].get("display_name", "")}
                self.dirty = True
                return lat, lon
            except Exception:
                pass
        if data is None:
            # network failure: don't record a miss
            return None
        self.cache[k] = {"lat": None, "lon": None, "source": "nominatim", "checked": today}
        self.dirty = True
        return None

    def save(self) -> None:
        if self.dirty:
            self.cache_path.write_text(json.dumps(self.cache, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
            self.dirty = False


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------

def read_dicts(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        return []
    text = path.read_bytes().decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(text, newline="")))


def latest_pga_logs(data_dir: Path) -> Optional[Path]:
    best = None
    for p in data_dir.glob("pga_tour_player_logs_*_PGA.csv"):
        m = re.search(r"_(\d{4})_PGA\.csv$", p.name)
        if m and (best is None or int(m.group(1)) > best[0]):
            best = (int(m.group(1)), p)
    return best[1] if best else None


def collect_candidates(data_dir: Path) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    """Return {name_key: candidate} and list of sources used."""
    sources: List[Tuple[str, Path]] = []
    fu = data_dir / "dg_field_updates.csv"
    sources.append(("dg_field_updates", fu if fu.exists() else data_dir / "dg_field.csv"))
    sources.append(("upcoming_field", data_dir / "upcoming_field.csv"))
    sources.append(("dg_skill_ratings", data_dir / "dg_skill_ratings.csv"))
    logs = latest_pga_logs(data_dir)
    if logs:
        sources.append(("season_logs", logs))
    out: Dict[str, Dict[str, Any]] = {}
    used = []
    for label, path in sources:
        if not path.exists():
            continue
        used.append(f"{label}:{path.name}")
        rows = read_dicts(path)
        if label == "season_logs":
            # unique players only
            seen = set()
            uniq = []
            for r in rows:
                n = r.get("player_name", "")
                if n and n not in seen:
                    seen.add(n)
                    uniq.append(r)
            rows = uniq
        for r in rows:
            raw = (r.get("player_name") or r.get("PLAYER") or r.get("name") or "").strip()
            if not raw:
                continue
            k = name_key(raw)
            if not k:
                continue
            c = out.setdefault(k, {"raw_name": raw, "display": display_name_from_dg(raw), "sources": set(),
                                   "dg_id": "", "country": "", "am": "", "player_num": ""})
            c["sources"].add(label)
            for fld in ("dg_id", "country", "am", "player_num"):
                if not c[fld] and (r.get(fld) or "").strip():
                    c[fld] = r[fld].strip()
    return out, used


class NameIndex:
    def __init__(self, names: Iterable[str]):
        self.names = [n for n in names if n and n.strip()]
        self.keys = {name_key(n) for n in self.names}
        self.by_last: Dict[str, List[str]] = {}
        self.by_first: Dict[str, List[str]] = {}
        for n in self.names:
            t = name_tokens(n)
            if not t:
                continue
            self.by_last.setdefault(t[-1], []).append(n)
            self.by_first.setdefault(t[0], []).append(n)
            for tok in t[1:]:
                self.by_last.setdefault(tok, []).append(n)

    def find(self, name: str) -> Optional[str]:
        k = name_key(name)
        if k in self.keys:
            return name
        t = name_tokens(name)
        if not t:
            return None
        pool = set(self.by_last.get(t[-1], [])) | set(self.by_first.get(t[0], []))
        for tok in t[1:]:
            pool |= set(self.by_last.get(tok, []))
        for cand in pool:
            if names_equivalent(name, cand):
                return cand
        # initials only count when exactly one existing player fits
        t_all = name_tokens(name)
        if t_all and _initials_of(name):
            hits = {cand for cand in self.by_last.get(t_all[-1], []) if initial_match(name, cand)}
            if len(hits) == 1:
                return hits.pop()
        return None


# ---------------------------------------------------------------------------
# Venue
# ---------------------------------------------------------------------------

def _parse_iso(d: str) -> Optional[date]:
    try:
        return date.fromisoformat(str(d)[:10])
    except Exception:
        return None


def resolve_venue(data_dir: Path, geocoder: Geocoder, today: Optional[date] = None,
                  override: str = "") -> Optional[Dict[str, Any]]:
    today = today or datetime.now(timezone.utc).date()
    schedule = read_dicts(data_dir / "dg_schedule.csv")
    previews = []
    pv = data_dir / "upcoming_event_previews.json"
    if pv.exists():
        try:
            previews = json.loads(pv.read_text(encoding="utf-8")).get("events", [])
        except Exception:
            previews = []
    course_meta = read_dicts(data_dir / "course_metadata.csv")

    def coords_for(event_name: str, course: str, location: str) -> Optional[Tuple[float, float, str]]:
        en = (event_name or "").lower().strip()
        for r in schedule:
            if r.get("tour") == "pga" and (r.get("event_name") or "").lower().strip() == en and r.get("latitude"):
                try:
                    return float(r["latitude"]), float(r["longitude"]), r.get("location") or location
                except ValueError:
                    pass
        # course metadata by event name
        best = None
        for r in course_meta:
            if not (r.get("Latitude Tournament") or "").strip():
                continue
            ev = (r.get("event_name") or "").lower()
            if ev and (ev == en or (len(en) > 6 and (en in ev or ev in en))):
                lat, lon = parse_latlon(r["Latitude Tournament"]), parse_latlon(r["Longitude Tournament"])
                if lat is not None and lon is not None:
                    # prefer matching course
                    score = 1 if course and (r.get("course_name") or "").lower()[:8] in course.lower() else 0
                    if best is None or score > best[0]:
                        best = (score, lat, lon)
        if best:
            return best[1], best[2], location
        for q in [course.split(";")[0] if course else "", location]:
            if q:
                hit = geocoder.lookup(q)
                if hit:
                    return hit[0], hit[1], location or q
        return None

    if override:
        hit = geocoder.lookup(override)
        if hit:
            return {"event": override, "label": override, "lat": hit[0], "lon": hit[1], "start": ""}
        return None

    events: List[Dict[str, Any]] = []
    # current / upcoming field events that have not finished (end ~= start + 4 days)
    for fname in ("dg_field_updates.csv", "dg_field.csv", "upcoming_field.csv"):
        rows = read_dicts(data_dir / fname)
        if rows:
            r = rows[0]
            ds = _parse_iso(r.get("date_start", ""))
            if ds and ds + timedelta(days=4) >= today and (r.get("tour") or "pga") == "pga":
                events.append({"event": r.get("event_name", ""), "course": r.get("course_name", ""),
                               "location": "", "start": ds})
            break
    for r in schedule:
        ds = _parse_iso(r.get("start_date", ""))
        if ds and r.get("tour") == "pga" and ds + timedelta(days=4) >= today:
            events.append({"event": r.get("event_name", ""), "course": r.get("course", ""),
                           "location": r.get("location", ""), "start": ds})
    for e in previews:
        ds = _parse_iso(e.get("start_date", ""))
        if ds and ds + timedelta(days=4) >= today:
            events.append({"event": e.get("event_name", ""), "course": e.get("course", ""),
                           "location": e.get("location", ""), "start": ds})
    if not events:
        return None
    events.sort(key=lambda e: e["start"])
    for e in events:
        c = coords_for(e["event"], e["course"], e["location"])
        if c:
            return {"event": e["event"], "label": c[2] or e["location"] or e["event"],
                    "lat": c[0], "lon": c[1], "start": e["start"].isoformat()}
    return None


# ---------------------------------------------------------------------------
# Row builders
# ---------------------------------------------------------------------------

def _clean(v: Any) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()


def build_info_row(header: List[str], name: str, bio: Dict[str, Any], cand: Dict[str, Any]) -> List[str]:
    b_city, b_state = split_place(bio.get("birth_place", ""))
    country = country_from_code(cand.get("country", ""))
    if b_city and not b_state and country and country != "United States":
        b_state = country
    college = _clean(bio.get("college", ""))
    c_city = _clean(bio.get("college_city", ""))
    c_state = normalize_region(bio.get("college_state", ""))
    res = _clean(bio.get("residence", ""))
    if res:
        p_city, p_state = split_place(res)
    else:
        p_city, p_state = b_city, b_state
    if p_city and not p_state and country and country != "United States":
        p_state = country

    def cs(city: str, state: str) -> str:
        city = "" if city.upper() == "N/A" else city
        state = "" if state.upper() == "N/A" else state
        if city and state:
            return f"{city}, {state}"
        return city or state or ""

    if p_city and p_state:
        if p_state in STATE_ABBR:
            plays_from = f"{p_city}, {STATE_ABBR[p_state]}"
        elif p_state in CA_PROVINCES.values():
            plays_from = f"{p_city}, Canada"
        else:
            plays_from = f"{p_city}, {p_state}"
    else:
        plays_from = p_city or p_state or "N/A"

    headshot = ""
    pn = str(cand.get("player_num") or "").strip()
    if pn.isdigit():
        headshot = ("https://pga-tour-res.cloudinary.com/image/upload/c_fill,d_headshots_default.png,"
                    f"dpr_2.0,f_auto,g_face:center,h_350,q_auto,w_280/headshots_{pn}.png")

    birth_state = b_state or "N/A"
    college_state = c_state if college else "None"
    plays_state = p_state or "N/A"
    values = {
        "Player's Name": name,
        "Height": bio.get("height") or "N/A",
        "Weight": bio.get("weight") or "N/A",
        "Birthplace City": b_city or "N/A",
        "Birthplace State": birth_state,
        "College": college or "None",
        "College City": (c_city or "None") if college else "None",
        "College State": college_state or ("None" if not college else "N/A"),
        "Plays From": plays_from,
        "Plays From State": plays_state,
        "Birth Date": bio.get("birth_date") or "N/A",
        "Exempt Status": "N/A",
        "Combined States": "-".join([birth_state, college_state or "None", plays_state]),
        "Birthplace City and State": cs(b_city, b_state) or "N/A",
        "College City and State": (cs(c_city, c_state) or "N/A") if college else "N/A",
        "Plays From City and State": cs(p_city, p_state) or "N/A",
        "Headshot Link": headshot,
    }
    return [values.get(h, "") for h in header]


def player_locations_from_info(row: Dict[str, str]) -> Dict[str, str]:
    def ok(v: str) -> str:
        v = (v or "").strip()
        return "" if v.upper() in ("", "N/A", "NONE") else v

    birth = ok(row.get("Birthplace City and State", "")) or ", ".join(
        x for x in [ok(row.get("Birthplace City", "")), ok(row.get("Birthplace State", ""))] if x)
    college = ok(row.get("College City and State", "")) or ", ".join(
        x for x in [ok(row.get("College City", "")), ok(row.get("College State", ""))] if x)
    plays = ok(row.get("Plays From City and State", ""))
    if not plays:
        pf = ok(row.get("Plays From", ""))
        city, region = split_place(pf)
        plays = ", ".join(x for x in [city, region] if x)
    return {
        "BIRTH LOCATION": birth,
        "COLLEGE": college,
        "PLAYS FROM": plays,
        "RECIDENCE": plays,
    }


def build_ties_rows(player: str, locations: Dict[str, str], geocoder: Geocoder,
                    venue: Optional[Dict[str, Any]], allow_network: bool = True) -> List[List[str]]:
    rows = []
    for t in TIE_TYPES:
        loc = (locations.get(t) or "").strip()
        if not loc:
            continue
        coords = geocoder.lookup(loc, allow_network=allow_network)
        lat_s = fmt_player_lat(coords[0]) if coords else ""
        lon_s = fmt_player_lon(coords[1]) if coords else ""
        miles: Optional[float] = None
        if coords and venue:
            miles = haversine_miles(coords[0], coords[1], venue["lat"], venue["lon"])
        label = local_ties_label(miles)
        rows.append([
            player,
            loc,
            lat_s,
            lon_s,
            fmt_miles(miles) if miles is not None else "",
            player + label,
            label,
            venue["label"] if venue else "",
            fmt_tourn_lat(venue["lat"]) if venue else "",
            fmt_tourn_lon(venue["lon"]) if venue else "",
            t,
        ])
    return rows


# ---------------------------------------------------------------------------
# Backfill (optional): fill blank cells only
# ---------------------------------------------------------------------------

BLANKISH = {"", "n/a", "none"}


def backfill_info(path: Path, bios_by_name: Dict[str, Dict[str, Any]]) -> int:
    """Fill blank/"N/A"/"None" cells of existing rows. Non-blank cells are untouched.
    Only rows that change are re-serialized; all other lines keep their exact bytes."""
    raw = path.read_bytes()
    text = raw.decode("utf-8")
    lines = text.split("\r\n")
    header = next(csv.reader([lines[0]]))
    idx = {h: i for i, h in enumerate(header)}
    changed = 0
    for li in range(1, len(lines)):
        line = lines[li]
        if not line.strip():
            continue
        cells = next(csv.reader([line]))
        name = cells[0].strip() if cells else ""
        bio = bios_by_name.get(name)
        if not bio:
            continue
        new_row = build_info_row(header, name, bio, {})
        row_changed = False
        for h, i in idx.items():
            if h in ("Player's Name", "Headshot Link", "Exempt Status") or not h:
                continue
            if i < len(cells) and cells[i].strip().lower() in BLANKISH and new_row[i].strip().lower() not in BLANKISH:
                cells[i] = new_row[i]
                row_changed = True
        if row_changed:
            buf = io.StringIO()
            csv.writer(buf, lineterminator="").writerow(cells)
            lines[li] = buf.getvalue()
            changed += 1
    if changed:
        path.write_bytes("\r\n".join(lines).encode("utf-8"))
    return changed


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def load_json(path: Path) -> Dict[str, Any]:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def fetch_dg_player_list(http: HttpClient) -> Dict[str, Dict[str, Any]]:
    key = os.environ.get("DATAGOLF_API_KEY", "").strip()
    if not key or http.offline:
        return {}
    url = "https://feeds.datagolf.com/get-player-list?" + urllib.parse.urlencode({"file_format": "json", "key": key})
    data = http.get_json(url)
    out: Dict[str, Dict[str, Any]] = {}
    if isinstance(data, list):
        for r in data:
            n = str(r.get("player_name") or "")
            if n:
                out[name_key(n)] = r
    return out


def run(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir) if args.data_dir else DATA
    info_path = data_dir / INFO_FILE
    ties_path = data_dir / TIES_FILE
    http = HttpClient(offline=args.offline)
    wiki = Wikipedia(http)
    geocoder = Geocoder(data_dir / GEOCODE_CACHE, http)
    bio_cache_path = data_dir / BIO_CACHE
    bio_cache: Dict[str, Any] = load_json(bio_cache_path)
    bio_cache_dirty = False

    info_header, info_rows = read_csv_rows(info_path)
    ties_header, ties_rows_l = read_csv_rows(ties_path)
    ties_rows = [dict(zip(ties_header, r)) for r in ties_rows_l]
    geocoder.seed_from_ties(ties_rows)

    info_names = [r[0] for r in info_rows if r and r[0].strip()]
    ties_names = [r.get("PLAYER", "") for r in ties_rows if (r.get("PLAYER") or "").strip()]
    info_index = NameIndex(info_names)
    ties_index = NameIndex(ties_names)

    candidates, used = collect_candidates(data_dir)
    print(f"Sources scanned: {', '.join(used)}")
    print(f"Distinct golfers in sources: {len(candidates)}")

    # Data Golf uses several spellings for the same golfer ("Hidalgo, Angel" /
    # "Hidalgo Portillo, Angel"); group variants by dg_id so each golfer is judged once.
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for k, c in candidates.items():
        gk = f"dg:{c['dg_id']}" if c.get("dg_id") else f"nk:{k}"
        groups.setdefault(gk, []).append(c)
    merged: List[Dict[str, Any]] = []
    for gk, members in groups.items():
        members.sort(key=lambda m: (len(name_tokens(m["display"])), len(m["display"]), m["display"]))
        base = dict(members[0])
        base["variants"] = [m["raw_name"] for m in members] + [m["display"] for m in members]
        base["sources"] = set().union(*[m["sources"] for m in members])
        for fld in ("country", "am", "player_num", "dg_id"):
            if not base.get(fld):
                for m in members:
                    if m.get(fld):
                        base[fld] = m[fld]
                        break
        merged.append(base)
    # fold groups without dg_id into others when names are equivalent
    merged.sort(key=lambda m: (len(name_tokens(m["display"])), m["display"]))
    golfers: List[Dict[str, Any]] = []
    for m in merged:
        target = None
        for g in golfers:
            if any(names_equivalent(v, w) for v in m["variants"] for w in g["variants"]):
                target = g
                break
        if target is None:
            golfers.append(m)
        else:
            target["variants"].extend(m["variants"])
            target["sources"] |= m["sources"]
            for fld in ("country", "am", "player_num", "dg_id"):
                if not target.get(fld) and m.get(fld):
                    target[fld] = m[fld]
    print(f"Distinct golfers after merging name variants: {len(golfers)}")

    def find_existing(index: "NameIndex", g: Dict[str, Any]) -> Optional[str]:
        for v in [g["raw_name"], g["display"]] + list(g.get("variants", [])):
            hit = index.find(v)
            if hit:
                return hit
        return None

    missing_info = [g for g in sorted(golfers, key=lambda g: g["display"]) if find_existing(info_index, g) is None]
    print(f"Missing from {INFO_FILE}: {len(missing_info)}")

    # venue for ties
    today = _parse_iso(args.today) if args.today else None
    venue = resolve_venue(data_dir, geocoder, today=today, override=args.venue)
    if venue:
        print(f"Upcoming venue: {venue['event']} ({venue['label']}) @ {venue['lat']:.4f}, {venue['lon']:.4f} start {venue['start']}")
    else:
        print("Upcoming venue: not resolved; ties distances left blank (label Not Listed)")

    dg_players = fetch_dg_player_list(http) if missing_info else {}

    # ties-only players: reuse their curated tie locations for info rows
    ties_by_name: Dict[str, List[Dict[str, str]]] = {}
    for r in ties_rows:
        p = (r.get("PLAYER") or "").strip()
        if p:
            ties_by_name.setdefault(p, []).append(r)

    limit = args.max_players if args.max_players and args.max_players > 0 else None
    todo = missing_info[:limit] if limit else missing_info
    new_info_rows: List[List[str]] = []
    enriched = 0
    from_ties = 0
    not_found: List[str] = []
    new_players_locations: Dict[str, Dict[str, str]] = {}
    report_rows = []

    for c in todo:
        name = c["display"]
        dg = dg_players.get(name_key(c["raw_name"]))
        if dg:
            if dg.get("country") and not c["country"]:
                c["country"] = str(dg.get("country"))
            if dg.get("amateur") is not None and not c["am"]:
                c["am"] = str(int(bool(dg.get("amateur"))))
        bio: Dict[str, Any] = {}
        source = ""
        ties_hit = ties_index.find(name)
        if ties_hit and ties_hit in ties_by_name:
            locs = {}
            for r in ties_by_name[ties_hit]:
                t = (r.get("TYPE") or "").strip().upper()
                loc = (r.get("LOCATION") or "").strip()
                if loc and loc.upper() != "N/A" and t in TIE_TYPES and t not in locs:
                    locs[t] = loc
            if locs:
                bcity, bstate = split_place(locs.get("BIRTH LOCATION", ""))
                ccity, cstate = split_place(locs.get("COLLEGE", ""))
                res = locs.get("RECIDENCE") or locs.get("PLAYS FROM") or ""
                bio = {
                    "birth_place": locs.get("BIRTH LOCATION", ""),
                    "residence": res,
                    "college": "College" if locs.get("COLLEGE") else "",
                    "college_city": ccity, "college_state": cstate,
                }
                # college name unknown from ties; keep None rather than inventing
                bio["college"] = ""
                source = "player_ties"
                from_ties += 1
        if not bio or not bio.get("birth_place"):
            ck = name_key(name)
            cached = bio_cache.get(ck)
            fetched = None
            if cached is not None and (cached.get("found") or _cache_fresh(cached)):
                fetched = cached.get("bio") if cached.get("found") else None
            elif not args.offline:
                try:
                    fetched = wiki.golfer_bio(name)
                except Exception as exc:  # never fail the run for one player
                    print(f"  ! wikipedia lookup failed for {name}: {exc}")
                    fetched = None
                if not http.offline:
                    bio_cache[ck] = {"found": bool(fetched), "bio": fetched, "checked": date.today().isoformat(), "name": name}
                    bio_cache_dirty = True
            if fetched:
                merged = dict(fetched)
                for k2, v2 in bio.items():
                    if v2 and not merged.get(k2):
                        merged[k2] = v2
                bio = merged
                source = (source + "+wikipedia") if source else "wikipedia"
                enriched += 1
        if not bio:
            not_found.append(name)
            source = source or "none"
        row = build_info_row(info_header, name, bio, c)
        new_info_rows.append(row)
        new_players_locations[name] = player_locations_from_info(dict(zip(info_header, row)))
        report_rows.append((name, source, bio.get("birth_place", ""), bio.get("college", ""), bio.get("residence", "")))

    print(f"Enrichment: wikipedia={enriched}, from existing ties={from_ties}, no bio found={len(not_found)}")
    for name, source, bp, col, res in report_rows[: args.report_limit]:
        print(f"  + {name} [{source}] birth={bp or '-'} college={col or '-'} residence={res or '-'}")
    if len(report_rows) > args.report_limit:
        print(f"  ... {len(report_rows) - args.report_limit} more")

    # ---- ties: scanned golfers with no ties rows ----
    info_by_name: Dict[str, Dict[str, str]] = {}
    for r in info_rows:
        if r and r[0].strip() and r[0] not in info_by_name:
            info_by_name[r[0]] = dict(zip(info_header, r))
    for row in new_info_rows:
        info_by_name.setdefault(row[0], dict(zip(info_header, row)))
    info_name_index = NameIndex(info_by_name.keys())

    missing_ties: List[Tuple[str, Dict[str, str]]] = []
    seen_players = set()
    for c in sorted(golfers, key=lambda g: g["display"]):
        if find_existing(ties_index, c):
            continue
        info_hit = find_existing(info_index, c)
        if info_hit is None:
            # newly added player (maybe under display name)
            info_hit = c["display"] if c["display"] in new_players_locations else None
        if info_hit is None or info_hit not in info_by_name:
            continue
        if info_hit in seen_players:
            continue
        seen_players.add(info_hit)
        missing_ties.append((info_hit, player_locations_from_info(info_by_name[info_hit])))
    print(f"Scanned golfers missing from {TIES_FILE}: {len(missing_ties)}")

    new_ties_rows: List[List[str]] = []
    no_location = []
    for player, locs in missing_ties:
        rows = build_ties_rows(player, locs, geocoder, venue, allow_network=not args.offline)
        if not rows:
            no_location.append(player)
        new_ties_rows.extend(rows)
    geocoded = sum(1 for r in new_ties_rows if r[2])
    print(f"New ties rows: {len(new_ties_rows)} ({geocoded} geocoded, {len(new_ties_rows) - geocoded} without coordinates); "
          f"players with no known location: {len(no_location)}")
    for r in new_ties_rows[: args.report_limit]:
        print(f"  + {r[0]} | {r[10]} | {r[1]} | {r[4] or '-'} mi | {r[6]}")

    if args.dry_run:
        print("Dry run: no files written.")
        return 0

    before_info = info_path.read_bytes()
    before_ties = ties_path.read_bytes()
    append_rows_preserving_bytes(info_path, new_info_rows)
    append_rows_preserving_bytes(ties_path, new_ties_rows)
    assert info_path.read_bytes().startswith(before_info), "player_info.csv existing bytes changed!"
    assert ties_path.read_bytes().startswith(before_ties), "player_ties.csv existing bytes changed!"

    if args.backfill:
        # Only fills blank cells; requires network/cached bios.
        bios = {}
        for n in info_names:
            cached = bio_cache.get(name_key(n))
            if cached and cached.get("found"):
                bios[n] = cached["bio"]
        n_changed = backfill_info(info_path, bios)
        print(f"Backfill: updated {n_changed} existing rows (blank cells only)")

    if not args.offline:
        geocoder.save()
        if bio_cache_dirty:
            bio_cache_path.write_text(json.dumps(bio_cache, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    elif geocoder.dirty:
        geocoder.save()
    print(f"Appended {len(new_info_rows)} rows to {INFO_FILE} and {len(new_ties_rows)} rows to {TIES_FILE}.")
    print(f"HTTP calls: {http.calls} (failures {http.failures}), nominatim lookups: {geocoder.nominatim_calls}")
    return 0


def _cache_fresh(entry: Dict[str, Any], days: int = 30) -> bool:
    try:
        checked = date.fromisoformat(entry.get("checked", "1970-01-01"))
    except ValueError:
        return False
    return (date.today() - checked).days < days


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-dir", default="", help="data directory (default: repo data/)")
    ap.add_argument("--dry-run", action="store_true", help="report what would change without writing")
    ap.add_argument("--offline", action="store_true", help="do not use the network")
    ap.add_argument("--backfill", action="store_true", help="also fill blank cells on existing player_info rows")
    ap.add_argument("--max-players", type=int, default=0, help="limit number of missing players processed")
    ap.add_argument("--venue", default="", help="override upcoming venue (place name to geocode)")
    ap.add_argument("--today", default="", help="override today's date (YYYY-MM-DD)")
    ap.add_argument("--report-limit", type=int, default=40)
    args = ap.parse_args(argv)
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
