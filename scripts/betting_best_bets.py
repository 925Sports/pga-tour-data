"""Betting best-bets math for the 925 Betting Odds, H2H and 3-Ball views.

Reference implementation of the odds conversions, expected-value math,
best-book line shopping and matchup parsing that ``index.html`` performs in
the browser. Kept dependency-free so it can be unit tested and reused by
future generators. Nothing here writes data files.
"""
from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

BEST_BET_EV = 5.0
PLUS_EV = 2.0

# Sportsbook columns -> display names. Model/baseline columns are never books.
BOOK_LABELS: Dict[str, str] = {
    "draftkings": "DraftKings",
    "fanduel": "FanDuel",
    "bet365": "Bet365",
    "betmgm": "BetMGM",
    "caesars": "Caesars",
    "pinnacle": "Pinnacle",
    "bovada": "Bovada",
    "pointsbet": "PointsBet",
    "unibet": "Unibet",
    "betway": "Betway",
    "betonline": "BetOnline",
    "skybet": "Sky Bet",
    "williamhill": "William Hill",
    "betcris": "BetCRIS",
    "betrivers": "BetRivers",
}
# Major US-legal sportsbooks. Best Bets default to line-shopping only these.
US_BOOKS = ("draftkings", "fanduel", "betmgm", "caesars", "bet365", "betrivers")
# Offshore / sharp / international books stay available under "All Books".
OTHER_BOOKS = tuple(b for b in BOOK_LABELS if b not in US_BOOKS)

NON_BOOK_PREFIXES = ("dg", "datagolf", "baseline", "model", "consensus", "average", "avg")

MARKET_LABELS = {
    "win": "Win",
    "top_5": "Top 5",
    "top_10": "Top 10",
    "top_20": "Top 20",
    "make_cut": "Make Cut",
    "tournament_matchups": "Tournament H2H",
    "round_matchups": "Round H2H",
    "3_balls": "3-Balls",
}


def parse_american(value: Any) -> Optional[float]:
    """Parse an American price ('+150', '-110', '403.5', 250). Returns None if unusable."""
    if value is None:
        return None
    s = str(value).strip().replace(",", "")
    if not s or s.lower() in {"n/a", "na", "-", "\u2014", "none", "null", "nan"}:
        return None
    if s.startswith("+"):
        s = s[1:]
    try:
        n = float(s)
    except ValueError:
        m = re.search(r"-?\d+(?:\.\d+)?", s)
        if not m:
            return None
        n = float(m.group(0))
    if n == 0 or n != n:
        return None
    # American prices live outside (-100, 100); anything inside is not a valid price.
    if -100 < n < 100:
        return None
    return n


def american_to_decimal(value: Any) -> Optional[float]:
    n = parse_american(value)
    if n is None:
        return None
    return 1 + n / 100 if n > 0 else 1 + 100 / abs(n)


def decimal_to_american(dec: Optional[float]) -> Optional[float]:
    if dec is None or dec <= 1:
        return None
    if dec >= 2:
        return round((dec - 1) * 100)
    return -round(100 / (dec - 1))


def american_to_implied(value: Any) -> Optional[float]:
    dec = american_to_decimal(value)
    return None if dec is None else 1 / dec


def implied_to_american(p: Optional[float]) -> Optional[float]:
    if p is None or p <= 0 or p >= 1:
        return None
    return decimal_to_american(1 / p)


def format_american(value: Any) -> str:
    n = parse_american(value)
    if n is None:
        return "\u2014"
    n = round(n)
    return f"+{n}" if n > 0 else str(n)


def ev_percent(model_prob: Optional[float], price: Any) -> Optional[float]:
    """Expected value (%) of a $1 bet: (model_prob * decimal_odds - 1) * 100."""
    dec = american_to_decimal(price)
    if model_prob is None or dec is None:
        return None
    return (model_prob * dec - 1) * 100


def bet_tier(ev: Optional[float]) -> str:
    """'best' for EV >= +5%, 'plus' for EV >= +2%, '' otherwise."""
    if ev is None:
        return ""
    if ev >= BEST_BET_EV:
        return "best"
    if ev >= PLUS_EV:
        return "plus"
    return ""


def is_book_column(col: str) -> bool:
    c = col.lower()
    if c.startswith(NON_BOOK_PREFIXES):
        return False
    return c in BOOK_LABELS


def book_label(col: str) -> str:
    return BOOK_LABELS.get(col.lower(), col.replace("_", " ").title())


def resolve_books(
    us_books_only: bool = False,
    allowed_books: Optional[Iterable[str]] = None,
    book: Optional[str] = None,
) -> Optional[set]:
    """Return the set of sportsbook columns in scope, or None for every book.

    ``book`` (a single sportsbook) wins, then ``allowed_books``, then ``us_books_only``.
    """
    if book:
        return {str(book).strip().lower()}
    if allowed_books is not None:
        return {str(b).strip().lower() for b in allowed_books}
    if us_books_only:
        return set(US_BOOKS)
    return None


def _in_scope(col: str, scope: Optional[set]) -> bool:
    return scope is None or col.lower() in scope


def best_book(prices: Dict[str, Any], allowed: Optional[set] = None) -> Optional[Dict[str, Any]]:
    """Pick the highest-paying sportsbook price from {book_column: american_price}.

    ``allowed`` limits the sportsbooks considered (None = all books).
    """
    best = None
    for col, raw in prices.items():
        if not is_book_column(col) or not _in_scope(col, allowed):
            continue
        dec = american_to_decimal(raw)
        if dec is None:
            continue
        if best is None or dec > best["decimal"] + 1e-12:
            best = {"book": col, "label": book_label(col), "american": parse_american(raw), "decimal": dec}
    return best


def all_book_prices(prices: Dict[str, Any], allowed: Optional[set] = None) -> List[Dict[str, Any]]:
    out = []
    for col, raw in prices.items():
        if not is_book_column(col) or not _in_scope(col, allowed):
            continue
        dec = american_to_decimal(raw)
        if dec is None:
            continue
        out.append({"book": col, "label": book_label(col), "american": parse_american(raw), "decimal": dec})
    out.sort(key=lambda x: -x["decimal"])
    return out


def name_key(name: Any) -> str:
    s = str(name or "").strip()
    if "," in s:
        last, first = s.split(",", 1)
        s = f"{first.strip()} {last.strip()}"
    s = s.lower()
    s = re.sub(r"[^a-z ]+", "", s.replace("-", " "))
    return " ".join(sorted(t for t in s.split() if t))


def normalize_market(m: Any) -> str:
    s = str(m or "").strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {"top5": "top_5", "top10": "top_10", "top20": "top_20", "winner": "win", "outright": "win",
               "made_cut": "make_cut", "3_ball": "3_balls", "3ball": "3_balls", "3balls": "3_balls"}
    return aliases.get(s, s)


def fair_price_from_outright(row: Dict[str, Any]) -> Optional[float]:
    for col in ("dg_baseline", "dg_baseline_history_fit"):
        n = parse_american(row.get(col))
        if n is not None:
            return n
    return None


def build_outright_board(
    betting_rows: Sequence[Dict[str, Any]],
    outright_rows: Sequence[Dict[str, Any]] = (),
    *,
    us_books_only: bool = False,
    allowed_books: Optional[Iterable[str]] = None,
    book: Optional[str] = None,
    tour: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Merge betting_odds.csv with multi-book outright rows and score each golfer/market.

    ``us_books_only`` / ``allowed_books`` / ``book`` restrict which sportsbooks are
    line-shopped for Best Price, Best Book and Edge %. ``tour`` keeps only rows for
    that tour (PGA, OPP, DP WORLD, KFT); None keeps every tour.
    """
    scope = resolve_books(us_books_only, allowed_books, book)
    want_tour = normalize_tour(tour) if tour else None
    multi: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for r in outright_rows:
        multi[(normalize_market(r.get("market")), name_key(r.get("player_name")),
               normalize_tour(r.get("tour")))] = r
    multi_any: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for (mk, nk, _t), r in multi.items():
        multi_any.setdefault((mk, nk), r)

    board: List[Dict[str, Any]] = []
    seen = set()
    seen_tour = set()

    def score(market: str, name: str, tour: str, prices: Dict[str, Any], fair: Optional[float]) -> Dict[str, Any]:
        best = best_book(prices, scope)
        model_prob = american_to_implied(fair) if fair is not None else None
        ev = ev_percent(model_prob, best["american"]) if best and model_prob is not None else None
        return {
            "market": market,
            "market_label": MARKET_LABELS.get(market, market),
            "player_name": name,
            "tour": tour,
            "books": all_book_prices(prices, scope),
            "best_price": best["american"] if best else None,
            "best_book": best["label"] if best else None,
            "fair_odds": fair,
            "implied_prob": (1 / best["decimal"]) if best else None,
            "model_prob": model_prob,
            "ev_pct": ev,
            "tier": bet_tier(ev),
        }

    for r in betting_rows:
        market = normalize_market(r.get("market"))
        key = (market, name_key(r.get("player_name")))
        seen.add(key)
        seen_tour.add(key + (normalize_tour(r.get("tour")),))
        if want_tour and normalize_tour(r.get("tour")) not in (want_tour, ""):
            continue
        prices: Dict[str, Any] = {}
        for col, val in r.items():
            if col.startswith("odds_") and is_book_column(col[5:]):
                prices[col[5:]] = val
        fair = parse_american(r.get("odds_datagolf_baseline"))
        m = multi.get(key + (normalize_tour(r.get("tour")),)) or (
            multi_any.get(key) if normalize_tour(r.get("tour")) in ("PGA", "OPP", "") else None)
        if m:
            for col, val in m.items():
                if is_book_column(col) and parse_american(val) is not None:
                    prices[col] = val
            if fair is None:
                fair = fair_price_from_outright(m)
        board.append(score(market, r.get("player_name", ""), normalize_tour(r.get("tour")), prices, fair))

    for (market, nk, mtour), m in multi.items():
        if (market, nk, mtour) in seen_tour:
            continue
        # Legacy behaviour: PGA / OPP betting rows already absorbed the matching outright row.
        if mtour in ("PGA", "OPP", "") and (market, nk) in seen:
            continue
        if want_tour and mtour not in (want_tour, ""):
            continue
        prices = {c: v for c, v in m.items() if is_book_column(c)}
        board.append(score(market, m.get("player_name", ""), mtour, prices,
                           fair_price_from_outright(m)))
    return board


def normalize_tour(t: Any) -> str:
    """Normalize tour codes: euro/eur -> DP WORLD, kft -> KFT, pga -> PGA."""
    s = str(t or "").strip().upper().replace("_", " ")
    if s in ("EURO", "EUR", "DP WORLD", "DP WORLD TOUR", "DPWORLD", "EUROPEAN"):
        return "DP WORLD"
    if s in ("KFT", "KORN FERRY", "KORN FERRY TOUR"):
        return "KFT"
    return s


def top_best_bets(board: Sequence[Dict[str, Any]], limit: int = 6, min_ev: float = PLUS_EV) -> List[Dict[str, Any]]:
    plays = [b for b in board if b.get("ev_pct") is not None and b["ev_pct"] >= min_ev]
    plays.sort(key=lambda b: -b["ev_pct"])
    return plays[:limit]


# ---------------------------------------------------------------- matchups

def _slot_prices(row: Dict[str, Any], slot: str) -> Dict[str, Any]:
    out = {}
    suffix = "_" + slot
    for col, val in row.items():
        if col.endswith(suffix):
            out[col[: -len(suffix)]] = val
    return out


def matchup_market_kind(market: Any, row: Optional[Dict[str, Any]] = None) -> str:
    m = normalize_market(market)
    if row is not None and (row.get("p3_player_name") or "").strip():
        return "3_balls"
    if "3" in m and "ball" in m:
        return "3_balls"
    if "tournament" in m:
        return "tournament_matchups"
    return "round_matchups"


def parse_matchups(
    rows: Sequence[Dict[str, Any]],
    *,
    us_books_only: bool = False,
    allowed_books: Optional[Iterable[str]] = None,
    book: Optional[str] = None,
    tour: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Turn dg_matchups.csv rows into scored matchup / 3-ball records.

    ``us_books_only`` / ``allowed_books`` / ``book`` restrict the sportsbooks used for
    each side's Best Price and Edge %. ``tour`` keeps only that tour's matchups.
    """
    scope = resolve_books(us_books_only, allowed_books, book)
    want_tour = normalize_tour(tour) if tour else None
    out: List[Dict[str, Any]] = []
    for row in rows or []:
        if want_tour and normalize_tour(row.get("tour")) not in (want_tour, ""):
            continue
        kind = matchup_market_kind(row.get("market"), row)
        slots = ["p1", "p2"] + (["p3"] if kind == "3_balls" else [])
        names = [(row.get(f"{s}_player_name") or "").strip() for s in slots]
        if sum(1 for n in names if n) < 2:
            continue
        ties = str(row.get("ties") or "").strip().lower()
        fair_raw = _slot_prices(row, "p1")
        fair_cols = {k for k in fair_raw if k.lower().startswith(NON_BOOK_PREFIXES)}
        has_tie_price = any(
            parse_american(row.get(f"{c}_tie")) is not None for c in list(BOOK_LABELS) + list(fair_cols)
        )
        tie_offered = "separate" in ties or (has_tie_price and not any(w in ties for w in ("void", "dead")))

        fair_prices = []
        for s in slots:
            fp = None
            for c in fair_cols:
                fp = parse_american(row.get(f"{c}_{s}"))
                if fp is not None:
                    break
            fair_prices.append(fp)
        fair_tie = None
        for c in fair_cols:
            fair_tie = parse_american(row.get(f"{c}_tie"))
            if fair_tie is not None:
                break
        implied = [american_to_implied(f) for f in fair_prices]
        total = sum(p for p in implied if p is not None)
        if tie_offered and fair_tie is not None:
            total += american_to_implied(fair_tie) or 0
        complete = all(p is not None for p in implied) and total > 0
        sides = []
        for s, name, fp, ip in zip(slots, names, fair_prices, implied):
            books = {k: v for k, v in _slot_prices(row, s).items() if is_book_column(k)}
            best = best_book(books, scope)
            model_prob = (ip / total) if (complete and ip is not None) else None
            ev = ev_percent(model_prob, best["american"]) if best and model_prob is not None else None
            sides.append({
                "slot": s,
                "player_name": name,
                "books": all_book_prices(books, scope),
                "best_price": best["american"] if best else None,
                "best_book": best["label"] if best else None,
                "fair_odds": fp,
                "model_prob": model_prob,
                "ev_pct": ev,
                "tier": bet_tier(ev),
            })
        evs = [(i, sd["ev_pct"]) for i, sd in enumerate(sides) if sd["ev_pct"] is not None]
        best_side = max(evs, key=lambda t: t[1])[0] if evs else None
        if best_side is not None and sides[best_side]["ev_pct"] < PLUS_EV:
            best_side = None
        out.append({
            "kind": kind,
            "kind_label": MARKET_LABELS.get(kind, kind),
            "event_name": row.get("event_name", ""),
            "tour": normalize_tour(row.get("tour")),
            "ties": ties,
            "tie_offered": bool(tie_offered),
            "sides": sides,
            "best_side": best_side,
        })
    return out


def matchups_for_kind(matchups: Sequence[Dict[str, Any]], kind: str) -> List[Dict[str, Any]]:
    return [m for m in matchups if m["kind"] == kind]


def read_csv(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))
