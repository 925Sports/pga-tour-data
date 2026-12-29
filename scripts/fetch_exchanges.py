#!/usr/bin/env python3
"""Fetch normalized golf odds from prediction markets and betting exchanges.

Adapters:
  1. Kalshi     — consumes 925Sports/pga-props-data/data/kalshi/all_kalshi.csv
                  (KXPGATOUR, KXPGATOP5/10/20, KXPGAMAKECUT, KXPGAH2H).
  2. Polymarket — public Gamma API (gamma-api.polymarket.com) active golf/PGA
                  events & markets using actionable buy/ask prices.
  3. Novig      — NOVIG-V3 signed REST API (api.novig.com/v3/markets) when
                  NOVIG_KEY_ID and NOVIG_PRIVATE_KEY are configured; graceful
                  no-data path otherwise.

Outputs:
  - data/exchange_odds.csv      (outrights / top-finishes / make-cut / futures)
  - data/exchange_matchups.csv  (H2H matchups in dg_matchups.csv-compatible shape)
  - data/exchange_status.json   (per-exchange live market counts & adapter status)
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
sys.path.insert(0, str(ROOT / "scripts"))

import betting_best_bets as bb  # noqa: E402

USER_AGENT = "925Sports-PGA-Hub/1.0"
KALSHI_CSV_URL = "https://raw.githubusercontent.com/925Sports/pga-props-data/main/data/kalshi/all_kalshi.csv"
POLYMARKET_GAMMA_URLS = (
    "https://gamma-api.polymarket.com/events?active=true&closed=false&limit=50&tag_slug=golf",
    "https://gamma-api.polymarket.com/events?active=true&closed=false&limit=50&tag_slug=pga",
)
NOVIG_DEFAULT_HOST = "https://api.novig.com"

KALSHI_SERIES_MARKET = {
    "KXPGATOUR": "win",
    "KXPGATOP5": "top_5",
    "KXPGATOP10": "top_10",
    "KXPGATOP20": "top_20",
    "KXPGAMAKECUT": "make_cut",
    "KXPGAH2H": "round_matchups",
}

ODDS_FIELDNAMES = [
    "exchange", "tour", "market", "event_name", "player_name",
    "implied_prob", "american_odds", "decimal_odds",
    "fee_pct", "fee_adjusted_american", "fee_adjusted_decimal",
    "bid_prob", "ask_prob", "volume", "open_interest",
    "contract_ticker", "is_future", "scraped_at",
]

MATCHUP_FIELDNAMES = [
    "tour", "market", "event_name", "ties",
    "p1_player_name", "p2_player_name",
    "kalshi_p1", "kalshi_p2",
    "polymarket_p1", "polymarket_p2",
    "novig_p1", "novig_p2",
    "scraped_at",
]

# Non-player outcome labels to ignore on multi-outcome Polymarket events.
NON_PLAYER_LABELS = {
    "yes", "no", "tie", "draw", "other", "field", "any other", "none",
    "usa", "europe", "team usa", "team europe", "international",
}
NUMERIC_BUCKET_RE = re.compile(r"^\d+(?:\s*[-–+]\s*\d+|\+)?$")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def http_get_text(url: str, headers: Optional[Dict[str, str]] = None, timeout: int = 20) -> str:
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json,text/csv,*/*"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _to_last_first(name: str) -> str:
    s = str(name or "").strip()
    if not s:
        return ""
    if "," in s:
        return s
    parts = s.split()
    if len(parts) < 2:
        return s
    # Handle suffixes like Jr., III, II
    if parts[-1].rstrip(".").lower() in ("jr", "sr", "ii", "iii", "iv") and len(parts) >= 3:
        return f"{parts[-2]} {parts[-1]}, {' '.join(parts[:-2])}"
    return f"{parts[-1]}, {' '.join(parts[:-1])}"


def build_player_name_index(root: Path = ROOT) -> Dict[str, str]:
    """Map normalized name_key -> canonical 'Last, First' from hub CSVs & player_ties.csv."""
    idx: Dict[str, str] = {}
    data_dir = root / "data"
    # Priority 1: Hub betting/ranking CSVs already in canonical Last, First format
    for fname in ("dg_outrights.csv", "betting_odds.csv", "dg_field.csv", "dg_rankings.csv"):
        p = data_dir / fname
        if not p.exists():
            continue
        try:
            with p.open(newline="", encoding="utf-8-sig") as f:
                for r in csv.DictReader(f):
                    raw = (r.get("player_name") or "").strip()
                    if not raw:
                        continue
                    nk = bb.name_key(raw)
                    if nk and nk not in idx:
                        idx[nk] = raw
        except OSError:
            continue
    # Priority 2: player_ties.csv (First Last -> Last, First)
    pt = root / "player_ties.csv"
    if pt.exists():
        try:
            with pt.open(newline="", encoding="utf-8-sig") as f:
                for r in csv.DictReader(f):
                    raw = (r.get("PLAYER") or "").strip()
                    if not raw:
                        continue
                    nk = bb.name_key(raw)
                    if nk and nk not in idx:
                        idx[nk] = _to_last_first(raw)
        except OSError:
            pass
    return idx


def canonicalize_player(name: str, name_index: Dict[str, str]) -> str:
    nk = bb.name_key(name)
    if nk in name_index:
        return name_index[nk]
    return _to_last_first(name)


def _safe_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        f = float(val)
        return f if f == f else None
    except (TypeError, ValueError):
        return None


def make_odds_row(
    exchange: str,
    market: str,
    event_name: str,
    player_name: str,
    prob: float,
    *,
    tour: str = "PGA",
    bid_prob: Optional[float] = None,
    ask_prob: Optional[float] = None,
    volume: Optional[float] = None,
    open_interest: Optional[float] = None,
    contract_ticker: str = "",
    is_future: bool = False,
    scraped_at: str = "",
) -> Optional[Dict[str, Any]]:
    if prob is None or prob <= 0.0005 or prob >= 0.9995:
        return None
    am = bb.implied_to_american(prob)
    dec = bb.american_to_decimal(am)
    eff_dec = bb.effective_decimal(am, exchange)
    if am is None or dec is None or eff_dec is None:
        return None
    fee = bb.exchange_fee_per_contract(exchange, prob)
    eff_am = bb.decimal_to_american(eff_dec)
    return {
        "exchange": exchange,
        "tour": bb.normalize_tour(tour or "PGA"),
        "market": market,
        "event_name": event_name,
        "player_name": player_name,
        "implied_prob": round(prob, 4),
        "american_odds": int(round(am)),
        "decimal_odds": round(dec, 4),
        "fee_pct": round(fee * 100.0, 3),
        "fee_adjusted_american": int(round(eff_am)) if eff_am is not None else int(round(am)),
        "fee_adjusted_decimal": round(eff_dec, 4),
        "bid_prob": round(bid_prob, 4) if bid_prob is not None else "",
        "ask_prob": round(ask_prob, 4) if ask_prob is not None else "",
        "volume": round(volume, 2) if volume is not None else "",
        "open_interest": round(open_interest, 2) if open_interest is not None else "",
        "contract_ticker": contract_ticker,
        "is_future": "1" if is_future else "0",
        "scraped_at": scraped_at or utc_now_iso(),
    }


# ------------------------------------------------------------------ Kalshi

def parse_kalshi_title(title: str, series: str) -> Tuple[str, str]:
    """Extract (event_name, player_or_matchup) from a Kalshi golf market title."""
    t = str(title or "").strip()
    event_name = ""
    body = t
    if ":" in t:
        event_name, body = [p.strip() for p in t.split(":", 1)]
    # Strip trailing outcome verbs
    body = re.sub(
        r"\s+(?:wins|to win|finishes?\s+in\s+the\s+top\s+\d+|top\s+\d+|makes?\s+the\s+cut|leads?\s+after\s+round\s+\d+)\??$",
        "",
        body,
        flags=re.I,
    ).strip()
    body = re.sub(r"^Will\s+", "", body, flags=re.I).strip()
    return event_name, body


def parse_kalshi_csv(
    csv_text: str,
    name_index: Dict[str, str],
    *,
    now_utc: Optional[datetime] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    odds_rows: List[Dict[str, Any]] = []
    h2h_rows: List[Dict[str, Any]] = []
    if not csv_text or not csv_text.strip():
        return odds_rows, h2h_rows
    now = now_utc or datetime.now(timezone.utc)
    reader = csv.DictReader(io.StringIO(csv_text))
    for r in reader:
        status = (r.get("status") or "").strip().lower()
        if status and status not in ("active", "open", "initialized"):
            continue
        series = (r.get("series") or "").strip().upper()
        market = KALSHI_SERIES_MARKET.get(series)
        if not market:
            continue
        yes_bid = _safe_float(r.get("yes_bid"))
        yes_ask = _safe_float(r.get("yes_ask"))
        last_p = _safe_float(r.get("last_price"))
        prob = yes_ask if (yes_ask is not None and 0.001 <= yes_ask <= 0.995) else last_p
        if prob is None or prob <= 0.001 or prob >= 0.995:
            continue
        event_name, parsed_body = parse_kalshi_title(r.get("title") or "", series)
        if not parsed_body:
            continue
        # Detect long-dated futures (> 21 days to close)
        is_future = False
        close_str = (r.get("close_time") or "").strip()
        if close_str:
            try:
                dt = datetime.fromisoformat(close_str.replace("Z", "+00:00"))
                if (dt - now).days > 21:
                    is_future = True
            except ValueError:
                pass

        scraped_at = (r.get("scraped_at") or "").strip() or utc_now_iso()

        if market == "round_matchups":
            m_vs = re.split(r"\s+vs\.?\s+|\s+over\s+", parsed_body, maxsplit=1, flags=re.I)
            if len(m_vs) == 2:
                p1 = canonicalize_player(m_vs[0].strip(), name_index)
                p2 = canonicalize_player(m_vs[1].strip(), name_index)
                am1 = bb.implied_to_american(prob)
                am2 = bb.implied_to_american(1.0 - prob)
                if am1 is not None and am2 is not None:
                    h2h_rows.append({
                        "tour": "PGA",
                        "market": "round_matchups",
                        "event_name": event_name,
                        "ties": "void",
                        "p1_player_name": p1,
                        "p2_player_name": p2,
                        "kalshi_p1": int(round(am1)),
                        "kalshi_p2": int(round(am2)),
                        "polymarket_p1": "", "polymarket_p2": "",
                        "novig_p1": "", "novig_p2": "",
                        "scraped_at": scraped_at,
                    })
            continue

        player = canonicalize_player(parsed_body, name_index)
        row = make_odds_row(
            "kalshi", market, event_name, player, prob,
            tour="PGA",
            bid_prob=yes_bid, ask_prob=yes_ask,
            volume=_safe_float(r.get("volume")),
            open_interest=_safe_float(r.get("open_interest")),
            contract_ticker=(r.get("ticker") or "").strip(),
            is_future=is_future,
            scraped_at=scraped_at,
        )
        if row:
            odds_rows.append(row)
    return odds_rows, h2h_rows


def fetch_kalshi(name_index: Dict[str, str], url: str = KALSHI_CSV_URL) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    try:
        txt = http_get_text(url)
        odds_rows, h2h_rows = parse_kalshi_csv(txt, name_index)
        events = sorted({r["event_name"] for r in odds_rows if r.get("event_name")})
        return odds_rows, h2h_rows, {
            "status": "ok",
            "outright_count": len(odds_rows),
            "matchup_count": len(h2h_rows),
            "events": events,
            "fee_model": "0.07 * p * (1 - p) per $1 contract",
        }
    except Exception as exc:
        return [], [], {"status": "error", "error": str(exc), "outright_count": 0, "matchup_count": 0, "events": []}


# ------------------------------------------------------------------ Polymarket

def _classify_polymarket_event(title: str, slug: str) -> Optional[Tuple[str, bool]]:
    """Return (market, is_future) for a Polymarket golf event, or None if not a player odds event."""
    tl = f"{title} {slug}".lower()
    if any(k in tl for k in ("shutdown", "hole in one", "hole-in-one", "ryder cup", "presidents cup", "grand slam", "play in")):
        return None
    if any(k in tl for k in ("player of the year", "world no. 1", "world no 1", "first major", "fedex cup", "pga tour wins")):
        return ("futures", True)
    if "top 5" in tl or "top-5" in tl:
        return ("top_5", False)
    if "top 10" in tl or "top-10" in tl:
        return ("top_10", False)
    if "top 20" in tl or "top-20" in tl:
        return ("top_20", False)
    if "make cut" in tl or "make the cut" in tl:
        return ("make_cut", False)
    if any(k in tl for k in ("winner", "champion", "masters", "u.s. open", "us open", "open championship", "pga championship", "classic", "invitational", "open")):
        return ("win", False)
    return None


def _polymarket_buy_price(m: Dict[str, Any]) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """Return (buy_prob, best_bid, best_ask) from a Gamma market object."""
    bid = _safe_float(m.get("bestBid"))
    ask = _safe_float(m.get("bestAsk"))
    mid = None
    raw_prices = m.get("outcomePrices")
    if isinstance(raw_prices, str):
        try:
            arr = json.loads(raw_prices)
            if arr:
                mid = _safe_float(arr[0])
        except json.JSONDecodeError:
            pass
    elif isinstance(raw_prices, list) and raw_prices:
        mid = _safe_float(raw_prices[0])

    # Prefer actionable CLOB ask when liquid (reasonable spread); otherwise fall back to mid/outcomePrice
    if ask is not None and 0.002 <= ask <= 0.99:
        if bid is not None and (ask - bid) <= 0.25:
            return ask, bid, ask
        if mid is not None and abs(ask - mid) <= 0.15:
            return ask, bid, ask
    if mid is not None and 0.002 <= mid <= 0.99:
        return mid, bid, ask
    return None, bid, ask


def _is_player_label(label: str) -> bool:
    s = str(label or "").strip()
    if not s or len(s) < 4:
        return False
    if s.lower() in NON_PLAYER_LABELS:
        return False
    if NUMERIC_BUCKET_RE.match(s):
        return False
    # Require at least two alphabetic words (First Last)
    words = [w for w in re.split(r"\s+", s) if re.search(r"[A-Za-z]", w)]
    return len(words) >= 2


def parse_polymarket_events(
    events: Sequence[Dict[str, Any]],
    name_index: Dict[str, str],
    *,
    now_utc: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    now = now_utc or datetime.now(timezone.utc)
    scraped_at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    seen_ids = set()
    for ev in events or []:
        ev_id = str(ev.get("id") or ev.get("slug") or "")
        if ev_id in seen_ids:
            continue
        seen_ids.add(ev_id)
        if ev.get("closed") is True or ev.get("active") is False:
            continue
        title = str(ev.get("title") or "").strip()
        slug = str(ev.get("slug") or "").strip()
        cls = _classify_polymarket_event(title, slug)
        if not cls:
            continue
        market, is_future = cls
        end_str = str(ev.get("endDate") or "").strip()
        if end_str and not is_future:
            try:
                dt = datetime.fromisoformat(end_str.replace("Z", "+00:00"))
                if (dt - now).days > 21:
                    is_future = True
            except ValueError:
                pass
        for m in (ev.get("markets") or []):
            if m.get("closed") is True or m.get("active") is False:
                continue
            label = str(m.get("groupItemTitle") or "").strip()
            if not _is_player_label(label):
                continue
            prob, bid, ask = _polymarket_buy_price(m)
            if prob is None:
                continue
            player = canonicalize_player(label, name_index)
            row = make_odds_row(
                "polymarket", market, title, player, prob,
                tour="PGA",
                bid_prob=bid, ask_prob=ask,
                volume=_safe_float(m.get("volumeNum") or m.get("volume")),
                open_interest=_safe_float(m.get("liquidityNum") or m.get("liquidity")),
                contract_ticker=str(m.get("id") or m.get("slug") or ""),
                is_future=is_future,
                scraped_at=scraped_at,
            )
            if row:
                rows.append(row)
    return rows


def fetch_polymarket(name_index: Dict[str, str], urls: Sequence[str] = POLYMARKET_GAMMA_URLS) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    all_events: List[Dict[str, Any]] = []
    errors: List[str] = []
    for url in urls:
        try:
            data = json.loads(http_get_text(url))
            if isinstance(data, list):
                all_events.extend(data)
        except Exception as exc:
            errors.append(str(exc))
    if not all_events and errors:
        return [], {"status": "error", "error": "; ".join(errors), "outright_count": 0, "futures_count": 0, "events": []}
    rows = parse_polymarket_events(all_events, name_index)
    outrights = [r for r in rows if r["market"] != "futures"]
    futures = [r for r in rows if r["market"] == "futures"]
    events = sorted({r["event_name"] for r in rows if r.get("event_name")})
    return rows, {
        "status": "ok",
        "outright_count": len(outrights),
        "futures_count": len(futures),
        "total_count": len(rows),
        "events": events,
        "fee_model": "0% taker fee (CLOB buy/ask price)",
    }


# ------------------------------------------------------------------ Novig (NOVIG-V3)

def build_novig_v3_canonical(ts_ms: str, method: str, path: str, query: str = "", raw_body: bytes = b"") -> str:
    """Build the 6-line NOVIG-V3 canonical signing string."""
    body_hash = hashlib.sha256(raw_body).hexdigest()
    return "\n".join(["NOVIG-V3", ts_ms, method.upper(), path, query, body_hash])


def parse_novig_markets(items: Sequence[Dict[str, Any]], name_index: Dict[str, str]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Normalize Novig v3 market objects into Hub exchange_odds / exchange_matchups rows."""
    odds_rows: List[Dict[str, Any]] = []
    h2h_rows: List[Dict[str, Any]] = []
    scraped_at = utc_now_iso()
    for m in items or []:
        sport = str(m.get("sport") or m.get("league") or m.get("eventName") or "").lower()
        if not any(k in sport for k in ("golf", "pga", "masters", "dp world", "korn ferry")):
            continue
        mtype = str(m.get("type") or "").upper()
        event_name = str(m.get("eventName") or m.get("description") or "PGA Tour").strip()
        outcomes = m.get("outcomes") or []
        if mtype == "MONEY" and len(outcomes) == 2:
            p1_raw = str(outcomes[0].get("name") or outcomes[0].get("description") or "").strip()
            p2_raw = str(outcomes[1].get("name") or outcomes[1].get("description") or "").strip()
            pr1 = _safe_float(outcomes[0].get("price") or outcomes[0].get("ask"))
            pr2 = _safe_float(outcomes[1].get("price") or outcomes[1].get("ask"))
            if _is_player_label(p1_raw) and _is_player_label(p2_raw) and pr1 and pr2:
                am1 = bb.implied_to_american(pr1)
                am2 = bb.implied_to_american(pr2)
                if am1 is not None and am2 is not None:
                    h2h_rows.append({
                        "tour": "PGA",
                        "market": "tournament_matchups",
                        "event_name": event_name,
                        "ties": "void",
                        "p1_player_name": canonicalize_player(p1_raw, name_index),
                        "p2_player_name": canonicalize_player(p2_raw, name_index),
                        "kalshi_p1": "", "kalshi_p2": "",
                        "polymarket_p1": "", "polymarket_p2": "",
                        "novig_p1": int(round(am1)), "novig_p2": int(round(am2)),
                        "scraped_at": scraped_at,
                    })
            continue
        # Outright / finish binary markets
        mkt_key = "win"
        desc_l = str(m.get("description") or "").lower()
        if "top 5" in desc_l: mkt_key = "top_5"
        elif "top 10" in desc_l: mkt_key = "top_10"
        elif "top 20" in desc_l: mkt_key = "top_20"
        elif "cut" in desc_l: mkt_key = "make_cut"
        for oc in outcomes:
            nm = str(oc.get("name") or oc.get("playerName") or "").strip()
            pr = _safe_float(oc.get("price") or oc.get("ask"))
            if _is_player_label(nm) and pr is not None:
                row = make_odds_row(
                    "novig", mkt_key, event_name, canonicalize_player(nm, name_index), pr,
                    tour="PGA", ask_prob=pr,
                    contract_ticker=str(oc.get("outcomeId") or m.get("marketId") or ""),
                    scraped_at=scraped_at,
                )
                if row:
                    odds_rows.append(row)
    return odds_rows, h2h_rows


def fetch_novig(name_index: Dict[str, str]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    """Fetch Novig golf markets via NOVIG-V3 signed API when credentials are present."""
    key_id = (os.environ.get("NOVIG_KEY_ID") or "").strip()
    priv_pem = (os.environ.get("NOVIG_PRIVATE_KEY") or "").strip()
    host = (os.environ.get("NOVIG_HOST") or NOVIG_DEFAULT_HOST).rstrip("/")
    if not key_id or not priv_pem:
        return [], [], {
            "status": "credentials_required",
            "outright_count": 0,
            "matchup_count": 0,
            "events": [],
            "fee_model": "0% commission (peer-to-peer exchange)",
            "note": "Novig v3 API requires signed NOVIG-V3 headers on GET requests. Set NOVIG_KEY_ID and NOVIG_PRIVATE_KEY secrets to enable live Novig golf odds.",
        }
    try:
        from cryptography.hazmat.primitives import serialization, hashes  # type: ignore
        from cryptography.hazmat.primitives.asymmetric import ec, ed25519  # type: ignore
    except ImportError:
        return [], [], {
            "status": "missing_dependency",
            "outright_count": 0, "matchup_count": 0, "events": [],
            "note": "Install cryptography package to sign NOVIG-V3 requests.",
        }
    try:
        ts_ms = str(int(time.time() * 1000))
        path = "/v3/markets"
        query = "limit=500"
        canonical = build_novig_v3_canonical(ts_ms, "GET", path, query, b"").encode("utf-8")
        key = serialization.load_pem_private_key(priv_pem.encode("utf-8"), password=None)
        if isinstance(key, ed25519.Ed25519PrivateKey):
            sig = key.sign(canonical)
        else:
            sig = key.sign(canonical, ec.ECDSA(hashes.SHA256()))
        headers = {
            "Novig-Key-Id": key_id,
            "Novig-Timestamp": ts_ms,
            "Novig-Signature": base64.b64encode(sig).decode("ascii"),
        }
        payload = json.loads(http_get_text(f"{host}{path}?{query}", headers=headers))
        items = payload.get("items") if isinstance(payload, dict) else payload
        odds_rows, h2h_rows = parse_novig_markets(items or [], name_index)
        return odds_rows, h2h_rows, {
            "status": "ok",
            "outright_count": len(odds_rows),
            "matchup_count": len(h2h_rows),
            "events": sorted({r["event_name"] for r in odds_rows if r.get("event_name")}),
            "fee_model": "0% commission (peer-to-peer exchange)",
        }
    except Exception as exc:
        return [], [], {"status": "error", "error": str(exc), "outright_count": 0, "matchup_count": 0, "events": []}


def write_csv(path: Path, fieldnames: Sequence[str], rows: Sequence[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def run(data_dir: Path = DATA_DIR, root: Path = ROOT) -> Dict[str, Any]:
    name_index = build_player_name_index(root)
    k_odds, k_h2h, k_status = fetch_kalshi(name_index)
    p_odds, p_status = fetch_polymarket(name_index)
    n_odds, n_h2h, n_status = fetch_novig(name_index)

    all_odds = k_odds + p_odds + n_odds
    all_h2h = k_h2h + n_h2h

    write_csv(data_dir / "exchange_odds.csv", ODDS_FIELDNAMES, all_odds)
    write_csv(data_dir / "exchange_matchups.csv", MATCHUP_FIELDNAMES, all_h2h)

    status = {
        "updated_at": utc_now_iso(),
        "total_odds_rows": len(all_odds),
        "total_matchup_rows": len(all_h2h),
        "exchanges": {
            "kalshi": k_status,
            "polymarket": p_status,
            "novig": n_status,
        },
    }
    (data_dir / "exchange_status.json").write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8")
    return status


def main() -> int:
    status = run()
    print(json.dumps(status, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
