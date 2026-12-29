"""Betting best-bets math for the 925 Betting Odds, H2H and 3-Ball views.

Reference implementation of the odds conversions, fee-adjusted expected-value
math, best-book / exchange line shopping, closing-line value (CLV) and matchup
parsing that index.html performs in the browser. Kept dependency-free so it
can be unit tested and reused by generators. Nothing here writes data files.
"""
from __future__ import annotations

import csv
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

BEST_BET_EV = 5.0
PLUS_EV = 2.0

# Prediction markets & betting exchanges.
EXCHANGE_LABELS: Dict[str, str] = {
    "kalshi": "Kalshi",
    "polymarket": "Polymarket",
    "novig": "Novig",
}
EXCHANGES = ("kalshi", "polymarket", "novig")

# Sportsbook + exchange columns -> display names. Model/baseline columns are never books.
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
    **EXCHANGE_LABELS,
}
# Major US-legal sportsbooks. Best Bets default to line-shopping only these.
US_BOOKS = ("draftkings", "fanduel", "betmgm", "caesars", "bet365", "betrivers")
# Offshore / sharp / international books stay available under "All".
OTHER_BOOKS = tuple(b for b in BOOK_LABELS if b not in US_BOOKS and b not in EXCHANGES)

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


def is_exchange(col: Any) -> bool:
    return str(col or "").strip().lower() in EXCHANGE_LABELS


def exchange_fee_per_contract(book: Optional[str], implied_prob: Optional[float]) -> float:
    """Trading fee per $1.00 payout contract for prediction markets / exchanges.

    - Kalshi taker fee: ~0.07 * p * (1 - p) per $1 contract.
    - Polymarket CLOB sports/event markets: 0% taker fee (buy ask price used directly).
    - Novig peer-to-peer exchange: commission-free (0%).
    - Traditional sportsbooks: 0% explicit fee (vig is already in the price).
    """
    if implied_prob is None or implied_prob <= 0 or implied_prob >= 1:
        return 0.0
    b = str(book or "").strip().lower()
    if b == "kalshi":
        return 0.07 * implied_prob * (1.0 - implied_prob)
    return 0.0


def effective_decimal(price: Any, book: Optional[str] = None) -> Optional[float]:
    """Fee-adjusted decimal payout for a $1 stake (equals raw decimal for sportsbooks)."""
    dec = american_to_decimal(price)
    if dec is None:
        return None
    if not book or not is_exchange(book):
        return dec
    p = 1.0 / dec
    fee = exchange_fee_per_contract(book, p)
    if fee <= 0:
        return dec
    eff_cost = p + fee
    if eff_cost >= 1.0:
        return None
    return 1.0 / eff_cost


def ev_percent(model_prob: Optional[float], price: Any, book: Optional[str] = None) -> Optional[float]:
    """Expected value (%) of a $1 bet: (model_prob * effective_decimal - 1) * 100."""
    dec = effective_decimal(price, book)
    if model_prob is None or dec is None:
        return None
    return (model_prob * dec - 1) * 100


def clv_percent(bet_price: Any, close_price: Any, book: Optional[str] = None) -> Optional[float]:
    """Closing Line Value (%) of a flagged price vs the closing price.

    Positive CLV means the bet beat the closing implied probability.
    """
    bet_dec = effective_decimal(bet_price, book)
    close_imp = american_to_implied(close_price)
    if bet_dec is None or close_imp is None:
        return None
    return (close_imp * bet_dec - 1.0) * 100.0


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
    scope: Optional[str] = None,
) -> Optional[set]:
    """Return the set of book/exchange columns in scope, or None for all sources.

    Precedence: book > allowed_books > scope ('us' | 'exchanges' | 'all') > us_books_only.
    """
    if book:
        return {str(book).strip().lower()}
    if allowed_books is not None:
        return {str(b).strip().lower() for b in allowed_books}
    if scope is not None:
        s = str(scope).strip().lower()
        if s == "us":
            return set(US_BOOKS)
        if s == "exchanges":
            return set(EXCHANGES)
        return None
    if us_books_only:
        return set(US_BOOKS)
    return None


def _in_scope(col: str, scope: Optional[set]) -> bool:
    return scope is None or col.lower() in scope


def best_book(prices: Dict[str, Any], allowed: Optional[set] = None) -> Optional[Dict[str, Any]]:
    """Pick the highest fee-adjusted paying price from {book_column: american_price}."""
    best = None
    for col, raw in prices.items():
        if not is_book_column(col) or not _in_scope(col, allowed):
            continue
        dec = american_to_decimal(raw)
        eff = effective_decimal(raw, col)
        if dec is None or eff is None:
            continue
        if best is None or eff > best["effective_decimal"] + 1e-12:
            imp = 1.0 / dec
            fee = exchange_fee_per_contract(col, imp)
            best = {
                "book": col.lower(),
                "label": book_label(col),
                "american": parse_american(raw),
                "decimal": dec,
                "effective_decimal": eff,
                "fee_pct": round(fee * 100.0, 3),
                "is_exchange": is_exchange(col),
            }
    return best


def all_book_prices(prices: Dict[str, Any], allowed: Optional[set] = None) -> List[Dict[str, Any]]:
    out = []
    for col, raw in prices.items():
        if not is_book_column(col) or not _in_scope(col, allowed):
            continue
        dec = american_to_decimal(raw)
        eff = effective_decimal(raw, col)
        if dec is None or eff is None:
            continue
        imp = 1.0 / dec
        fee = exchange_fee_per_contract(col, imp)
        out.append({
            "book": col.lower(),
            "label": book_label(col),
            "american": parse_american(raw),
            "decimal": dec,
            "effective_decimal": eff,
            "fee_pct": round(fee * 100.0, 3),
            "is_exchange": is_exchange(col),
        })
    out.sort(key=lambda x: -x["effective_decimal"])
    return out


def name_key(name: Any) -> str:
    s = str(name or "").strip()
    if "," in s:
        last, first = s.split(",", 1)
        s = f"{first.strip()} {last.strip()}"
    s = s.translate(str.maketrans({"ø": "o", "Ø": "O", "ð": "d", "Ð": "D", "ł": "l", "Ł": "L", "ß": "ss", "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE"}))
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower()
    s = re.sub(r"[^a-z ]+", "", s.replace("-", " "))
    return " ".join(sorted(t for t in s.split() if t))


def normalize_market(m: Any) -> str:
    s = str(m or "").strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "top5": "top_5", "top10": "top_10", "top20": "top_20",
        "winner": "win", "outright": "win",
        "made_cut": "make_cut",
        "3_ball": "3_balls", "3ball": "3_balls", "3balls": "3_balls",
    }
    return aliases.get(s, s)


def fair_price_from_outright(row: Dict[str, Any]) -> Optional[float]:
    for col in ("dg_baseline", "dg_baseline_history_fit"):
        n = parse_american(row.get(col))
        if n is not None:
            return n
    return None


def _index_exchange_rows(
    exchange_rows: Sequence[Dict[str, Any]],
) -> Tuple[Dict[Tuple[str, str, str], Dict[str, Any]], Dict[Tuple[str, str], Dict[str, Any]]]:
    """Index exchange_odds.csv rows by (market, name_key, tour) and (market, name_key)."""
    by_tour: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    by_any: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for r in exchange_rows or []:
        if str(r.get("is_future") or "").strip() in ("1", "true", "True"):
            continue
        ex = str(r.get("exchange") or r.get("source") or "").strip().lower()
        if ex not in EXCHANGE_LABELS:
            continue
        market = normalize_market(r.get("market"))
        if market not in ("win", "top_5", "top_10", "top_20", "make_cut"):
            continue
        am = parse_american(r.get("american_odds"))
        if am is None:
            imp_raw = r.get("implied_prob")
            try:
                am = implied_to_american(float(imp_raw)) if imp_raw not in (None, "") else None
            except (TypeError, ValueError):
                am = None
        if am is None:
            continue
        nk = name_key(r.get("player_name"))
        if not nk:
            continue
        rt = normalize_tour(r.get("tour") or "PGA")
        rec = by_tour.setdefault((market, nk, rt), {"player_name": r.get("player_name", ""), "prices": {}})
        prev = rec["prices"].get(ex)
        if prev is None or (american_to_decimal(am) or 0) > (american_to_decimal(prev) or 0):
            rec["prices"][ex] = am
        rec_any = by_any.setdefault((market, nk), {"player_name": r.get("player_name", ""), "prices": {}})
        prev_any = rec_any["prices"].get(ex)
        if prev_any is None or (american_to_decimal(am) or 0) > (american_to_decimal(prev_any) or 0):
            rec_any["prices"][ex] = am
    return by_tour, by_any


def build_outright_board(
    betting_rows: Sequence[Dict[str, Any]],
    outright_rows: Sequence[Dict[str, Any]] = (),
    *,
    exchange_rows: Sequence[Dict[str, Any]] = (),
    us_books_only: bool = False,
    allowed_books: Optional[Iterable[str]] = None,
    book: Optional[str] = None,
    scope: Optional[str] = None,
    tour: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Merge betting_odds.csv, multi-book outright rows, and exchange_odds.csv."""
    book_scope = resolve_books(us_books_only, allowed_books, book, scope=scope)
    want_tour = normalize_tour(tour) if tour else None
    multi: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for r in outright_rows or []:
        multi[(normalize_market(r.get("market")), name_key(r.get("player_name")),
               normalize_tour(r.get("tour")))] = r
    multi_any: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for (mk, nk, _t), r in multi.items():
        multi_any.setdefault((mk, nk), r)

    ex_by_tour, ex_by_any = _index_exchange_rows(exchange_rows)

    board: List[Dict[str, Any]] = []
    seen = set()
    seen_tour = set()

    def attach_exchanges(market: str, nk: str, rt: str, prices: Dict[str, Any]) -> None:
        ex_rec = ex_by_tour.get((market, nk, rt)) or (
            ex_by_any.get((market, nk)) if rt in ("PGA", "OPP", "") else None
        )
        if ex_rec:
            for ex_col, ex_am in ex_rec["prices"].items():
                if parse_american(ex_am) is not None:
                    prices[ex_col] = ex_am

    def score(market: str, name: str, tour_code: str, prices: Dict[str, Any], fair: Optional[float]) -> Dict[str, Any]:
        best = best_book(prices, book_scope)
        model_prob = american_to_implied(fair) if fair is not None else None
        ev = (
            ev_percent(model_prob, best["american"], best["book"])
            if best and model_prob is not None
            else None
        )
        return {
            "market": market,
            "market_label": MARKET_LABELS.get(market, market),
            "player_name": name,
            "tour": tour_code,
            "books": all_book_prices(prices, book_scope),
            "best_price": best["american"] if best else None,
            "best_book": best["label"] if best else None,
            "best_book_key": best["book"] if best else None,
            "best_is_exchange": best["is_exchange"] if best else False,
            "best_fee_pct": best["fee_pct"] if best else 0.0,
            "fair_odds": fair,
            "implied_prob": (1 / best["effective_decimal"]) if best else None,
            "model_prob": model_prob,
            "ev_pct": ev,
            "tier": bet_tier(ev),
        }

    for r in betting_rows:
        market = normalize_market(r.get("market"))
        nk = name_key(r.get("player_name"))
        rt = normalize_tour(r.get("tour"))
        key = (market, nk)
        seen.add(key)
        seen_tour.add(key + (rt,))
        if want_tour and rt not in (want_tour, ""):
            continue
        prices: Dict[str, Any] = {}
        for col, val in r.items():
            if col.startswith("odds_") and is_book_column(col[5:]):
                prices[col[5:]] = val
        fair = parse_american(r.get("odds_datagolf_baseline"))
        m = multi.get(key + (rt,)) or (
            multi_any.get(key) if rt in ("PGA", "OPP", "") else None)
        if m:
            for col, val in m.items():
                if is_book_column(col) and parse_american(val) is not None:
                    prices[col] = val
            if fair is None:
                fair = fair_price_from_outright(m)
        attach_exchanges(market, nk, rt, prices)
        board.append(score(market, r.get("player_name", ""), rt, prices, fair))

    for (market, nk, mtour), m in multi.items():
        if (market, nk, mtour) in seen_tour:
            continue
        if mtour in ("PGA", "OPP", "") and (market, nk) in seen:
            continue
        if want_tour and mtour not in (want_tour, ""):
            continue
        seen.add((market, nk))
        seen_tour.add((market, nk, mtour))
        prices = {c: v for c, v in m.items() if is_book_column(c)}
        attach_exchanges(market, nk, mtour, prices)
        board.append(score(market, m.get("player_name", ""), mtour, prices,
                           fair_price_from_outright(m)))

    for (market, nk, etour), ex_rec in ex_by_tour.items():
        if (market, nk, etour) in seen_tour:
            continue
        if etour in ("PGA", "OPP", "") and (market, nk) in seen:
            continue
        if want_tour and etour not in (want_tour, ""):
            continue
        board.append(score(market, ex_rec["player_name"], etour, dict(ex_rec["prices"]), None))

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
    exchange_rows: Sequence[Dict[str, Any]] = (),
    us_books_only: bool = False,
    allowed_books: Optional[Iterable[str]] = None,
    book: Optional[str] = None,
    scope: Optional[str] = None,
    tour: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Turn dg_matchups.csv (+ optional exchange_matchups.csv) rows into scored records."""
    book_scope = resolve_books(us_books_only, allowed_books, book, scope=scope)
    want_tour = normalize_tour(tour) if tour else None

    ex_pairs: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
    for er in exchange_rows or []:
        p1 = name_key(er.get("p1_player_name"))
        p2 = name_key(er.get("p2_player_name"))
        if not p1 or not p2:
            continue
        k = matchup_market_kind(er.get("market"), er)
        pair = (k, min(p1, p2), max(p1, p2))
        ex_pairs.setdefault(pair, []).append(er)

    merged_rows: List[Dict[str, Any]] = []
    used_pairs = set()
    for row in rows or []:
        r = dict(row)
        k = matchup_market_kind(r.get("market"), r)
        p1 = name_key(r.get("p1_player_name"))
        p2 = name_key(r.get("p2_player_name"))
        if k != "3_balls" and p1 and p2:
            pair = (k, min(p1, p2), max(p1, p2))
            if pair in ex_pairs:
                used_pairs.add(pair)
                for er in ex_pairs[pair]:
                    ep1 = name_key(er.get("p1_player_name"))
                    same_order = ep1 == p1
                    for ex_col in EXCHANGES:
                        v1 = er.get(f"{ex_col}_p1" if same_order else f"{ex_col}_p2")
                        v2 = er.get(f"{ex_col}_p2" if same_order else f"{ex_col}_p1")
                        if parse_american(v1) is not None:
                            r[f"{ex_col}_p1"] = v1
                        if parse_american(v2) is not None:
                            r[f"{ex_col}_p2"] = v2
        merged_rows.append(r)

    for pair, ers in ex_pairs.items():
        if pair in used_pairs:
            continue
        merged_rows.extend(ers)

    out: List[Dict[str, Any]] = []
    for row in merged_rows:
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
            best = best_book(books, book_scope)
            model_prob = (ip / total) if (complete and ip is not None) else None
            ev = (
                ev_percent(model_prob, best["american"], best["book"])
                if best and model_prob is not None
                else None
            )
            sides.append({
                "slot": s,
                "player_name": name,
                "books": all_book_prices(books, book_scope),
                "best_price": best["american"] if best else None,
                "best_book": best["label"] if best else None,
                "best_book_key": best["book"] if best else None,
                "best_is_exchange": best["is_exchange"] if best else False,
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
