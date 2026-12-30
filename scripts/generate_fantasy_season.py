#!/usr/bin/env python3
"""Generate season-long Fantasy Golf planner dataset (data/fantasy_season.json).

Reuses the 925 Sports PGA schedule, Best Ball projected schedule, likely-field
play probabilities, course-fit/history skill adjustments, and calibrated finish
probabilities from generate_one_and_done.py, then layers on:
  - Per-round scoring profiles (eagles, birdies, pars, bogeys, doubles, bogey-free
    probability, 3-birdie streak rate) from PGA Tour season stats blended with
    925 SG skill baselines.
  - Configurable fantasy scoring presets (925 Fantasy Standard default, Yahoo
    Fantasy Golf approx., PGA Tour Fantasy Golf approx., plus custom support).
  - Exact capacitated assignment solver (min-cost max-flow with DAG Johnson
    potentials + Dijkstra) for multi-starter weekly lineups under per-golfer
    usage caps (by segment or full season).
  - Multi-use future-value metrics (Start / Save Use / Bench, marginal future
    value, future value share %, and exact Poisson-binomial better-future-spot
    probability).

Strictly white-label: zero data-provider names in output JSON.
"""

from __future__ import annotations

import argparse
import csv
import heapq
import json
import math
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
OUTPUT_PATH = DATA_DIR / "fantasy_season.json"

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate_one_and_done as oad  # noqa: E402
import variance_model as vm  # noqa: E402


# ---------------------------------------------------------------------------
# Scoring presets (documented; platform presets explicitly labeled approximate)
# ---------------------------------------------------------------------------

SCORING_PRESETS: dict[str, dict[str, Any]] = {
    "default_925": {
        "id": "default_925",
        "name": "925 Fantasy Standard",
        "short_name": "925 Standard",
        "approx": False,
        "description": "Balanced season-long fantasy golf scoring combining per-hole scoring, round bonuses, and finish-position payouts.",
        "starters_per_week": 4,
        "roster_size": 8,
        "usage_cap": 3,
        "cap_scope": "segment",
        "segment_count": 3,
        "majors_multiplier": 1.0,
        "scoring": {
            "eagle": 5.0,
            "birdie": 3.0,
            "par": 0.5,
            "bogey": -0.5,
            "double_bogey": -1.5,
            "made_cut": 5.0,
            "bogey_free_round": 3.0,
            "birdie_streak_3": 3.0,
            "win": 30.0,
            "top2_5": 18.0,
            "top6_10": 12.0,
            "top11_20": 7.0,
            "top21_cut": 2.0,
        },
    },
    "yahoo_approx": {
        "id": "yahoo_approx",
        "name": "Yahoo Fantasy Golf (Approx.)",
        "short_name": "Yahoo (Approx.)",
        "approx": True,
        "description": "Approximate Yahoo-style format: 4 weekly starters from an 8-golfer roster, max 3 starts per golfer per segment (3 segments), round scoring + placement bonuses.",
        "starters_per_week": 4,
        "roster_size": 8,
        "usage_cap": 3,
        "cap_scope": "segment",
        "segment_count": 3,
        "majors_multiplier": 1.0,
        "scoring": {
            "eagle": 4.0,
            "birdie": 2.0,
            "par": 0.5,
            "bogey": -0.5,
            "double_bogey": -1.0,
            "made_cut": 4.0,
            "bogey_free_round": 2.0,
            "birdie_streak_3": 0.0,
            "win": 30.0,
            "top2_5": 20.0,
            "top6_10": 14.0,
            "top11_20": 8.0,
            "top21_cut": 2.0,
        },
    },
    "pga_tour_approx": {
        "id": "pga_tour_approx",
        "name": "PGA Tour Fantasy Golf (Approx.)",
        "short_name": "PGA Tour (Approx.)",
        "approx": True,
        "description": "Approximate PGA Tour Fantasy format: 6 weekly starters (4 active + 2 bench), max 3 starts per golfer per segment (4 segments), heavier finish-position + birdie/bogey weighting.",
        "starters_per_week": 6,
        "roster_size": 6,
        "usage_cap": 3,
        "cap_scope": "segment",
        "segment_count": 4,
        "majors_multiplier": 1.0,
        "scoring": {
            "eagle": 4.0,
            "birdie": 2.0,
            "par": 0.0,
            "bogey": -0.5,
            "double_bogey": -1.0,
            "made_cut": 5.0,
            "bogey_free_round": 3.0,
            "birdie_streak_3": 2.0,
            "win": 50.0,
            "top2_5": 25.0,
            "top6_10": 15.0,
            "top11_20": 8.0,
            "top21_cut": 2.0,
        },
    },
}


# ---------------------------------------------------------------------------
# Per-round scoring profile loader (from latest PGA season stats snapshot)
# ---------------------------------------------------------------------------

def _parse_float(val: Any) -> float | None:
    if val is None:
        return None
    s = str(val).strip().replace("%", "").replace(",", "")
    if not s or s.lower() in ("nan", "none", "null", "n/a", "-"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def load_pga_round_stats(data_dir: Path) -> dict[str, dict[str, float]]:
    """Load latest PGA season stats snapshot for birdie, eagle, bogey rates."""
    snap_dir = data_dir / "snapshots" / "pga"
    candidates = sorted(snap_dir.glob("pga_season_stats_*.csv")) if snap_dir.exists() else []
    if not candidates:
        candidates = sorted(data_dir.glob("pga_season_stats_*.csv"))
    if not candidates:
        return {}

    latest = candidates[-1]
    out: dict[str, dict[str, float]] = {}
    with latest.open("r", encoding="utf-8", errors="replace", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            name = (row.get("player") or "").strip()
            if not name:
                continue
            key = oad.player_name_key(name)
            birdie_avg = _parse_float(row.get("Birdie_Average"))
            eagle_holes = _parse_float(row.get("Eagle_Average"))  # holes per eagle
            bogey_pct = _parse_float(row.get("Bogey_Avoidance"))  # % of holes bogey or worse
            sg_tot = _parse_float(row.get("SG_Total"))
            rec: dict[str, float] = {}
            if birdie_avg is not None and 1.5 <= birdie_avg <= 7.0:
                rec["birdies_r"] = birdie_avg
            if eagle_holes is not None and eagle_holes > 20.0:
                rec["eagles_r"] = max(0.02, min(0.30, 18.0 / eagle_holes))
            if bogey_pct is not None and 5.0 <= bogey_pct <= 30.0:
                rec["bogey_plus_r"] = 18.0 * (bogey_pct / 100.0)
            if sg_tot is not None:
                rec["stats_sg"] = sg_tot
            if rec:
                out[key] = rec
    return out


def build_round_profile(sg_total: float, stats_rec: dict[str, float] | None) -> list[float]:
    """Return [eagles_r, birdies_r, pars_r, bogeys_r, doubles_r, bf_r, streak_r].

    Blends observed PGA season rates (70% weight when present) with SG-regressed
    tour baselines (30% shrinkage, or 100% when player has no stats row).
    """
    sg = max(-2.0, min(3.5, float(sg_total)))
    # Tour-average SG-regressed baselines (per 18-hole round)
    base_eagles = max(0.04, min(0.22, 0.088 + 0.018 * sg))
    base_birdies = max(2.40, min(5.40, 3.68 + 0.36 * sg))
    base_bogey_plus = max(1.50, min(4.20, 2.78 - 0.34 * sg))

    if stats_rec:
        eagles_r = (
            0.70 * stats_rec["eagles_r"] + 0.30 * base_eagles
            if "eagles_r" in stats_rec
            else base_eagles
        )
        birdies_r = (
            0.70 * stats_rec["birdies_r"] + 0.30 * base_birdies
            if "birdies_r" in stats_rec
            else base_birdies
        )
        bogey_plus_r = (
            0.70 * stats_rec["bogey_plus_r"] + 0.30 * base_bogey_plus
            if "bogey_plus_r" in stats_rec
            else base_bogey_plus
        )
    else:
        eagles_r, birdies_r, bogey_plus_r = base_eagles, base_birdies, base_bogey_plus

    # Split bogey+ into bogey (~86%) and double+ (~14%, slightly lower for elite SG)
    dbl_share = max(0.10, min(0.19, 0.145 - 0.012 * sg))
    doubles_r = bogey_plus_r * dbl_share
    bogeys_r = bogey_plus_r - doubles_r
    pars_r = max(8.0, 18.0 - eagles_r - birdies_r - bogeys_r - doubles_r)

    # Bogey-free round probability via Poisson zero-event approximation
    bf_r = math.exp(-max(0.5, bogey_plus_r))
    # Expected 3+ consecutive birdie streaks per round (~15 starting windows * p_birdie^3)
    p_b = max(0.05, min(0.45, (birdies_r + eagles_r) / 18.0))
    streak_r = 15.0 * (p_b ** 3)

    return [
        round(eagles_r, 3),
        round(birdies_r, 3),
        round(pars_r, 3),
        round(bogeys_r, 3),
        round(doubles_r, 3),
        round(bf_r, 3),
        round(streak_r, 3),
    ]


def event_scoring_multiplier(ev: dict[str, Any]) -> float:
    """Course-scoring difficulty factor for per-round fantasy scoring.

    Majors and notoriously tough setups yield slightly fewer birdies and more
    bogeys; birdie-fests like AmEx / Sony / John Deere yield more birdies.
    """
    name = (ev.get("name") or "").lower()
    if ev.get("is_major"):
        if "u.s. open" in name or "us open" in name:
            return 0.86
        return 0.92
    if any(k in name for k in ("american express", "john deere", "sony", "sanderson", "rocket", "shriners", "3m open")):
        return 1.07
    if any(k in name for k in ("arnold palmer", "memorial", "genesis", "players", "bmw")):
        return 0.95
    return 1.00


def expected_fantasy_points(
    round_profile: list[float],
    w: float,
    t5: float,
    t10: float,
    t20: float,
    mc: float,
    scoring: dict[str, float],
    sc_mult: float = 1.0,
) -> float:
    """Conditional expected fantasy points given the golfer plays the event."""
    eagles_r, birdies_r, pars_r, bogeys_r, doubles_r, bf_r, streak_r = round_profile
    # Adjust birdie/eagle up and bogey/double down on easier setups (and vice versa)
    inv_mult = 2.0 - sc_mult  # e.g. sc_mult=0.92 -> inv_mult=1.08
    e_adj = eagles_r * sc_mult
    b_adj = birdies_r * sc_mult
    bg_adj = bogeys_r * inv_mult
    db_adj = doubles_r * inv_mult
    p_adj = max(8.0, 18.0 - e_adj - b_adj - bg_adj - db_adj)
    bf_adj = bf_r * (sc_mult ** 1.4)
    st_adj = streak_r * (sc_mult ** 2.0)

    pts_per_round = (
        e_adj * float(scoring.get("eagle", 0.0))
        + b_adj * float(scoring.get("birdie", 0.0))
        + p_adj * float(scoring.get("par", 0.0))
        + bg_adj * float(scoring.get("bogey", 0.0))
        + db_adj * float(scoring.get("double_bogey", 0.0))
        + bf_adj * float(scoring.get("bogey_free_round", 0.0))
        + st_adj * float(scoring.get("birdie_streak_3", 0.0))
    )

    exp_rounds = 2.0 + 2.0 * mc
    p_win = max(0.0, w)
    p_2_5 = max(0.0, t5 - w)
    p_6_10 = max(0.0, t10 - t5)
    p_11_20 = max(0.0, t20 - t10)
    p_21_cut = max(0.0, mc - t20)

    finish_pts = (
        mc * float(scoring.get("made_cut", 0.0))
        + p_win * float(scoring.get("win", 0.0))
        + p_2_5 * float(scoring.get("top2_5", 0.0))
        + p_6_10 * float(scoring.get("top6_10", 0.0))
        + p_11_20 * float(scoring.get("top11_20", 0.0))
        + p_21_cut * float(scoring.get("top21_cut", 0.0))
    )
    return max(0.0, exp_rounds * pts_per_round + finish_pts)


# ---------------------------------------------------------------------------
# Exact Capacitated Assignment Solver (Min-Cost Max-Flow)
# ---------------------------------------------------------------------------

def solve_capacitated_assignment_max(
    score_matrix: list[list[float]],
    starters_per_event: int,
    golfer_caps: list[int],
) -> list[list[int]]:
    """Exact maximum-weight capacitated assignment via Min-Cost Max-Flow.

    Args:
        score_matrix: E x G matrix where score_matrix[e][g] >= 0 is value of
            starting golfer g in event e.
        starters_per_event: K starters required per event.
        golfer_caps: length-G list of max starts allowed per golfer in this scope.

    Returns:
        length-E list where result[e] is the list of golfer indices assigned to
        event e (sorted by score_matrix[e][g] descending).
    """
    n_events = len(score_matrix)
    if n_events == 0 or starters_per_event <= 0:
        return [[] for _ in range(n_events)]
    n_golfers = len(score_matrix[0])
    if n_golfers == 0:
        return [[] for _ in range(n_events)]

    # Nodes: 0 = S, 1..G = golfers, G+1..G+E = events, G+E+1 = T
    S = 0
    G_OFF = 1
    E_OFF = 1 + n_golfers
    T = 1 + n_golfers + n_events
    N = T + 1

    # Adjacency list: adj[u] contains [v, rev_idx, cap, cost]
    adj: list[list[list[Any]]] = [[] for _ in range(N)]

    def add_edge(u: int, v: int, cap: int, cost: float) -> int:
        fwd_idx = len(adj[u])
        rev_idx = len(adj[v])
        adj[u].append([v, rev_idx, cap, cost])
        adj[v].append([u, fwd_idx, 0, -cost])
        return fwd_idx

    for g in range(n_golfers):
        c = max(0, int(golfer_caps[g]))
        if c > 0:
            add_edge(S, G_OFF + g, c, 0.0)

    # Track golfer->event edge indices for result extraction
    ge_edges: list[list[tuple[int, int]]] = [[] for _ in range(n_events)]
    col_min = [0.0] * n_events
    for e in range(n_events):
        best_cost = 0.0
        for g in range(n_golfers):
            if golfer_caps[g] <= 0:
                continue
            val = float(score_matrix[e][g])
            cost = -val
            if cost < best_cost:
                best_cost = cost
            idx = add_edge(G_OFF + g, E_OFF + e, 1, cost)
            ge_edges[e].append((g, idx))
        col_min[e] = best_cost
        add_edge(E_OFF + e, T, starters_per_event, 0.0)

    # Exact DAG Johnson potentials: every initial reduced cost >= 0
    pi = [0.0] * N
    min_e_pi = 0.0
    for e in range(n_events):
        pi[E_OFF + e] = col_min[e]
        if col_min[e] < min_e_pi:
            min_e_pi = col_min[e]
    pi[T] = min_e_pi

    target_flow = n_events * starters_per_event
    flow = 0
    INF = 1e18

    while flow < target_flow:
        dist = [INF] * N
        parent_v = [-1] * N
        parent_e = [-1] * N
        dist[S] = 0.0
        pq: list[tuple[float, int]] = [(0.0, S)]

        while pq:
            d, u = heapq.heappop(pq)
            if d > dist[u] + 1e-12:
                continue
            pu = pi[u]
            for ei, edge in enumerate(adj[u]):
                if edge[2] <= 0:
                    continue
                v = edge[0]
                rc = edge[3] + pu - pi[v]
                if rc < 0.0 and rc > -1e-9:
                    rc = 0.0
                nd = d + rc
                if nd + 1e-12 < dist[v]:
                    dist[v] = nd
                    parent_v[v] = u
                    parent_e[v] = ei
                    heapq.heappush(pq, (nd, v))

        if dist[T] >= INF * 0.5:
            break

        for i in range(N):
            if dist[i] < INF * 0.5:
                pi[i] += dist[i]

        # Augment 1 unit along shortest path
        cur = T
        while cur != S:
            u = parent_v[cur]
            ei = parent_e[cur]
            edge = adj[u][ei]
            edge[2] -= 1
            adj[cur][edge[1]][2] += 1
            cur = u
        flow += 1

    result: list[list[int]] = [[] for _ in range(n_events)]
    for e in range(n_events):
        chosen = []
        for g, idx in ge_edges[e]:
            # Used if remaining forward capacity is 0
            if adj[G_OFF + g][idx][2] == 0:
                chosen.append(g)
        chosen.sort(key=lambda g: score_matrix[e][g], reverse=True)
        result[e] = chosen
    return result


def assign_segments(n_events: int, seg_count: int) -> list[int]:
    """Assign each event index 0..n_events-1 to a segment 0..seg_count-1."""
    if n_events <= 0:
        return []
    k = max(1, min(seg_count, n_events))
    return [min(k - 1, (i * k) // n_events) for i in range(n_events)]


def prob_at_least_k_events(probs: list[float], k: int) -> float:
    """Exact Poisson-binomial probability that at least k independent events occur."""
    if k <= 0:
        return 1.0
    if len(probs) < k:
        return 0.0
    # dp[j] = P(exactly j events occur), truncated at k (dp[k] = P(>= k))
    dp = [0.0] * (k + 1)
    dp[0] = 1.0
    for p in probs:
        p = max(0.0, min(1.0, p))
        new_dp = [0.0] * (k + 1)
        new_dp[k] = dp[k] + dp[k - 1] * p
        for j in range(k - 1, 0, -1):
            new_dp[j] = dp[j] * (1.0 - p) + dp[j - 1] * p
        new_dp[0] = dp[0] * (1.0 - p)
        dp = new_dp
    return max(0.0, min(1.0, dp[k]))


# ---------------------------------------------------------------------------
# Main builder
# ---------------------------------------------------------------------------

def build_fantasy_season(
    data_dir: Path = DATA_DIR,
    bb_url: str | None = oad.BEST_BALL_RAW_URL,
    bb_file: Path | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    today = today or date.today()
    events, sched_source = oad.build_remaining_schedule(data_dir, today)
    bb_data, _bb_src = oad.load_best_ball(bb_url, bb_file)
    preview_maps = oad.load_preview_maps(data_dir)
    round_stats = load_pga_round_stats(data_dir)

    # Best Ball event index map
    bb_event_idx: dict[str, int] = {}
    if bb_data and bb_data.get("events"):
        for idx, ev in enumerate(bb_data["events"]):
            ck = oad.canonical_event_key(ev.get("name") if isinstance(ev, dict) else str(ev or ""))
            if ck and ck not in bb_event_idx:
                bb_event_idx[ck] = idx

    # Confirmed field for current event
    confirmed_ids: set[int] = set()
    curr_ev_key = oad.canonical_event_key(events[0]["name"]) if events else ""
    dg_field_path = data_dir / "dg_field.csv"
    if dg_field_path.exists():
        with dg_field_path.open("r", encoding="utf-8", errors="replace", newline="") as f:
            reader = csv.DictReader(f)
            f_rows = list(reader)
        if f_rows:
            f_ev = oad.canonical_event_key(f_rows[0].get("event_name") or "")
            if f_ev and (f_ev == curr_ev_key or f_ev in curr_ev_key or curr_ev_key in f_ev):
                for r in f_rows:
                    try:
                        confirmed_ids.add(int(r.get("dg_id") or 0))
                    except ValueError:
                        pass

    # Pre-tournament live model probabilities for current event
    pre_probs_by_key: dict[str, dict[str, float]] = {}
    dg_pre_path = data_dir / "dg_pre_tournament.csv"
    if dg_pre_path.exists():
        with dg_pre_path.open("r", encoding="utf-8", errors="replace", newline="") as f:
            for r in csv.DictReader(f):
                nm = r.get("player_name") or ""
                if not nm:
                    continue
                key = oad.player_name_key(nm)
                rec: dict[str, float] = {}
                for col in ("win", "top_5", "top_10", "top_20", "make_cut"):
                    v = _parse_float(r.get(col))
                    if v is not None:
                        rec[col] = v
                if rec:
                    pre_probs_by_key[key] = rec

    golfers = oad.load_golfer_pool(data_dir, bb_data, max_golfers=150)
    n_events = len(events)
    n_golfers = len(golfers)

    seg3 = assign_segments(n_events, 3)
    seg4 = assign_segments(n_events, 4)

    for ei, ev in enumerate(events):
        ev["seg3"] = seg3[ei]
        ev["seg4"] = seg4[ei]
        ev["sc_mult"] = round(event_scoring_multiplier(ev), 3)
        ev["no_cut"] = ev["cut_rule"].lower() == "no cut"

    # Load recent golfer activity & personal volatility from season logs
    act_by_id, act_by_key = vm.load_golfer_recent_activity(data_dir, as_of=today)

    # Matrices
    p_mat = [[0.0] * n_events for _ in range(n_golfers)]
    base_mu_mat = [[0.0] * n_events for _ in range(n_golfers)]
    w_mat = [[0.0] * n_events for _ in range(n_golfers)]
    t5_mat = [[0.0] * n_events for _ in range(n_golfers)]
    t10_mat = [[0.0] * n_events for _ in range(n_golfers)]
    t20_mat = [[0.0] * n_events for _ in range(n_golfers)]
    mc_mat = [[0.0] * n_events for _ in range(n_golfers)]
    fpts_mat = [[0.0] * n_events for _ in range(n_golfers)]
    fl_mat = [[0.0] * n_events for _ in range(n_golfers)]
    ce_mat = [[0.0] * n_events for _ in range(n_golfers)]

    round_profiles = [
        build_round_profile(g["sg_total"], round_stats.get(g["key"]))
        for g in golfers
    ]

    default_preset = SCORING_PRESETS["default_925"]
    default_scoring = default_preset["scoring"]
    current_details: dict[int, dict[str, Any]] = {}

    for ei, ev in enumerate(events):
        ck = oad.canonical_event_key(ev["name"])
        bb_idx = bb_event_idx.get(ck)
        prev_ev = preview_maps.get(ck) or {}
        prev_golfers: dict[str, dict[str, Any]] = prev_ev.get("golfers_by_key") or {}

        mus: list[float] = []
        p_probs: list[float] = []
        for gi, g in enumerate(golfers):
            pg = prev_golfers.get(g["key"])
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
                rk = g["rank"]
                is_non_pga = g.get("primary_tour") not in ("PGA", "")
                if is_non_pga and not ev["is_major"]:
                    play_prob = 0.0
                    reason = "Non-PGA Tour member"
                elif ev["tier"] == "playoff":
                    cutoff = 70 if "st jude" in ck else 50
                    play_prob = oad.norm_cdf((cutoff - rk) / 14.0)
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

            mu_val = g["sg_total"] + fit_adj + hist_adj
            mus.append(mu_val)
            base_mu_mat[gi][ei] = mu_val
            if ei == 0:
                current_details[gi] = {
                    "fit": round(fit_score, 1) if fit_score is not None else None,
                    "hist": oad.format_history_note(ch, bb_hist),
                    "reason": reason,
                }

    # Project per-(golfer, event) variance multipliers from actual last start + projected schedule
    var_proj = vm.project_schedule_variance(events, golfers, p_mat, act_by_id, act_by_key)
    var_mult_mat = var_proj["var_mult_mat"]
    mean_decay_mat = var_proj["mean_decay_mat"]
    weeks_off_mat = var_proj["weeks_off_mat"]
    streak_mat = var_proj["streak_mat"]
    label_mat = var_proj["label_mat"]
    tip_mat = var_proj["tip_mat"]
    golfer_var_meta = var_proj["golfer_meta"]

    # Pass 2: Calibrate finish probabilities with golfer-specific SDs & compute Fantasy EV + Floor/Ceiling
    for ei, ev in enumerate(events):
        p_probs = [p_mat[gi][ei] for gi in range(n_golfers)]
        mus_adj = [base_mu_mat[gi][ei] + mean_decay_mat[gi][ei] for gi in range(n_golfers)]
        vms_col = [var_mult_mat[gi][ei] for gi in range(n_golfers)]

        probs_list, th = oad.calibrate_event_probs_and_thresholds(
            mus=mus_adj,
            play_probs=p_probs,
            field_size=ev["field_size"],
            cut_size=ev["cut_size"],
            no_cut=ev["no_cut"],
            var_mults=vms_col,
        )

        sc_mult = ev["sc_mult"]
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
                    mc = 1.0 if ev["no_cut"] else max(t20, float(pr["make_cut"]))

            w_mat[gi][ei] = w
            t5_mat[gi][ei] = t5
            t10_mat[gi][ei] = t10
            t20_mat[gi][ei] = t20
            mc_mat[gi][ei] = mc
            fpts_mat[gi][ei] = expected_fantasy_points(
                round_profiles[gi], w, t5, t10, t20, mc, default_scoring, sc_mult
            )
            fl_p, ce_p = vm.fantasy_points_percentiles(
                round_profile=round_profiles[gi],
                mu=mus_adj[gi],
                sigma_4rd=th["sigma_4rd"],
                t_win=th["t_win"],
                t_5=th["t_5"],
                t_10=th["t_10"],
                t_20=th["t_20"],
                make_cut=mc,
                scoring=default_scoring,
                sc_mult=sc_mult,
                no_cut=ev["no_cut"],
                var_mult=vms_col[gi],
            )
            fl_mat[gi][ei] = fl_p
            ce_mat[gi][ei] = ce_p

    # Solve default preset optimal capacitated plan (by segment, 3 segments, K=4, cap=3)
    k_starters = int(default_preset["starters_per_week"])
    usage_cap = int(default_preset["usage_cap"])
    default_lineups: list[list[int]] = [[] for _ in range(n_events)]
    for seg_id in range(3):
        seg_evs = [ei for ei in range(n_events) if seg3[ei] == seg_id]
        if not seg_evs:
            continue
        mat = [
            [p_mat[gi][ei] * fpts_mat[gi][ei] for gi in range(n_golfers)]
            for ei in seg_evs
        ]
        sol = solve_capacitated_assignment_max(mat, k_starters, [usage_cap] * n_golfers)
        for local_i, ei in enumerate(seg_evs):
            default_lineups[ei] = sol[local_i]

    # Build compact output
    out_events = []
    for ei, ev in enumerate(events):
        out_events.append({
            "id": ev["id"],
            "name": ev["name"],
            "short_name": ev["short_name"],
            "start_date": ev["start_date"],
            "end_date": ev["end_date"],
            "course": ev["course"],
            "location": ev["location"],
            "tier": ev["tier"],
            "purse": ev["purse"],
            "field_size": ev["field_size"],
            "cut_rule": ev["cut_rule"],
            "is_major": ev["is_major"],
            "is_opposite": ev["is_opposite"],
            "is_team": ev["is_team"],
            "no_cut": ev["no_cut"],
            "sc_mult": ev["sc_mult"],
            "seg3": ev["seg3"],
            "seg4": ev["seg4"],
        })

    out_golfers = []
    for gi, g in enumerate(golfers):
        cd = current_details.get(gi, {})
        gvm = golfer_var_meta[gi] if gi < len(golfer_var_meta) else {}
        out_golfers.append({
            "id": g["dg_id"],
            "key": g["key"],
            "name": g["name"],
            "rank": g["rank"],
            "owgr": g["owgr"],
            "sg": round(g["sg_total"], 3),
            "tier": g["tier"],
            "vol_sd": gvm.get("vol_sd", vm.TOUR_AVG_ROUND_SD),
            "last_start": gvm.get("last_start"),
            "last_event": gvm.get("last_event", ""),
            "vm_now": var_mult_mat[gi][0] if n_events else 1.0,
            "v_lbl": label_mat[gi][0] if n_events else "Med",
            "v_tip": tip_mat[gi][0] if n_events else "",
            "wks_off": weeks_off_mat[gi][0] if n_events else 0.0,
            "streak": streak_mat[gi][0] if n_events else 1,
            "fit": cd.get("fit"),
            "hist": cd.get("hist") or "",
            "reason": cd.get("reason") or "",
            "rp": round_profiles[gi],
            "p": [int(round(p_mat[gi][ei] * 1000)) for ei in range(n_events)],
            "w": [int(round(w_mat[gi][ei] * 10000)) for ei in range(n_events)],
            "t5": [int(round(t5_mat[gi][ei] * 1000)) for ei in range(n_events)],
            "t10": [int(round(t10_mat[gi][ei] * 1000)) for ei in range(n_events)],
            "t20": [int(round(t20_mat[gi][ei] * 1000)) for ei in range(n_events)],
            "mc": [int(round(mc_mat[gi][ei] * 1000)) for ei in range(n_events)],
            "fpts": [int(round(fpts_mat[gi][ei] * 10)) for ei in range(n_events)],
            "fl": [int(round(fl_mat[gi][ei] * 10)) for ei in range(n_events)],
            "ce": [int(round(ce_mat[gi][ei] * 10)) for ei in range(n_events)],
            "vm": [int(round(var_mult_mat[gi][ei] * 100)) for ei in range(n_events)],
            "wk": [int(round(weeks_off_mat[gi][ei])) for ei in range(n_events)],
            "st": [int(streak_mat[gi][ei]) for ei in range(n_events)],
        })

    default_plan_summary = []
    total_default_pts = 0.0
    for ei in range(n_events):
        starters = default_lineups[ei]
        ev_total = sum(p_mat[gi][ei] * fpts_mat[gi][ei] for gi in starters)
        total_default_pts += ev_total
        default_plan_summary.append({
            "event_idx": ei,
            "starters": starters,
            "total_weighted_pts": round(ev_total, 1),
        })

    return {
        "meta": {
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "as_of": today.isoformat(),
            "season": events[0]["season"] if events else today.year,
            "event_count": n_events,
            "golfer_count": n_golfers,
            "schedule_source": sched_source,
            "stats_matched": sum(1 for g in golfers if g["key"] in round_stats),
            "default_preset": "default_925",
            "default_total_weighted_pts": round(total_default_pts, 1),
            "variance_model": vm.calibration_summary(),
        },
        "presets": SCORING_PRESETS,
        "events": out_events,
        "golfers": out_golfers,
        "default_plan": default_plan_summary,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate Season-Long Fantasy Golf planner JSON.")
    ap.add_argument("--data-dir", type=Path, default=DATA_DIR)
    ap.add_argument("--output", type=Path, default=OUTPUT_PATH)
    ap.add_argument("--best-ball-file", type=Path, default=None)
    ap.add_argument("--no-best-ball-fetch", action="store_true")
    args = ap.parse_args(argv)

    bb_url = None if args.no_best_ball_fetch else oad.BEST_BALL_RAW_URL
    payload = build_fantasy_season(
        data_dir=args.data_dir,
        bb_url=bb_url,
        bb_file=args.best_ball_file,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, separators=(",", ":"), ensure_ascii=False),
        encoding="utf-8",
    )
    size_kb = args.output.stat().st_size / 1024.0
    print(
        f"Wrote {args.output} ({size_kb:.1f} KB) — "
        f"{payload['meta']['event_count']} events, {payload['meta']['golfer_count']} golfers, "
        f"stats_matched={payload['meta']['stats_matched']}, "
        f"default_total={payload['meta']['default_total_weighted_pts']:.1f} pts"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
