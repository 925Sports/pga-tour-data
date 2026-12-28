#!/usr/bin/env python3
"""Build data/player_news.json: per-golfer News & Injury Report.

Pulls public golf news feeds (no API keys), matches each story to known
golfers, strips outlet / wire names so every note is presented as a clean
925 note, classifies each item (wd / injury / equipment / news) with
deterministic keyword rules, and folds in withdrawal (WD) flags from the
synced live leaderboard file (data/dg_in_play.csv).

If every remote feed fails, the existing data/player_news.json is kept.

Standard library only.  Usage: python scripts/fetch_player_news.py [--offline]
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import os
import re
import sys
import unicodedata
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = DATA / "player_news.json"

# Internal feed list (never surfaced in the UI or in the output JSON).
FEEDS: List[Tuple[str, str, str]] = [
    ("espn_pga", "json", "https://site.api.espn.com/apis/site/v2/sports/golf/pga/news?limit=100"),
    ("espn_eur", "json", "https://site.api.espn.com/apis/site/v2/sports/golf/eur/news?limit=100"),
    ("cbs_golf", "rss", "https://www.cbssports.com/rss/headlines/golf/"),
    ("yahoo_golf", "rss", "https://sports.yahoo.com/golf/rss/"),
    ("bbc_golf", "rss", "https://feeds.bbci.co.uk/sport/golf/rss.xml"),
    ("sky_golf", "rss", "https://www.skysports.com/rss/12176"),
    ("golfcom", "rss", "https://www.golf.com/feed/"),
]

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
RECENT_DAYS = 30          # window for injury_status
KEEP_DAYS = 120           # items older than this are dropped from history
MAX_ITEMS_PER_PLAYER = 15
MAX_ALERTS = 25

# ---------------------------------------------------------------------------
# Name normalisation (mirrors the Hub's nameKey so keys line up in the UI)
# ---------------------------------------------------------------------------

_SPECIAL_FOLD = str.maketrans({
    "ø": "o", "Ø": "O", "æ": "ae", "Æ": "Ae", "ß": "ss", "ł": "l", "Ł": "L",
    "đ": "d", "Đ": "D", "ð": "d", "þ": "th", "œ": "oe",
})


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
    if len(parts) >= 3 and all(len(p) == 1 for p in parts[:-1]):
        parts = ["".join(parts[:-1]), parts[-1]]
    elif len(parts) >= 4 and all(len(p) == 1 for p in parts[:-2]):
        parts = ["".join(parts[:-2])] + parts[-2:]
    if len(parts) >= 3:
        first, last = parts[0], parts[-1]
        mid = [p for p in parts[1:-1] if len(p) > 1]
        parts = [first] + mid + [last]
    return parts


def name_key(n: str) -> str:
    return "".join(name_tokens(n))


def display_name_from_dg(raw: str) -> str:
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
        out += f" {suffixes[0]}"
    return out


def _norm_text(s: str) -> str:
    """Lowercase, accent-free text with punctuation collapsed to spaces."""
    s = strip_diacritics(html.unescape(str(s or ""))).lower()
    s = s.replace("\u2019", "'").replace("'", "")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " " + re.sub(r"\s+", " ", s).strip() + " "


# ---------------------------------------------------------------------------
# Roster
# ---------------------------------------------------------------------------

def _read_csv(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        return []
    try:
        with path.open(newline="", encoding="utf-8-sig") as fh:
            return list(csv.DictReader(fh))
    except Exception:
        return []


def load_roster(data_dir: Path = DATA) -> Dict[str, str]:
    """key -> display name ('First Last')."""
    roster: Dict[str, str] = {}

    def add(raw: str, dg_style: bool) -> None:
        raw = (raw or "").strip()
        if not raw:
            return
        disp = display_name_from_dg(raw) if dg_style else raw
        k = name_key(disp)
        if len(k) < 4:
            return
        if k not in roster or (dg_style is False):
            roster[k] = disp

    for r in _read_csv(data_dir / "player_info.csv"):
        add(r.get("Player's Name") or r.get("Player") or "", False)
    for fname in ("dg_field.csv", "upcoming_field.csv", "dg_skill_ratings.csv"):
        for r in _read_csv(data_dir / fname):
            add(r.get("player_name") or "", True)
    return roster


def _named_in(k: str, tagged_name: str, norm_all: str, roster: Dict[str, str]) -> bool:
    toks = name_tokens(roster.get(k) or tagged_name)
    if not toks:
        return False
    if (" " + " ".join(toks) + " ") in norm_all:
        return True
    if len(toks) >= 2 and (" " + toks[0] + " " + toks[-1] + " ") in norm_all:
        return True
    return len(toks) >= 2 and re.search(r"\b" + re.escape(toks[-1]) + r"\b", norm_all) is not None


class Matcher:
    def __init__(self, roster: Dict[str, str]):
        self.roster = roster
        self.full: List[Tuple[str, str]] = []   # (normalised "first last", key)
        surnames: Dict[str, List[str]] = {}
        for k, disp in roster.items():
            toks = name_tokens(disp)
            if len(toks) < 2:
                continue
            phrase = " ".join(toks)
            self.full.append((phrase, k))
            # also allow the raw "first ... last" with middle names dropped
            short = f"{toks[0]} {toks[-1]}"
            if short != phrase:
                self.full.append((short, k))
            surnames.setdefault(toks[-1], []).append(k)
        self.full.sort(key=lambda x: -len(x[0]))
        # Surname-only mentions are only trusted for well-known, unique surnames.
        self.unique_surname = {
            s: ks[0] for s, ks in surnames.items()
            if len(set(ks)) == 1 and len(s) >= 5 and (s not in SURNAME_STOP or s in HEADLINE_START_OK)
        }

    def match(self, text: str, tagged: Iterable[str] = ()) -> List[str]:
        found: List[str] = []
        norm_all = _norm_text(text)
        for t in tagged:
            # Feed tags can include golfers only loosely related to a story;
            # trust a tag only when the golfer is actually named in the text.
            k = name_key(t)
            if k in self.roster and k not in found and _named_in(k, t, norm_all, self.roster):
                found.append(k)
        norm = _norm_text(text)
        spans: List[Tuple[int, int]] = []
        for phrase, k in self.full:
            needle = " " + phrase + " "
            start = 0
            while True:
                i = norm.find(needle, start)
                if i < 0:
                    break
                spans.append((i, i + len(needle)))
                if k not in found:
                    found.append(k)
                start = i + 1
        # Unique surname at the very start of a headline ("Woods wants to play...")
        head = _norm_text(text.split("\n")[0]).strip()
        m = re.match(r"([a-z]+)\b", head)
        if m:
            s = m.group(1)
            k = self.unique_surname.get(s)
            if k and k not in found:
                # skip if that word is part of a full-name hit for someone else
                found.append(k)
        return found


# Surnames that are also common English words / places and unsafe on their own.
HEADLINE_START_OK = {"woods"}  # "Woods wants to play majors..." is unambiguous in golf headlines

SURNAME_STOP = {
    "young", "brown", "white", "black", "green", "king", "scott", "field", "woods",
    "power", "price", "stone", "rivers", "banks", "long", "short", "moore", "clark",
    "baker", "walker", "hill", "hall", "adams", "james", "major", "bird", "eagle",
    "palmer", "player", "rose", "love", "sharp", "wise", "best", "small", "little",
    "reed", "day", "weeks", "may", "march", "winter", "summer", "chase", "case",
    "grant", "lane", "ford", "cross", "english", "french", "german", "irish",
    "burns", "knight", "bishop", "pope", "marshall", "mason", "cooper", "carter",
    "fisher", "fowler", "hunter", "potter", "taylor", "turner", "wright", "smith",
    "jones", "davis", "wilson", "thomas", "lewis", "allen", "kelly", "henry",
    "cole", "cook", "bell", "ward", "gray", "grey", "fox", "wolf", "bear",
    "steel", "steele", "frost", "snow", "rain", "storm", "north", "south",
}
# "woods" is stopped above because "the woods" is common; Tiger is matched by full name.


# ---------------------------------------------------------------------------
# White-label cleaning
# ---------------------------------------------------------------------------

OUTLET_NAMES = [
    r"ESPN(?:\.com)?", r"RotoWire(?:\.com)?", r"CBS Sports(?:\.com)?", r"CBS", r"NBC Sports(?: Edge)?",
    r"NBC", r"Golf Channel", r"GolfChannel\.com", r"Data ?Golf", r"Yahoo Sports", r"Yahoo!?",
    r"BBC Sport", r"BBC", r"Sky Sports", r"Golf\.com", r"Golf Digest", r"Golfweek", r"Golf Monthly",
    r"Associated Press", r"AP", r"Reuters", r"AFP", r"Getty Images", r"USA Today", r"The Guardian",
    r"Sports Illustrated", r"Bleacher Report", r"PGATour\.com", r"LPGA\.com", r"Fox Sports",
    r"The Athletic", r"New York Times", r"Washington Post", r"Heavy on Golf", r"EssentiallySports",
    r"Last Word on Sports", r"Live Forever Golf", r"Athlon Sports", r"The Big Lead", r"HITC",
    r"Off Day Chatter", r"Palm Beach Post", r"Morning Read", r"Fried Egg", r"No Laying Up",
]
_OUTLET_ALT = "|".join(OUTLET_NAMES)
_OUTLET_PAREN = re.compile(r"\s*[\(\[]\s*(?:" + _OUTLET_ALT + r")\s*[\)\]]", re.I)
_OUTLET_TAIL = re.compile(r"\s*(?:\||-|–|—|:|via|from|courtesy of)\s*(?:" + _OUTLET_ALT + r")\s*$", re.I)
_OUTLET_LEAD = re.compile(r"^\s*(?:" + _OUTLET_ALT + r")\s*(?:\||-|–|—|:)\s*", re.I)
_OUTLET_WORD = re.compile(r"(?<![\w.])(?:" + _OUTLET_ALT + r")(?:'s|’s)?(?![\w])")
_WIRE_PAREN = re.compile(r"\s*[\(\[]\s*(?:AP|AFP|Reuters|PA|UPI)\s*[\)\]]")
_URL = re.compile(r"https?://\S+|www\.\S+", re.I)


def clean_text(s: str) -> str:
    s = html.unescape(str(s or ""))
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = _URL.sub("", s)
    s = re.sub(r"\s*The post\b.{0,300}?\bappeared first on\b.*$", "", s, flags=re.I | re.S)
    s = re.sub(r"\s*\bappeared first on\b.*$", "", s, flags=re.I | re.S)
    s = re.sub(r"\s*Continue reading\b.*$", "", s, flags=re.I)
    s = _WIRE_PAREN.sub("", s)
    s = _OUTLET_PAREN.sub("", s)
    prev = None
    while prev != s:
        prev = s
        s = _OUTLET_TAIL.sub("", s)
        s = _OUTLET_LEAD.sub("", s)
    # Remaining inline outlet mentions: drop them, plus a leading "via/per/according to".
    s = re.sub(r"\b(?:via|per|according to|reported by|reports? from|courtesy of)\s+(?:" + _OUTLET_ALT + r")\b", "", s, flags=re.I)
    s = _OUTLET_WORD.sub("", s)
    s = s.replace("\u00a0", " ")
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\s+([,.;:!?])", r"\1", s)
    s = re.sub(r"\(\s*\)", "", s)
    s = re.sub(r"\s{2,}", " ", s).strip(" -|–—:")
    return s


def provider_leak(s: str) -> bool:
    return bool(_OUTLET_WORD.search(s or "") or _URL.search(s or ""))


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

WD_RE = re.compile(
    r"\bwithdraw(?:s|n|al|als|ing)?\b|\bw/?d(?:'s|s)?\b|\bpull(?:s|ed)? out\b|\bpulling out\b|"
    r"\b(?:will|to|won't|will not) not play\b|\brules? (?:himself )?out\b|\bsits? out\b|\bout of the (?:event|tournament|field)\b",
    re.I,
)
INJURY_RE = re.compile(
    r"\binjur(?:y|ies)\b|\binjured\b(?!\s+\d)|\bsurger(?:y|ies)\b|\bback (?:injury|pain|surgery|spasms?|issues?|problems?)\b|"
    r"(?<![\d-])\b(?:wrist|knee|hip|neck|shoulder|elbow|ankle|foot|hand|thumb|ribs)\b(?!\s+(?:putt|birdie|eagle|away))|\billness\b|\bill\b|\bflu\b|"
    r"\brehab(?:ilitation)?\b|\brecovering\b|\bmedical\b|\bin pain\b|\bstrain(?:ed)?\b|\bsprain(?:ed)?\b|"
    r"\bhealth (?:update|issue|issues|concern|concerns|scare|setback)\b|\babout (?:(?:his|her) )?health\b|"
    r"\bsidelined\b|\bconcussion\b|\b(?:out|sidelined) for (?:the )?(?:season|year)\b",
    re.I,
)
# Equipment notes: require a change/switch/deal context so ordinary shot descriptions
# ("nearly holed it with a putter") or job titles ("delivery driver") stay general news.
EQUIP_RE = re.compile(
    r"\b(?:new|switches?|switched|switching|changes?|changed|changing|swaps?|swapped|adds?|added|drops?|dropped|"
    r"puts?|back in the bag|into the bag|in the bag)\b[^.]{0,40}\b(?:caddie|caddy|driver|putter|irons|wedges?|ball|clubs?|equipment)\b|"
    r"\b(?:caddie|caddy|driver|putter|irons|equipment) (?:change|switch|swap)\b|"
    r"\bnew caddie\b|\bsplits? with (?:his |her )?(?:caddie|caddy|swing coach)\b|\bswing coach\b|"
    r"\b(?:equipment|club|apparel|shoe|ball) (?:deal|sponsor(?:ship)?|contract)\b|\bsigns with\b|\bfitting\b",
    re.I,
)


def classify(headline: str, summary: str = "") -> str:
    text = f"{headline} {summary}"
    if WD_RE.search(text):
        return "wd"
    if INJURY_RE.search(text):
        return "injury"
    if EQUIP_RE.search(text):
        return "equipment"
    return "news"


CATEGORY_LABEL = {"wd": "WD", "injury": "Injury", "equipment": "Form & Notes", "news": "News"}


# ---------------------------------------------------------------------------
# Feed fetching / parsing
# ---------------------------------------------------------------------------

def fetch_url(url: str, timeout: int = 25) -> Optional[bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            return resp.read()
    except Exception as e:  # network / HTTP errors
        print(f"  feed error: {type(e).__name__}: {e}", file=sys.stderr)
        return None


def _parse_date(raw: str) -> Optional[datetime]:
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        if re.match(r"^\d{4}-\d{2}-\d{2}[T ]", raw):
            d = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        else:
            d = parsedate_to_datetime(raw)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(timezone.utc)
    except Exception:
        return None


def parse_espn_json(blob: bytes) -> List[Dict[str, Any]]:
    data = json.loads(blob.decode("utf-8"))
    out = []
    for a in data.get("articles", []) or []:
        tagged = [c.get("description", "") for c in a.get("categories", []) or [] if c.get("type") == "athlete"]
        out.append({
            "headline": a.get("headline") or "",
            "summary": a.get("description") or "",
            "published": _parse_date(a.get("published") or a.get("lastModified") or ""),
            "tagged": tagged,
            "link": ((a.get("links") or {}).get("web") or {}).get("href", ""),
        })
    return out


def parse_rss(blob: bytes) -> List[Dict[str, Any]]:
    text = blob.decode("utf-8", errors="replace").lstrip("\ufeff \n\r\t")
    if not text.startswith("<"):
        raise ValueError("not XML")
    root = ET.fromstring(text)
    items = root.findall(".//item")
    if not items:  # Atom
        ns = {"a": "http://www.w3.org/2005/Atom"}
        out = []
        for e in root.findall("a:entry", ns):
            out.append({
                "headline": e.findtext("a:title", default="", namespaces=ns),
                "summary": e.findtext("a:summary", default="", namespaces=ns) or "",
                "published": _parse_date(e.findtext("a:updated", default="", namespaces=ns)),
                "tagged": [],
                "link": "",
            })
        return out
    out = []
    for it in items:
        cats = [c.text or "" for c in it.findall("category")]
        out.append({
            "headline": it.findtext("title") or "",
            "summary": it.findtext("description") or "",
            "published": _parse_date(it.findtext("pubDate") or ""),
            "tagged": [],
            "categories": cats,
            "link": (it.findtext("link") or "").strip(),
        })
    return out


# ---------------------------------------------------------------------------
# Withdrawal flags from synced leaderboard data
# ---------------------------------------------------------------------------

def _parse_dg_stamp(s: str) -> Optional[datetime]:
    s = (s or "").strip()
    for fmt in ("%Y-%m-%d %I:%M %p", "%Y-%m-%d %H:%M:%S UTC", "%Y-%m-%d"):
        try:
            return datetime.strptime(s.replace(" UTC", "") if "UTC" in fmt else s, fmt.replace(" UTC", "")).replace(tzinfo=timezone.utc)
        except Exception:
            continue
    return None


def withdrawal_items(data_dir: Path = DATA) -> List[Dict[str, Any]]:
    out = []
    for r in _read_csv(data_dir / "dg_in_play.csv"):
        pos = (r.get("current_pos") or "").strip().upper()
        if pos not in ("WD", "DQ"):
            continue
        name = display_name_from_dg(r.get("player_name") or "")
        event = (r.get("event_name") or "the event").strip()
        when = _parse_dg_stamp(r.get("last_updated") or "")
        if pos == "WD":
            head = f"Withdrew from {event}"
            summ = f"Listed as withdrawn (WD) from {event} on the official leaderboard."
            cat = "wd"
        else:
            head = f"Disqualified at {event}"
            summ = f"Listed as disqualified (DQ) at {event} on the official leaderboard."
            cat = "news"
        out.append({
            "player": name,
            "date": when.date().isoformat() if when else "",
            "category": cat,
            "headline": clean_text(head),
            "summary": clean_text(summ),
        })
    return out


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------

def _first_pos(k: str, text: str, matcher: "Matcher") -> Optional[int]:
    norm = _norm_text(text)
    best = None
    for phrase, kk in matcher.full:
        if kk != k:
            continue
        i = norm.find(" " + phrase + " ")
        if i >= 0 and (best is None or i < best):
            best = i
    if best is None:
        toks = name_tokens(matcher.roster.get(k, ""))
        if toks:
            m = re.search(r"\b" + re.escape(toks[-1]) + r"\b", norm)
            if m:
                best = m.start()
    return best


def assign_categories(head: str, summ: str, keys: List[str], matcher: "Matcher") -> Dict[str, str]:
    """Classify an item, and for WD / injury stories only tag the golfer the story is about.

    "Justin Thomas withdraws ..." that also mentions Henrik Stenson is a WD for
    Thomas but plain news for Stenson.
    """
    base = classify(head, summ)
    out = {k: base for k in keys}
    if base not in ("wd", "injury") or len(keys) <= 1:
        return out
    subject = None
    hp = {k: _first_pos(k, head, matcher) for k in keys}
    in_head = {k: v for k, v in hp.items() if v is not None}
    if in_head:
        subject = min(in_head, key=lambda k: in_head[k])
    else:
        sp = {k: _first_pos(k, summ, matcher) for k in keys}
        in_sum = {k: v for k, v in sp.items() if v is not None}
        if in_sum:
            subject = min(in_sum, key=lambda k: in_sum[k])
    if subject is None:
        return out
    for k in keys:
        if k != subject:
            c = classify(head, summ)
            out[k] = "news" if c in ("wd", "injury") else c
    return out


def _dedupe_key(headline: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", strip_diacritics(headline.lower()))[:90]


def _similar(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    return len(short) >= 30 and long_.startswith(short)


def load_existing(path: Path) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def build(feed_results: Dict[str, Optional[List[Dict[str, Any]]]], roster: Dict[str, str],
          wd_items: List[Dict[str, Any]], existing: Optional[Dict[str, Any]],
          now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    matcher = Matcher(roster)
    # player key -> list of items
    collected: Dict[str, List[Dict[str, Any]]] = {}

    def push(k: str, item: Dict[str, Any]) -> None:
        collected.setdefault(k, []).append(item)

    raw_count = 0
    matched_count = 0
    for feed, items in feed_results.items():
        if not items:
            continue
        for it in items:
            raw_count += 1
            head = clean_text(it.get("headline", ""))
            summ = clean_text(it.get("summary", ""))
            if not head:
                continue
            if summ and _dedupe_key(summ) == _dedupe_key(head):
                summ = ""
            if len(summ) > 320:
                summ = summ[:317].rsplit(" ", 1)[0] + "…"
            tagged = [t for t in it.get("tagged", []) if t]
            keys = matcher.match(head + "\n" + summ, tagged)
            if not keys:
                continue
            matched_count += 1
            pub = it.get("published")
            date = pub.date().isoformat() if pub else ""
            cats = assign_categories(head, summ, keys, matcher)
            for k in keys:
                push(k, {"date": date, "category": cats[k], "headline": head, "summary": summ})

    for w in wd_items:
        k = name_key(w["player"])
        if k:
            push(k, {kk: w[kk] for kk in ("date", "category", "headline", "summary")})
            roster.setdefault(k, w["player"])

    # Carry forward history from the previous file so items persist after feeds roll over.
    if existing and isinstance(existing.get("players"), dict):
        for k, p in existing["players"].items():
            for it in (p or {}).get("items", []) or []:
                if not isinstance(it, dict):
                    continue
                push(k, {kk: it.get(kk, "") for kk in ("date", "category", "headline", "summary")})
            if p and p.get("name"):
                roster.setdefault(k, p["name"])

    cutoff = (now - timedelta(days=KEEP_DAYS)).date().isoformat()
    recent_cut = (now - timedelta(days=RECENT_DAYS)).date().isoformat()
    players: Dict[str, Any] = {}
    alerts: List[Dict[str, Any]] = []
    for k, items in collected.items():
        uniq: List[Dict[str, Any]] = []
        keys: List[str] = []
        for it in sorted(items, key=lambda x: x.get("date") or "", reverse=True):
            if it.get("date") and it["date"] < cutoff:
                continue
            dk = _dedupe_key(it.get("headline", ""))
            if not dk or any(_similar(dk, e) for e in keys):
                continue
            keys.append(dk)
            uniq.append({kk: it.get(kk, "") for kk in ("date", "category", "headline", "summary")})
        uniq = uniq[:MAX_ITEMS_PER_PLAYER]
        if not uniq:
            continue
        recent = [it for it in uniq if (it.get("date") or "") >= recent_cut]
        if any(it["category"] == "wd" for it in recent):
            status = "WD"
        elif any(it["category"] == "injury" for it in recent):
            status = "Injury Watch"
        elif recent:
            status = "Recent Note"
        else:
            status = "Clear"
        name = roster.get(k, k)
        players[k] = {
            "name": name,
            "status": status,
            "latest_date": uniq[0].get("date", ""),
            "items": uniq,
        }
        for it in recent:
            if it["category"] in ("wd", "injury"):
                alerts.append({"player": name, "key": k, **it})

    alerts.sort(key=lambda a: a.get("date") or "", reverse=True)
    alerts = alerts[:MAX_ALERTS]
    summary = {
        "golfers_with_news": len(players),
        "items": sum(len(p["items"]) for p in players.values()),
        "wd_alerts": sum(1 for p in players.values() if p["status"] == "WD"),
        "injury_watch": sum(1 for p in players.values() if p["status"] == "Injury Watch"),
        "active_alerts": sum(1 for p in players.values() if p["status"] in ("WD", "Injury Watch")),
        "recent_items_matched": matched_count,
        "feed_items_seen": raw_count,
    }
    return {
        "updated_at": now.replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "summary": summary,
        "players": dict(sorted(players.items())),
        "recent_alerts": alerts,
    }


def run(data_dir: Path = DATA, out_path: Path = OUT, offline_fixtures: Optional[Dict[str, bytes]] = None,
        now: Optional[datetime] = None) -> int:
    roster = load_roster(data_dir)
    print(f"Roster: {len(roster)} golfers")
    results: Dict[str, Optional[List[Dict[str, Any]]]] = {}
    for name, kind, url in FEEDS:
        blob = offline_fixtures.get(name) if offline_fixtures is not None else fetch_url(url)
        if not blob:
            results[name] = None
            print(f"  {name}: unavailable")
            continue
        try:
            items = parse_espn_json(blob) if kind == "json" else parse_rss(blob)
            results[name] = items or None
            print(f"  {name}: {len(items)} items")
        except Exception as e:
            results[name] = None
            print(f"  {name}: parse error {e}")
    ok = [n for n, v in results.items() if v]
    existing = load_existing(out_path)
    if not ok:
        if existing is not None:
            print("All feeds failed; keeping existing", out_path.name)
            return 0
        print("All feeds failed and no existing file; writing leaderboard withdrawals only")
    wd = withdrawal_items(data_dir)
    print(f"Leaderboard WD/DQ flags: {len(wd)}")
    doc = build(results, roster, wd, existing, now=now)
    tmp = out_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, out_path)
    s = doc["summary"]
    print(f"Wrote {out_path}: {s['golfers_with_news']} golfers, {s['items']} items, "
          f"{s['wd_alerts']} WD, {s['injury_watch']} injury watch; feeds ok {len(ok)}/{len(FEEDS)}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=str(DATA))
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args(argv)
    return run(Path(a.data_dir), Path(a.out))


if __name__ == "__main__":
    sys.exit(main())
