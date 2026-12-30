#!/usr/bin/env python3
"""Generate data/one_and_done.json for the NineToFive Fantasy Golf Hub One and Done tab.

Combines:
- 925 skill ratings & rankings (data/dg_rankings.csv, data/dg_skill_ratings.csv)
- Remaining PGA Tour schedule (data/dg_schedule.csv, fallback data/pre_tournament_preview.csv)
- Pre-tournament probabilities when available (data/dg_pre_tournament.csv)
- Course fit, course history, and likely-field scores (data/upcoming_event_previews.json,
  data/majors_previews.json)
- Best Ball projected event schedule (925Sports/pga-best-ball data/projections.json)

Outputs a compact, lazy-loaded data/one_and_done.json (< 500 KB) powering:
- This Week best picks with finish probabilities, Expected Earnings, and Use Now / Save tags
- Future value & likelihood of wanting to use a golfer again later
- Exact Hungarian optimal Season Planner path
- Golfer drill-down projected schedule
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import unicodedata
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import generate_event_previews as gep  # noqa: E402
import variance_model as vm  # noqa: E402

BEST_BALL_RAW_URL = (
    "https://raw.githubusercontent.com/925Sports/pga-best-ball/main/data/projections.json"
)

# Documented PGA Tour event purses (USD, 2026-2027 season reference).
# Unknown events fall back to TIER_DEFAULT_PURSE.
EVENT_PURSES: dict[str, int] = {
    "the players championship": 25_000_000,
    "players championship": 25_000_000,
    "u s open": 21_500_000,
    "us open": 21_500_000,
    "masters tournament": 21_000_000,
    "the masters": 21_000_000,
    "pga championship": 19_000_000,
    "the open championship": 17_000_000,
    "the open": 17_000_000,
    # Signature Events ($20M)
    "at t pebble beach pro am": 20_000_000,
    "the genesis invitational": 20_000_000,
    "genesis invitational": 20_000_000,
    "cadillac championship": 20_000_000,
    "arnold palmer invitational": 20_000_000,
    "rbc heritage": 20_000_000,
    "truist championship": 20_000_000,
    "the memorial tournament": 20_000_000,
    "memorial tournament": 20_000_000,
    "travelers championship": 20_000_000,
    # FedEx Cup Playoffs ($20M)
    "fedex st jude championship": 20_000_000,
    "bmw championship": 20_000_000,
    # Full-field PGA Tour events
    "sony open in hawaii": 9_100_000,
    "the american express": 9_200_000,
    "the sentry": 9_600_000,
    "farmers insurance open": 9_600_000,
    "wm phoenix open": 9_600_000,
    "cognizant classic": 9_600_000,
    "cognizant classic in the palm beaches": 9_600_000,
    "texas children s houston open": 9_900_000,
    "valero texas open": 9_800_000,
    "zurich classic of new orleans": 9_500_000,
    "the cj cup byron nelson": 10_300_000,
    "valspar championship": 9_100_000,
    "charles schwab challenge": 9_900_000,
    "rbc canadian open": 9_800_000,
    "john deere classic": 8_800_000,
    "genesis scottish open": 9_000_000,
    "3m open": 8_800_000,
    "sompo championship": 8_500_000,
    "go by raymond james": 8_500_000,
    "wyndham championship": 8_500_000,
    # Opposite-field events
    "puerto rico open": 4_000_000,
    "oneflight myrtle beach classic": 4_000_000,
    "myrtle beach classic": 4_000_000,
    "isco championship": 4_000_000,
    "corales puntacana championship": 4_000_000,
}

TIER_DEFAULT_PURSE: dict[str, int] = {
    "major": 20_000_000,
    "players": 25_000_000,
    "signature": 20_000_000,
    "playoff": 20_000_000,
    "full": 9_400_000,
    "team": 9_500_000,
    "opposite": 4_000_000,
}

TIER_WINNER_PTS: dict[str, int] = {
    "playoff": 2000,
    "major": 750,
    "players": 750,
    "signature": 700,
    "full": 500,
    "team": 400,
    "opposite": 300,
}

# Standard PGA Tour payout shares by finish bucket (sum normalized to 100% of purse)
PAYOUT_WIN = 0.1800
PAYOUT_2_5_AVG = 0.0670   # (10.9% + 6.9% + 4.9% + 4.1%) / 4
PAYOUT_6_10_AVG = 0.0286  # avg of 6th-10th
PAYOUT_11_20_AVG = 0.0156 # avg of 11th-20th

# FedEx Cup points shares by finish bucket (fraction of winner's points)
PTS_WIN = 1.000
PTS_2_5_AVG = 0.405
PTS_6_10_AVG = 0.182
PTS_11_20_AVG = 0.107
PTS_TAIL_AVG = 0.032

SIGNATURE_KEYS = {
    "at t pebble beach pro am",
    "the genesis invitational",
    "genesis invitational",
    "cadillac championship",
    "arnold palmer invitational",
    "rbc heritage",
    "truist championship",
    "the memorial tournament",
    "memorial tournament",
    "travelers championship",
}

PLAYER_HOSTED_CUT_SIGNATURES = {
    "the genesis invitational",
    "genesis invitational",
    "arnold palmer invitational",
    "the memorial tournament",
    "memorial tournament",
}

OPPOSITE_KEYS = {
    "puerto rico open",
    "oneflight myrtle beach classic",
    "myrtle beach classic",
    "isco championship",
    "corales puntacana championship",
}

TEAM_KEYS = {
    "zurich classic of new orleans",
}

PLAYOFF_KEYS = {
    "fedex st jude championship",
    "bmw championship",
}

# Alias map so Best Ball event names match PGA Tour schedule names reliably
EVENT_ALIASES: dict[str, str] = {
    "the masters": "masters tournament",
    "masters": "masters tournament",
    "the open": "the open championship",
    "open championship": "the open championship",
    "cognizant classic": "cognizant classic in the palm beaches",
    "the players championship": "the players championship",
    "players championship": "the players championship",
    "the memorial tournament": "the memorial tournament",
    "memorial tournament": "the memorial tournament",
    "genesis invitational": "the genesis invitational",
    "farmers insurance open": "the sentry",
    "wyndham championship": "go by raymond james",
}

SHORT_NAME_MAP: dict[str, str] = {
    "the american express": "AmEx",
    "the sentry": "The Sentry",
    "at t pebble beach pro am": "Pebble Beach",
    "wm phoenix open": "WM Phoenix",
    "the genesis invitational": "Genesis",
    "cognizant classic": "Cognizant",
    "cognizant classic in the palm beaches": "Cognizant",
    "cadillac championship": "Cadillac",
    "the players championship": "THE PLAYERS",
    "arnold palmer invitational": "API (Bay Hill)",
    "texas children s houston open": "Houston Open",
    "valero texas open": "Valero Texas",
    "masters tournament": "The Masters",
    "rbc heritage": "RBC Heritage",
    "zurich classic of new orleans": "Zurich Classic",
    "the cj cup byron nelson": "Byron Nelson",
    "valspar championship": "Valspar",
    "truist championship": "Truist",
    "oneflight myrtle beach classic": "Myrtle Beach",
    "pga championship": "PGA Champ",
    "charles schwab challenge": "Charles Schwab",
    "the memorial tournament": "Memorial",
    "rbc canadian open": "Canadian Open",
    "u s open": "U.S. Open",
    "travelers championship": "Travelers",
    "john deere classic": "John Deere",
    "genesis scottish open": "Scottish Open",
    "isco championship": "ISCO Champ",
    "the open championship": "The Open",
    "corales puntacana championship": "Corales",
    "3m open": "3M Open",
    "sompo championship": "Sompo",
    "go by raymond james": "Wyndham / Sedgefield",
    "fedex st jude championship": "FedEx St. Jude",
    "bmw championship": "BMW Champ",
}


def norm_key(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s or ""))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()
    return s


def canonical_event_key(name: str) -> str:
    k = norm_key(name)
    # Strip trailing sponsor clauses like "presented by ..."
    k = re.sub(r"\s+presented by.*$", "", k).strip()
    return EVENT_ALIASES.get(k, k)


def player_name_key(name: str) -> str:
    """Normalize 'Last, First' or 'First Last' into lowercase alphanumeric 'firstlast'."""
    s = unicodedata.normalize("NFKD", str(name or ""))
    s = "".join(c for c in s if not unicodedata.combining(c))
    if "," in s:
        parts = [p.strip() for p in s.split(",", 1)]
        s = f"{parts[1]} {parts[0]}"
    return re.sub(r"[^a-z0-9]", "", s.lower())


def display_player_name(name: str) -> str:
    s = str(name or "").strip()
    if "," in s:
        parts = [p.strip() for p in s.split(",", 1)]
        return f"{parts[1]} {parts[0]}".strip()
    return s


def short_event_name(name: str) -> str:
    k = canonical_event_key(name)
    if k in SHORT_NAME_MAP:
        return SHORT_NAME_MAP[k]
    cleaned = re.sub(r"^(THE|The)\s+", "", str(name or "").strip())
    return cleaned[:22]


def classify_oad_event(name: str) -> tuple[str, int, int, int, str, int]:
    """Return (tier, purse, winner_pts, default_field_size, cut_rule, cut_size)."""
    k = canonical_event_key(name)
    if k in ("masters tournament", "pga championship", "u s open", "the open championship"):
        purse = EVENT_PURSES.get(k, TIER_DEFAULT_PURSE["major"])
        if k == "masters tournament":
            return "major", purse, TIER_WINNER_PTS["major"], 90, "Top 50 & ties", 53
        if k == "u s open":
            return "major", purse, TIER_WINNER_PTS["major"], 156, "Top 60 & ties", 63
        return "major", purse, TIER_WINNER_PTS["major"], 156, "Top 70 & ties", 73
    if k in ("the players championship", "players championship"):
        return "players", EVENT_PURSES.get(k, 25_000_000), TIER_WINNER_PTS["players"], 120, "Top 65 & ties", 68
    if k in PLAYOFF_KEYS:
        fsize = 70 if "st jude" in k else 50
        return "playoff", EVENT_PURSES.get(k, 20_000_000), TIER_WINNER_PTS["playoff"], fsize, "No cut", fsize
    if k in SIGNATURE_KEYS:
        fsize = 80 if "pebble" in k else 72
        if k in PLAYER_HOSTED_CUT_SIGNATURES:
            return "signature", EVENT_PURSES.get(k, 20_000_000), TIER_WINNER_PTS["signature"], fsize, "Top 50 & ties", 53
        return "signature", EVENT_PURSES.get(k, 20_000_000), TIER_WINNER_PTS["signature"], fsize, "No cut", fsize
    if k in TEAM_KEYS:
        return "team", EVENT_PURSES.get(k, 9_500_000), TIER_WINNER_PTS["team"], 160, "Top 33 teams & ties", 68
    if k in OPPOSITE_KEYS:
        return "opposite", EVENT_PURSES.get(k, 4_000_000), TIER_WINNER_PTS["opposite"], 132, "Top 65 & ties", 68
    purse = EVENT_PURSES.get(k, TIER_DEFAULT_PURSE["full"])
    return "full", purse, TIER_WINNER_PTS["full"], 144, "Top 65 & ties", 68


def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def expected_earnings(
    win: float,
    top5: float,
    top10: float,
    top20: float,
    make_cut: float,
    purse: float,
    cut_size: int,
) -> float:
    """Compute expected prize money from finish-position probabilities and standard PGA Tour payout table."""
    p_win = max(0.0, min(1.0, win))
    p_2_5 = max(0.0, min(1.0, top5) - p_win)
    p_6_10 = max(0.0, min(1.0, top10) - max(p_win, min(1.0, top5)))
    p_11_20 = max(0.0, min(1.0, top20) - max(min(1.0, top10), min(1.0, top5)))
    p_tail = max(0.0, min(1.0, make_cut) - max(min(1.0, top20), min(1.0, top10)))

    top20_total = PAYOUT_WIN + 4 * PAYOUT_2_5_AVG + 5 * PAYOUT_6_10_AVG + 10 * PAYOUT_11_20_AVG
    tail_slots = max(1, cut_size - 20)
    tail_share = max(0.001, (1.0 - top20_total) / tail_slots)

    ev_share = (
        p_win * PAYOUT_WIN
        + p_2_5 * PAYOUT_2_5_AVG
        + p_6_10 * PAYOUT_6_10_AVG
        + p_11_20 * PAYOUT_11_20_AVG
        + p_tail * tail_share
    )
    return ev_share * purse


def expected_points(
    win: float,
    top5: float,
    top10: float,
    top20: float,
    make_cut: float,
    winner_pts: float,
) -> float:
    p_win = max(0.0, min(1.0, win))
    p_2_5 = max(0.0, min(1.0, top5) - p_win)
    p_6_10 = max(0.0, min(1.0, top10) - max(p_win, min(1.0, top5)))
    p_11_20 = max(0.0, min(1.0, top20) - max(min(1.0, top10), min(1.0, top5)))
    p_tail = max(0.0, min(1.0, make_cut) - max(min(1.0, top20), min(1.0, top10)))

    return winner_pts * (
        p_win * PTS_WIN
        + p_2_5 * PTS_2_5_AVG
        + p_6_10 * PTS_6_10_AVG
        + p_11_20 * PTS_11_20_AVG
        + p_tail * PTS_TAIL_AVG
    )


def calibrate_event_probs_and_thresholds(
    mus: list[float],
    play_probs: list[float],
    field_size: int,
    cut_size: int,
    no_cut: bool,
    var_mults: list[float] | None = None,
) -> tuple[list[tuple[float, float, float, float, float]], dict[str, float]]:
    """Calibrate (win, top5, top10, top20, make_cut) probabilities with golfer-specific SDs.

    Uses Gaussian threshold bisection so that play-probability-weighted sums match
    target finish counts (1, 5, 10, 20, cut_size) while preserving strict monotonicity:
    win <= top5 <= top10 <= top20 <= make_cut <= 1.0.
    Higher variance_mult widens a golfer's outcome distribution (fatter tails, lower make-cut
    certainty for favorites, higher longshot upside).
    """
    n = len(mus)
    sigma_win = 1.65  # 4-round + field-max variance
    sigma_4rd = 1.42  # 4-round SG/rd std (~5.7 strokes / 4)
    sigma_2rd = 1.95  # 2-round cut SG/rd std (~3.9 strokes / 2)
    if n == 0:
        return [], {
            "t_win": 0.0, "t_5": 0.0, "t_10": 0.0, "t_20": 0.0, "t_cut": -99.0,
            "sigma_win": sigma_win, "sigma_4rd": sigma_4rd, "sigma_2rd": sigma_2rd,
        }

    vms = [max(0.5, float(v)) for v in var_mults] if var_mults is not None else [1.0] * n
    modeled_field = sum(play_probs)
    tail_n = max(0.0, float(field_size) - modeled_field)
    sorted_mus = sorted(mus)
    tail_mu = (sorted_mus[max(0, int(0.15 * n))] - 0.35) if n else -0.5

    def solve_threshold(target: float, sigma: float) -> float:
        lo, hi = -8.0, 10.0
        for _ in range(28):
            mid = 0.5 * (lo + hi)
            s = sum(
                p * norm_cdf((m - mid) / (sigma * v))
                for m, p, v in zip(mus, play_probs, vms)
            )
            if tail_n > 0:
                s += tail_n * norm_cdf((tail_mu - mid) / sigma)
            if s > target:
                lo = mid
            else:
                hi = mid
        return 0.5 * (lo + hi)

    t_win = solve_threshold(1.0, sigma_win)
    t_5 = solve_threshold(min(5.0, float(field_size)), sigma_4rd)
    t_10 = solve_threshold(min(10.0, float(field_size)), sigma_4rd)
    t_20 = solve_threshold(min(20.0, float(field_size)), sigma_4rd)
    t_cut = solve_threshold(min(float(cut_size), float(field_size)), sigma_2rd) if not no_cut else -99.0

    out: list[tuple[float, float, float, float, float]] = []
    for m, v in zip(mus, vms):
        w = norm_cdf((m - t_win) / (sigma_win * v))
        t5 = max(w, norm_cdf((m - t_5) / (sigma_4rd * v)))
        t10 = max(t5, norm_cdf((m - t_10) / (sigma_4rd * v)))
        t20 = max(t10, norm_cdf((m - t_20) / (sigma_4rd * v)))
        mc = 1.0 if no_cut else max(t20, norm_cdf((m - t_cut) / (sigma_2rd * v)))
        out.append((
            min(0.99, max(0.0, w)),
            min(0.995, max(0.0, t5)),
            min(0.998, max(0.0, t10)),
            min(0.999, max(0.0, t20)),
            min(1.0, max(0.0, mc)),
        ))
    thresholds = {
        "t_win": t_win,
        "t_5": t_5,
        "t_10": t_10,
        "t_20": t_20,
        "t_cut": t_cut,
        "sigma_win": sigma_win,
        "sigma_4rd": sigma_4rd,
        "sigma_2rd": sigma_2rd,
    }
    return out, thresholds


def calibrate_event_probs(
    mus: list[float],
    play_probs: list[float],
    field_size: int,
    cut_size: int,
    no_cut: bool,
    var_mults: list[float] | None = None,
) -> list[tuple[float, float, float, float, float]]:
    """Backwards-compatible wrapper returning calibrated finish probabilities."""
    probs, _ = calibrate_event_probs_and_thresholds(
        mus=mus,
        play_probs=play_probs,
        field_size=field_size,
        cut_size=cut_size,
        no_cut=no_cut,
        var_mults=var_mults,
    )
    return probs


def solve_linear_assignment_max(score_matrix: list[list[float]]) -> list[tuple[int, int]]:
    """Exact Hungarian algorithm maximizing sum(score_matrix[row][col]) with <=1 col per row and <=1 row per col.

    score_matrix has E rows (events) and G columns (golfers), with E <= G.
    Returns list of (event_idx, golfer_idx) pairs sorted by event_idx.
    """
    n_rows = len(score_matrix)
    if n_rows == 0:
        return []
    n_cols = len(score_matrix[0])
    if n_cols == 0:
        return []

    transposed = False
    if n_rows > n_cols:
        # Transpose so rows <= cols
        score_matrix = [[score_matrix[r][c] for r in range(n_rows)] for c in range(n_cols)]
        n_rows, n_cols = n_cols, n_rows
        transposed = True

    max_val = max((v for row in score_matrix for v in row), default=0.0)
    # Convert maximization to non-negative minimization
    cost = [[max_val - score_matrix[i][j] for j in range(n_cols)] for i in range(n_rows)]

    # Standard O(n_rows^2 * n_cols) Hungarian (1-indexed)
    u = [0.0] * (n_rows + 1)
    v = [0.0] * (n_cols + 1)
    p = [0] * (n_cols + 1)
    way = [0] * (n_cols + 1)

    for i in range(1, n_rows + 1):
        p[0] = i
        j0 = 0
        minv = [float("inf")] * (n_cols + 1)
        used = [False] * (n_cols + 1)
        while True:
            used[j0] = True
            i0 = p[j0]
            delta = float("inf")
            j1 = 0
            row_cost = cost[i0 - 1]
            ui0 = u[i0]
            for j in range(1, n_cols + 1):
                if not used[j]:
                    cur = row_cost[j - 1] - ui0 - v[j]
                    if cur < minv[j]:
                        minv[j] = cur
                        way[j] = j0
                    if minv[j] < delta:
                        delta = minv[j]
                        j1 = j
            for j in range(n_cols + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break

    pairs: list[tuple[int, int]] = []
    for j in range(1, n_cols + 1):
        if p[j] > 0:
            r, c = p[j] - 1, j - 1
            if transposed:
                pairs.append((c, r))
            else:
                pairs.append((r, c))
    pairs.sort(key=lambda x: x[0])
    return pairs


def load_best_ball(url: str | None, file_path: Path | None) -> tuple[dict[str, Any] | None, str]:
    """Load Best Ball projections.json from local file or remote raw URL."""
    if file_path and file_path.exists():
        try:
            return json.loads(file_path.read_text(encoding="utf-8")), f"file:{file_path.name}"
        except Exception:
            pass
    if url:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "925Sports-OAD-Builder/1.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data, "remote:pga-best-ball"
        except Exception:
            pass
    return None, "unavailable"


def load_preview_maps(data_dir: Path) -> dict[str, dict[str, Any]]:
    """Load upcoming_event_previews.json and majors_previews.json keyed by canonical event key."""
    out: dict[str, dict[str, Any]] = {}
    for fname, list_key in (
        ("upcoming_event_previews.json", "events"),
        ("majors_previews.json", "majors"),
    ):
        p = data_dir / fname
        if not p.exists():
            continue
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        for ev in raw.get(list_key, []):
            k = canonical_event_key(ev.get("event_name", ""))
            if k:
                out[k] = ev
    return out


def _known_pga_keys(data_dir: Path) -> set[str]:
    """Return canonical event keys strictly belonging to the PGA Tour."""
    keys = set(EVENT_PURSES.keys()) | set(EVENT_ALIASES.values()) | set(SHORT_NAME_MAP.keys())
    sch = gep.read_csv(data_dir / "dg_schedule.csv")
    if not sch.empty and "tour" in sch.columns:
        pga_rows = sch[sch["tour"].astype(str).str.lower().str.strip() == "pga"]
        for name in pga_rows["event_name"].dropna():
            keys.add(canonical_event_key(str(name)))
    return keys


def build_remaining_schedule(data_dir: Path, today: date) -> tuple[list[dict[str, Any]], str]:
    """Build remaining PGA Tour season schedule, appending FedEx Playoffs if absent in off-season."""
    raw_events, src = gep.schedule_events(data_dir, today)
    pga_keys = _known_pga_keys(data_dir)
    events: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    for ev in raw_events:
        name = str(ev.get("event_name") or "").strip()
        if not name or "TBD" in name.upper():
            continue
        ck = canonical_event_key(name)
        if ck in seen_keys:
            continue
        # Strictly keep PGA Tour events (exclude Korn Ferry & DP World Tour events from preview sheet)
        if ck not in pga_keys:
            continue
        seen_keys.add(ck)

        tier, purse, winner_pts, default_field, cut_rule, cut_size = classify_oad_event(name)
        events.append({
            "id": re.sub(r"[^a-z0-9]+", "-", ck).strip("-"),
            "name": name,
            "short_name": short_event_name(name),
            "canonical_key": ck,
            "start_date": ev.get("start_date", ""),
            "end_date": ev.get("end_date", ""),
            "season": int(ev.get("season") or today.year),
            "course": str(ev.get("course") or "").strip(),
            "location": str(ev.get("location") or "").strip(),
            "tier": tier,
            "purse": purse,
            "winner_pts": winner_pts,
            "field_size": default_field,
            "cut_rule": cut_rule,
            "cut_size": cut_size,
            "is_major": tier == "major",
            "is_opposite": tier == "opposite",
            "is_team": tier == "team",
            "field_status": "projected",
            "key_stats": [],
        })

    # If regular season ends in August and FedEx Cup Playoffs aren't listed yet, append them
    if events and "fedex st jude championship" not in seen_keys:
        season_yr = events[0]["season"]
        last_dt = date.fromisoformat(events[-1]["start_date"]) if events[-1]["start_date"] else date(season_yr, 8, 5)
        if last_dt.month <= 8 and last_dt >= today:
            st_jude_start = last_dt + timedelta(days=7)
            bmw_start = st_jude_start + timedelta(days=7)
            for pname, pcourse, ploc, pdt, pfsize in (
                ("FedEx St. Jude Championship", "TPC Southwind", "Memphis, TN", st_jude_start, 70),
                ("BMW Championship", "Playoff Venue", "USA", bmw_start, 50),
            ):
                pck = canonical_event_key(pname)
                events.append({
                    "id": re.sub(r"[^a-z0-9]+", "-", pck).strip("-"),
                    "name": pname,
                    "short_name": short_event_name(pname),
                    "canonical_key": pck,
                    "start_date": pdt.isoformat(),
                    "end_date": (pdt + timedelta(days=3)).isoformat(),
                    "season": season_yr,
                    "course": pcourse,
                    "location": ploc,
                    "tier": "playoff",
                    "purse": EVENT_PURSES[pck],
                    "winner_pts": TIER_WINNER_PTS["playoff"],
                    "field_size": pfsize,
                    "cut_rule": "No cut",
                    "cut_size": pfsize,
                    "is_major": False,
                    "is_opposite": False,
                    "is_team": False,
                    "field_status": "projected",
                    "key_stats": [],
                })

    events.sort(key=lambda e: (e["start_date"], 1 if e["is_opposite"] else 0))
    return events, src


def load_golfer_pool(
    data_dir: Path,
    bb_data: dict[str, Any] | None,
    max_golfers: int = 150,
) -> list[dict[str, Any]]:
    """Build top PGA Tour golfer pool with 925 skill ratings, rankings, and Best Ball links."""
    ranks_df = gep.read_csv(data_dir / "dg_rankings.csv")
    skill_df = gep.read_csv(data_dir / "dg_skill_ratings.csv")

    skill_by_id: dict[int, dict[str, float]] = {}
    skill_by_key: dict[str, dict[str, float]] = {}
    if not skill_df.empty:
        for _, r in skill_df.iterrows():
            entry = {
                "sg_total": float(gep.num(r.get("sg_total")) or 0.0),
                "sg_ott": float(gep.num(r.get("sg_ott")) or 0.0),
                "sg_app": float(gep.num(r.get("sg_app")) or 0.0),
                "sg_arg": float(gep.num(r.get("sg_arg")) or 0.0),
                "sg_putt": float(gep.num(r.get("sg_putt")) or 0.0),
            }
            dg_id = gep.num(r.get("dg_id"))
            if dg_id is not None:
                skill_by_id[int(dg_id)] = entry
            pk = player_name_key(r.get("player_name", ""))
            if pk:
                skill_by_key[pk] = entry

    bb_by_id: dict[int, dict[str, Any]] = {}
    bb_by_key: dict[str, dict[str, Any]] = {}
    if bb_data and isinstance(bb_data.get("players"), list):
        for p in bb_data["players"]:
            dg = p.get("dg")
            if dg is not None:
                try:
                    bb_by_id[int(dg)] = p
                except (TypeError, ValueError):
                    pass
            pk = p.get("key") or player_name_key(p.get("name", ""))
            if pk:
                bb_by_key[pk] = p

    pool: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    if not ranks_df.empty:
        # Prioritize PGA Tour players & players in Best Ball pool
        ranks_df = ranks_df.copy()
        ranks_df["_rk"] = ranks_df["datagolf_rank"].apply(lambda x: gep.num(x) or 9999)
        ranks_df = ranks_df.sort_values("_rk")

        for _, r in ranks_df.iterrows():
            tour = str(r.get("primary_tour") or "").upper()
            dg_id_val = gep.num(r.get("dg_id"))
            dg_id = int(dg_id_val) if dg_id_val is not None else None
            raw_name = str(r.get("player_name") or "").strip()
            if not raw_name:
                continue
            pk = player_name_key(raw_name)
            if pk in seen_keys:
                continue

            bb_p = (bb_by_id.get(dg_id) if dg_id is not None else None) or bb_by_key.get(pk)
            rk = int(gep.num(r.get("datagolf_rank")) or 999)
            # Keep PGA primary tour, Best Ball pool players, or top-30 world players (majors/open)
            if tour != "PGA" and bb_p is None and rk > 30:
                continue

            seen_keys.add(pk)
            sk = (skill_by_id.get(dg_id) if dg_id is not None else None) or skill_by_key.get(pk) or {}
            sg_est = gep.num(r.get("dg_skill_estimate"))
            sg_tot = sk.get("sg_total", sg_est if sg_est is not None else 0.0)
            owgr_val = gep.num(r.get("owgr_rank"))

            pool.append({
                "dg_id": dg_id,
                "key": pk,
                "name": display_player_name(raw_name),
                "raw_name": raw_name,
                "rank": rk,
                "owgr": int(owgr_val) if owgr_val is not None else None,
                "sg_total": round(float(sg_tot), 3),
                "sg_ott": round(float(sk.get("sg_ott", 0.0)), 3),
                "sg_app": round(float(sk.get("sg_app", 0.0)), 3),
                "sg_arg": round(float(sk.get("sg_arg", 0.0)), 3),
                "sg_putt": round(float(sk.get("sg_putt", 0.0)), 3),
                "tier": (bb_p.get("tier") if bb_p else None) or ("T1" if rk <= 15 else "T2" if rk <= 50 else "T3" if rk <= 100 else "T4"),
                "country": str(r.get("country") or ""),
                "primary_tour": tour,
                "_bb": bb_p,
            })
            if len(pool) >= max_golfers:
                break

    return pool


def format_history_note(ch: dict[str, Any] | None, bb_hist: str | None) -> str:
    if ch and ch.get("starts"):
        starts = int(ch["starts"])
        parts = [f"{starts} st"]
        if ch.get("best_finish") is not None:
            bf = int(ch["best_finish"])
            parts.append("Win" if bf == 1 else f"Best T{bf}" if bf <= 10 else f"Best {bf}")
        if ch.get("avg_finish") is not None:
            parts.append(f"Avg {float(ch['avg_finish']):.1f}")
        if ch.get("avg_sg_total") is not None:
            sg = float(ch["avg_sg_total"])
            parts.append(f"{sg:+.2f} SG")
        return " · ".join(parts)
    if bb_hist:
        return str(bb_hist).strip()
    return "No course history"


def build_one_and_done(
    data_dir: Path,
    today: date | None = None,
    best_ball_url: str | None = BEST_BALL_RAW_URL,
    best_ball_file: Path | None = None,
    max_golfers: int = 150,
) -> dict[str, Any]:
    today = today or date.today()
    bb_data, bb_source = load_best_ball(best_ball_url, best_ball_file)
    events, sched_source = build_remaining_schedule(data_dir, today)
    previews = load_preview_maps(data_dir)
    golfers = load_golfer_pool(data_dir, bb_data, max_golfers=max_golfers)

    # Map Best Ball event indices by canonical event key
    bb_event_idx: dict[str, int] = {}
    if bb_data and isinstance(bb_data.get("events"), list):
        for idx, ev_name in enumerate(bb_data["events"]):
            bb_event_idx[canonical_event_key(ev_name)] = idx

    # Check if dg_pre_tournament.csv matches the current/next event
    pre_probs_by_key: dict[str, dict[str, float]] = {}
    if events:
        first_ev = events[0]
        raw_pre = gep.pre_tournament_probs(data_dir, {"event_name": first_ev["name"]})
        if raw_pre:
            # Map dg_id -> probs
            for g in golfers:
                if g["dg_id"] is not None and g["dg_id"] in raw_pre:
                    pre_probs_by_key[g["key"]] = raw_pre[g["dg_id"]]

    # Check confirmed field for first event
    confirmed_ids: set[int] = set()
    if events:
        fstatus, fids, _ = gep.field_for_event(data_dir, {"event_name": events[0]["name"]})
        if fstatus == "confirmed" and fids:
            confirmed_ids = set(fids)
            events[0]["field_status"] = "confirmed"
            events[0]["field_size"] = len(fids)

    n_events = len(events)
    n_golfers = len(golfers)

    # Load recent golfer activity & personal volatility from season logs
    act_by_id, act_by_key = vm.load_golfer_recent_activity(data_dir, as_of=today)

    # Per-golfer matrices across all events
    p_mat: list[list[float]] = [[0.0] * n_events for _ in range(n_golfers)]
    base_mu_mat: list[list[float]] = [[0.0] * n_events for _ in range(n_golfers)]
    ev_mat: list[list[float]] = [[0.0] * n_events for _ in range(n_golfers)]
    pts_mat: list[list[float]] = [[0.0] * n_events for _ in range(n_golfers)]
    floor_ev_mat: list[list[float]] = [[0.0] * n_events for _ in range(n_golfers)]
    ceil_ev_mat: list[list[float]] = [[0.0] * n_events for _ in range(n_golfers)]
    floor_pts_mat: list[list[float]] = [[0.0] * n_events for _ in range(n_golfers)]
    ceil_pts_mat: list[list[float]] = [[0.0] * n_events for _ in range(n_golfers)]
    win_mat: list[list[float]] = [[0.0] * n_events for _ in range(n_golfers)]
    top5_mat: list[list[float]] = [[0.0] * n_events for _ in range(n_golfers)]
    top10_mat: list[list[float]] = [[0.0] * n_events for _ in range(n_golfers)]
    top20_mat: list[list[float]] = [[0.0] * n_events for _ in range(n_golfers)]
    cut_mat: list[list[float]] = [[0.0] * n_events for _ in range(n_golfers)]

    # Store current-event rich details per golfer
    current_details: list[dict[str, Any]] = [{} for _ in range(n_golfers)]

    for ei, ev in enumerate(events):
        ck = ev["canonical_key"]
        pv = previews.get(ck)
        if pv:
            ev["key_stats"] = (pv.get("key_stats") or [])[:4]
            if pv.get("projected_field_size") and ev["field_status"] != "confirmed":
                pfs = int(pv["projected_field_size"])
                if not (ev["tier"] == "full" and pfs < 100):
                    ev["field_size"] = pfs
            if not ev["course"] and pv.get("course"):
                ev["course"] = str(pv["course"])
            if not ev["location"] and pv.get("location"):
                ev["location"] = str(pv["location"])

        pv_golfers: dict[str, dict[str, Any]] = {}
        if pv and isinstance(pv.get("golfers"), list):
            for pg in pv["golfers"]:
                pv_golfers[player_name_key(pg.get("name", ""))] = pg

        bb_idx = bb_event_idx.get(ck)
        mus: list[float] = []
        p_probs: list[float] = []

        for gi, g in enumerate(golfers):
            pg = pv_golfers.get(g["key"])
            bb_p_obj = g["_bb"]

            p_bb: float | None = None
            bb_basis = ""
            bb_hist = ""
            if bb_p_obj is not None and bb_idx is not None:
                p_arr = bb_p_obj.get("p") or []
                if bb_idx < len(p_arr) and p_arr[bb_idx] is not None:
                    p_bb = float(p_arr[bb_idx])
                b_arr = bb_p_obj.get("b") or []
                if bb_idx < len(b_arr) and b_arr[bb_idx]:
                    bb_basis = str(b_arr[bb_idx])
                h_arr = bb_p_obj.get("h") or []
                if bb_idx < len(h_arr) and h_arr[bb_idx]:
                    bb_hist = str(h_arr[bb_idx])

            p_lf: float | None = None
            lf_reason = ""
            if pg and pg.get("field_likelihood") is not None:
                p_lf = max(0.0, min(1.0, float(pg["field_likelihood"]) / 100.0))
                lf_reason = str(pg.get("field_reason") or "")

            # Blend play probability
            if ei == 0 and confirmed_ids:
                play_prob = 1.0 if (g["dg_id"] in confirmed_ids) else 0.0
                reason = "Confirmed in field" if play_prob > 0 else "Not in field"
            elif p_bb is not None and bb_basis.lower().startswith("override:"):
                play_prob = max(p_bb, 0.90)
                reason = "Committed"
            elif p_bb is not None and p_lf is not None:
                play_prob = 0.70 * p_bb + 0.30 * p_lf
                reason = lf_reason or ("Qualified" if "qualified" in bb_basis.lower() else "Projected field")
            elif p_bb is not None:
                play_prob = p_bb
                reason = "Qualified" if "qualified" in bb_basis.lower() else "Best Ball schedule"
            elif p_lf is not None:
                play_prob = p_lf
                reason = lf_reason or "Likely field"
            else:
                # Fallback for events outside Best Ball & 12-event preview window
                rk = g["rank"]
                is_non_pga = g.get("primary_tour") not in ("PGA", "")
                if is_non_pga and not ev["is_major"]:
                    play_prob = 0.0
                    reason = "Non-PGA Tour member"
                elif ev["tier"] == "playoff":
                    cutoff = 70 if "st jude" in ck else 50
                    play_prob = norm_cdf((cutoff - rk) / 14.0)
                    reason = f"Top-{cutoff} playoff projection"
                elif ev["tier"] == "opposite":
                    play_prob = 0.03 if rk <= 30 else (0.18 if rk <= 75 else 0.52)
                    reason = "Opposite-field projection"
                elif ev["tier"] in ("major", "players", "signature"):
                    play_prob = 0.94 if rk <= 50 else (0.55 if rk <= 80 else 0.18)
                    reason = "Elite-event projection"
                else:
                    play_prob = 0.25 if rk <= 15 else (0.45 if rk <= 50 else 0.65)
                    reason = "Regular-season projection"

            play_prob = round(max(0.0, min(1.0, play_prob)), 3)
            p_probs.append(play_prob)
            p_mat[gi][ei] = play_prob

            # Event-specific skill adjustment: course fit + Bayesian-shrunk course history
            fit_adj = 0.0
            fit_score = None
            if pg and pg.get("fit_score") is not None:
                fit_score = float(pg["fit_score"])
                fit_adj = max(-0.25, min(0.25, (fit_score - 50.0) / 200.0))

            hist_adj = 0.0
            ch = pg.get("course_history") if pg else None
            if ch and ch.get("starts") and ch.get("avg_sg_total") is not None:
                starts = float(ch["starts"])
                ch_sg = float(ch["avg_sg_total"])
                shrink = starts / (starts + 12.0)
                hist_adj = max(-0.30, min(0.30, shrink * (ch_sg - g["sg_total"])))

            mu = g["sg_total"] + fit_adj + hist_adj
            mus.append(mu)
            base_mu_mat[gi][ei] = mu

            if ei == 0:
                current_details[gi] = {
                    "fit_score": round(fit_score, 1) if fit_score is not None else None,
                    "hist_note": format_history_note(ch, bb_hist),
                    "field_reason": reason,
                    "play_prob": play_prob,
                }

        # Field strength summary
        tot_p = sum(p_probs)
        avg_field_sg = (
            sum(p * m for p, m in zip(p_probs, mus)) / tot_p if tot_p > 0 else 0.0
        )
        ev["field_strength_sg"] = round(avg_field_sg, 2)
        ev["field_strength_label"] = (
            "Elite" if avg_field_sg >= 1.05
            else "Strong" if avg_field_sg >= 0.75
            else "Standard" if avg_field_sg >= 0.45
            else "Light"
        )

    # Project per-(golfer, event) variance multipliers from actual last start + projected schedule
    var_proj = vm.project_schedule_variance(events, golfers, p_mat, act_by_id, act_by_key)
    var_mult_mat = var_proj["var_mult_mat"]
    mean_decay_mat = var_proj["mean_decay_mat"]
    weeks_off_mat = var_proj["weeks_off_mat"]
    streak_mat = var_proj["streak_mat"]
    label_mat = var_proj["label_mat"]
    tip_mat = var_proj["tip_mat"]
    golfer_var_meta = var_proj["golfer_meta"]

    # Pass 2: Calibrate finish probabilities with golfer-specific SDs & compute EV + Floor/Ceiling
    for ei, ev in enumerate(events):
        no_cut = ev["cut_rule"].lower() == "no cut"
        p_probs = [p_mat[gi][ei] for gi in range(n_golfers)]
        mus_adj = [base_mu_mat[gi][ei] + mean_decay_mat[gi][ei] for gi in range(n_golfers)]
        vms_col = [var_mult_mat[gi][ei] for gi in range(n_golfers)]

        probs_list, th = calibrate_event_probs_and_thresholds(
            mus=mus_adj,
            play_probs=p_probs,
            field_size=ev["field_size"],
            cut_size=ev["cut_size"],
            no_cut=no_cut,
            var_mults=vms_col,
        )

        for gi, g in enumerate(golfers):
            w, t5, t10, t20, mc = probs_list[gi]
            if ei == 0 and g["key"] in pre_probs_by_key:
                pr = pre_probs_by_key[g["key"]]
                if pr.get("win") is not None:
                    w = float(pr["win"])
                if pr.get("top_5") is not None:
                    t5 = max(w, float(pr["top_5"]))
                if pr.get("top_10") is not None:
                    t10 = max(t5, float(pr["top_10"]))
                if pr.get("top_20") is not None:
                    t20 = max(t10, float(pr["top_20"]))
                if pr.get("make_cut") is not None:
                    mc = 1.0 if no_cut else max(t20, float(pr["make_cut"]))

            win_mat[gi][ei] = w
            top5_mat[gi][ei] = t5
            top10_mat[gi][ei] = t10
            top20_mat[gi][ei] = t20
            cut_mat[gi][ei] = mc

            ev_dollars = expected_earnings(w, t5, t10, t20, mc, ev["purse"], ev["cut_size"])
            ev_p = expected_points(w, t5, t10, t20, mc, ev["winner_pts"])
            fl_usd, ce_usd = vm.earnings_percentiles(
                mu=mus_adj[gi],
                sigma_4rd=th["sigma_4rd"],
                t_win=th["t_win"],
                t_5=th["t_5"],
                t_10=th["t_10"],
                t_20=th["t_20"],
                t_cut=th["t_cut"],
                make_cut=mc,
                purse=ev["purse"],
                cut_size=ev["cut_size"],
                no_cut=no_cut,
                var_mult=vms_col[gi],
            )
            fl_p, ce_p = vm.points_percentiles(
                mu=mus_adj[gi],
                sigma_4rd=th["sigma_4rd"],
                t_win=th["t_win"],
                t_5=th["t_5"],
                t_10=th["t_10"],
                t_20=th["t_20"],
                t_cut=th["t_cut"],
                make_cut=mc,
                winner_pts=ev["winner_pts"],
                no_cut=no_cut,
                var_mult=vms_col[gi],
            )
            ev_mat[gi][ei] = ev_dollars
            pts_mat[gi][ei] = ev_p
            floor_ev_mat[gi][ei] = fl_usd
            ceil_ev_mat[gi][ei] = ce_usd
            floor_pts_mat[gi][ei] = fl_p
            ceil_pts_mat[gi][ei] = ce_p

    # Solve default optimal season path (regular + playoff non-opposite events weighted by play_prob * ev)
    score_matrix: list[list[float]] = []
    for ei in range(n_events):
        row = [p_mat[gi][ei] * ev_mat[gi][ei] for gi in range(n_golfers)]
        score_matrix.append(row)
    optimal_pairs = solve_linear_assignment_max(score_matrix)
    optimal_event_for_golfer: dict[int, int] = {gi: ei for ei, gi in optimal_pairs}

    season_path = []
    for ei, gi in optimal_pairs:
        ev = events[ei]
        g = golfers[gi]
        season_path.append({
            "event_idx": ei,
            "event_id": ev["id"],
            "golfer_idx": gi,
            "golfer_name": g["name"],
            "play_prob": round(p_mat[gi][ei], 3),
            "ev": int(round(ev_mat[gi][ei])),
            "weighted_ev": int(round(p_mat[gi][ei] * ev_mat[gi][ei])),
        })

    # Build compact golfer payload with Use Now vs Save metrics
    golfer_records: list[dict[str, Any]] = []
    for gi, g in enumerate(golfers):
        curr_ev = ev_mat[gi][0] if n_events > 0 else 0.0
        curr_pts = pts_mat[gi][0] if n_events > 0 else 0.0

        # Future spots (ei >= 1)
        future_spots = []
        future_weighted_sum = 0.0
        prob_no_better = 1.0
        high_val_count = 0

        for ei in range(1, n_events):
            p = p_mat[gi][ei]
            e_val = ev_mat[gi][ei]
            w_val = p * e_val
            future_weighted_sum += w_val
            if p >= 0.15:
                future_spots.append((w_val, ei, p, e_val))
            if w_val >= curr_ev * 1.10 and p >= 0.25:
                prob_no_better *= (1.0 - p)
            if p >= 0.40 and w_val >= max(curr_ev * 0.90, 1.0):
                high_val_count += 1

        future_spots.sort(key=lambda x: x[0], reverse=True)
        best_future_ev = future_spots[0][0] if future_spots else 0.0
        best_future_list = [
            {
                "event_idx": ei,
                "short_name": events[ei]["short_name"],
                "tier": events[ei]["tier"],
                "play_prob": round(p, 2),
                "ev": int(round(e_val)),
                "weighted_ev": int(round(w_val)),
            }
            for w_val, ei, p, e_val in future_spots[:3]
        ]

        ratio = (curr_ev / best_future_ev) if best_future_ev > 1.0 else 9.99
        if ratio >= 0.85 or best_future_ev <= 1.0:
            uvs_label = "Use Now"
        elif ratio >= 0.50:
            uvs_label = "Consider"
        else:
            uvs_label = "Save"

        denom = curr_ev + future_weighted_sum
        future_share_pct = round(100.0 * future_weighted_sum / denom, 1) if denom > 0 else 0.0
        better_spot_prob_pct = round(100.0 * (1.0 - prob_no_better), 1)

        cd = current_details[gi] if n_events > 0 else {}
        gvm = golfer_var_meta[gi] if gi < len(golfer_var_meta) else {}
        golfer_records.append({
            "id": g["dg_id"],
            "key": g["key"],
            "name": g["name"],
            "rank": g["rank"],
            "owgr": g["owgr"],
            "sg": g["sg_total"],
            "tier": g["tier"],
            "vol_sd": gvm.get("vol_sd", vm.TOUR_AVG_ROUND_SD),
            "last_start": gvm.get("last_start"),
            "last_event": gvm.get("last_event", ""),
            "opt_event": optimal_event_for_golfer.get(gi),
            "now": {
                "p": round(p_mat[gi][0], 3) if n_events else 0.0,
                "win": round(win_mat[gi][0] * 100.0, 2) if n_events else 0.0,
                "t5": round(top5_mat[gi][0] * 100.0, 1) if n_events else 0.0,
                "t10": round(top10_mat[gi][0] * 100.0, 1) if n_events else 0.0,
                "t20": round(top20_mat[gi][0] * 100.0, 1) if n_events else 0.0,
                "cut": round(cut_mat[gi][0] * 100.0, 1) if n_events else 0.0,
                "ev": int(round(curr_ev)),
                "pts": round(curr_pts, 1),
                "fl": int(round(floor_ev_mat[gi][0])) if n_events else 0,
                "ce": int(round(ceil_ev_mat[gi][0])) if n_events else 0,
                "fl_pts": round(floor_pts_mat[gi][0], 1) if n_events else 0.0,
                "ce_pts": round(ceil_pts_mat[gi][0], 1) if n_events else 0.0,
                "vm": var_mult_mat[gi][0] if n_events else 1.0,
                "v_lbl": label_mat[gi][0] if n_events else "Med",
                "v_tip": tip_mat[gi][0] if n_events else "",
                "wks_off": weeks_off_mat[gi][0] if n_events else 0.0,
                "streak": streak_mat[gi][0] if n_events else 1,
                "fit": cd.get("fit_score"),
                "hist": cd.get("hist_note", ""),
                "reason": cd.get("field_reason", ""),
                "ratio": round(min(ratio, 9.99), 2),
                "tag": uvs_label,
                "oad_score": int(round(curr_ev * (p_mat[gi][0] if n_events else 0.0) * (0.40 + 0.60 * min(ratio, 1.25)))),
                "future_share": future_share_pct,
                "better_prob": better_spot_prob_pct,
                "future_spots_n": high_val_count,
                "best_future": best_future_list,
            },
            # Compact arrays across all remaining events for live JS recomputation & drill-down
            # p: play prob * 1000, ev: $100s, fl/ce: $1000s, pts: pts * 10, w: win% * 100, t10: top10% * 10,
            # vm: variance mult * 100, wk: projected weeks off (int), st: projected streak (int)
            "p": [int(round(p_mat[gi][ei] * 1000)) for ei in range(n_events)],
            "ev": [int(round(ev_mat[gi][ei] / 100.0)) for ei in range(n_events)],
            "fl": [int(round(floor_ev_mat[gi][ei] / 1000.0)) for ei in range(n_events)],
            "ce": [int(round(ceil_ev_mat[gi][ei] / 1000.0)) for ei in range(n_events)],
            "pts": [int(round(pts_mat[gi][ei] * 10.0)) for ei in range(n_events)],
            "w": [int(round(win_mat[gi][ei] * 10000)) for ei in range(n_events)],
            "t10": [int(round(top10_mat[gi][ei] * 1000)) for ei in range(n_events)],
            "vm": [int(round(var_mult_mat[gi][ei] * 100)) for ei in range(n_events)],
            "wk": [int(round(weeks_off_mat[gi][ei])) for ei in range(n_events)],
            "st": [int(streak_mat[gi][ei]) for ei in range(n_events)],
        })

    # Clean internal keys from events
    clean_events = []
    for ev in events:
        clean_events.append({
            "id": ev["id"],
            "name": ev["name"],
            "short_name": ev["short_name"],
            "start_date": ev["start_date"],
            "end_date": ev["end_date"],
            "season": ev["season"],
            "course": ev["course"],
            "location": ev["location"],
            "tier": ev["tier"],
            "purse": ev["purse"],
            "winner_pts": ev["winner_pts"],
            "field_size": ev["field_size"],
            "cut_rule": ev["cut_rule"],
            "cut_size": ev["cut_size"],
            "is_major": ev["is_major"],
            "is_opposite": ev["is_opposite"],
            "is_team": ev["is_team"],
            "field_status": ev["field_status"],
            "field_strength_sg": ev.get("field_strength_sg", 0.0),
            "field_strength_label": ev.get("field_strength_label", "Standard"),
            "key_stats": ev.get("key_stats", []),
        })

    payload = {
        "meta": {
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "as_of": today.isoformat(),
            "season": clean_events[0]["season"] if clean_events else today.year,
            "event_count": len(clean_events),
            "golfer_count": len(golfer_records),
            "schedule_source": sched_source,
            "best_ball_linked": bb_data is not None,
            "best_ball_events_matched": sum(1 for ev in events if ev["canonical_key"] in bb_event_idx),
            "payout_table": {
                "win": PAYOUT_WIN,
                "top2_5_avg": PAYOUT_2_5_AVG,
                "top6_10_avg": PAYOUT_6_10_AVG,
                "top11_20_avg": PAYOUT_11_20_AVG,
            },
            "variance_model": vm.calibration_summary(),
        },
        "events": clean_events,
        "golfers": golfer_records,
        "season_path": season_path,
    }
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate One and Done season planner JSON.")
    parser.add_argument("--data-dir", type=Path, default=SCRIPT_DIR.parent / "data")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--today", type=str, default=None, help="Override today YYYY-MM-DD")
    parser.add_argument("--best-ball-url", type=str, default=BEST_BALL_RAW_URL)
    parser.add_argument("--best-ball-file", type=Path, default=None)
    parser.add_argument("--max-golfers", type=int, default=150)
    args = parser.parse_args(argv)

    today = date.fromisoformat(args.today) if args.today else date.today()
    out_path = args.out or (args.data_dir / "one_and_done.json")

    payload = build_one_and_done(
        data_dir=args.data_dir,
        today=today,
        best_ball_url=args.best_ball_url,
        best_ball_file=args.best_ball_file,
        max_golfers=args.max_golfers,
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    tmp = out_path.with_suffix(".json.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, out_path)

    size_kb = out_path.stat().st_size / 1024.0
    print(
        f"Wrote {out_path} ({size_kb:.1f} KB): "
        f"{payload['meta']['event_count']} events, "
        f"{payload['meta']['golfer_count']} golfers, "
        f"best_ball_matched={payload['meta']['best_ball_events_matched']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
