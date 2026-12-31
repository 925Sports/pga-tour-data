#!/usr/bin/env python3
"""Empirical variance modeling for NineToFive Fantasy Golf Hub (One & Done and Season-Long Fantasy).

Calibrated on 10 seasons of PGA Tour round-by-round logs (2017-2026: 47,750 starts,
152,650 rounds, within-event centered Rounds 1-2 SG residual SD = 2.0451):

1. Layoff / rust (days since last start):
   - 1 wk  (<= 10d):  empirical 0.992x  -> fitted 0.990x  (mean adj  0.00 SG/rd)
   - 2-3 wk (11-24d): empirical 0.996x  -> fitted 1.000x  (mean adj  0.00 SG/rd)
   - 4-6 wk (25-45d): empirical 1.035x  -> fitted 1.040x  (mean adj -0.04 SG/rd)
   - 7-10 wk (46-70d): empirical 1.079x -> fitted 1.080x  (mean adj -0.09 SG/rd)
   - 10+ wk (> 70d):  empirical 1.079x+ -> fitted 1.110x  (mean adj -0.14 SG/rd)
   - Season opener (Jan, >=28d): winter-break rust treated as long layoff
     (minimum 1.060x SD multiplier; empirical mean residual -0.190 SG/rd).

2. Rhythm / consecutive starts (weeks in a row played):
   - 1st start back:  empirical 1.008x  -> fitted 1.000x
   - 2nd straight:    empirical 1.002x  -> fitted 0.985x
   - 3rd straight:    empirical 0.982x  -> fitted 0.968x
   - 4th straight:    empirical 0.984x  -> fitted 0.962x  (diminishing returns)
   - 5+ straight:     empirical 0.981x  -> fitted 0.958x  (diminishing returns)
   Note: Empirical data stays flat near 0.981x-0.984x at 4-5+ straight weeks
   rather than spiking upward, so the streak curve is strictly monotonically
   non-increasing with diminishing returns after week 3.

3. Golfer-specific volatility (recent round-level SG SD):
   - Empirical tour-average round SG SD = 2.75 (median 2.73, p10=2.39, p90=3.15).
   - Year-to-year persistence r = 0.229 (n = 1,466 golfer-year pairs, >=30 rds/yr).
   - Bayesian shrinkage toward 2.75 with prior weight = 60 rounds, clamped [0.90, 1.12].
"""

from __future__ import annotations

import math
import re
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

# Empirical calibration constants (2017-2026 PGA Tour logs, 47,750 starts)
TOUR_AVG_ROUND_SD = 2.75
VOLATILITY_PRIOR_ROUNDS = 60.0
PERSONAL_MULT_MIN = 0.90
PERSONAL_MULT_MAX = 1.12
COMBINED_MULT_MIN = 0.84
COMBINED_MULT_MAX = 1.24

# Fitted monotone lookup tables
GAP_BUCKETS: list[tuple[int, str, float, float]] = [
    # (max_days, label, sd_mult, mean_decay_sg_per_rd)
    (10, "1 wk", 0.990, 0.00),
    (24, "2-3 wks", 1.000, 0.00),
    (45, "4-6 wks", 1.040, -0.04),
    (70, "7-10 wks", 1.080, -0.09),
    (9999, "10+ wks", 1.110, -0.14),
]
SEASON_OPENER_MIN_SD_MULT = 1.060
SEASON_OPENER_MIN_DECAY = -0.06

STREAK_SD_TABLE: dict[int, float] = {
    1: 1.000,
    2: 0.985,
    3: 0.968,
    4: 0.962,
    5: 0.958,
}

# Standard PGA payout shares (mirrored from generate_one_and_done.py)
PAYOUT_WIN = 0.1800
PAYOUT_2_5_AVG = 0.0670
PAYOUT_6_10_AVG = 0.0286
PAYOUT_11_20_AVG = 0.0156

PTS_WIN = 1.000
PTS_2_5_AVG = 0.370
PTS_6_10_AVG = 0.175
PTS_11_20_AVG = 0.100
PTS_TAIL_AVG = 0.032

Z_90 = 1.2815515655446004  # 90th percentile of N(0, 1)


def _norm_player_key(name: str) -> str:
    if not name:
        return ""
    s = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode("ascii")
    if "," in s:
        parts = [p.strip() for p in s.split(",", 1)]
        s = f"{parts[1]} {parts[0]}"
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _parse_log_date(val: Any) -> date | None:
    if val is None or (isinstance(val, float) and math.isnan(val)):
        return None
    st = str(val).strip()
    if not st:
        return None
    # Excel serial date (e.g., 45662 in 2025 logs)
    try:
        num = float(st)
        if 30000.0 < num < 60000.0:
            return date(1899, 12, 30) + timedelta(days=int(round(num)))
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(st[:10], fmt).date()
        except ValueError:
            continue
    return None


def gap_sd_multiplier(days_since: float, is_season_opener: bool = False) -> float:
    """Return SD multiplier for layoff length (monotonically non-decreasing in days_since)."""
    d = max(0.0, float(days_since))
    mult = GAP_BUCKETS[-1][2]
    for max_d, _lbl, m, _dec in GAP_BUCKETS:
        if d <= max_d:
            mult = m
            break
    if is_season_opener and d >= 28.0:
        mult = max(mult, SEASON_OPENER_MIN_SD_MULT)
    return mult


def layoff_mean_decay(days_since: float, is_season_opener: bool = False) -> float:
    """Return conservative mean skill decay (SG/rd, <= 0) for long layoffs."""
    d = max(0.0, float(days_since))
    decay = GAP_BUCKETS[-1][3]
    for max_d, _lbl, _m, dec in GAP_BUCKETS:
        if d <= max_d:
            decay = dec
            break
    if is_season_opener and d >= 28.0:
        decay = min(decay, SEASON_OPENER_MIN_DECAY)
    return decay


def streak_sd_multiplier(consec_starts: int) -> float:
    """Return SD multiplier for consecutive weekly starts (monotonically non-increasing)."""
    s = max(1, int(consec_starts))
    if s >= 5:
        return STREAK_SD_TABLE[5]
    return STREAK_SD_TABLE[s]


def golfer_volatility_multiplier(
    raw_sd: float | None, n_rounds: int
) -> tuple[float, float]:
    """Return (personal_sd_mult, shrunk_round_sd) regressed toward tour average."""
    if raw_sd is None or n_rounds <= 1 or math.isnan(raw_sd) or raw_sd <= 0:
        return 1.0, TOUR_AVG_ROUND_SD
    n = float(max(0, n_rounds))
    shrunk = (n * float(raw_sd) + VOLATILITY_PRIOR_ROUNDS * TOUR_AVG_ROUND_SD) / (
        n + VOLATILITY_PRIOR_ROUNDS
    )
    mult = max(PERSONAL_MULT_MIN, min(PERSONAL_MULT_MAX, shrunk / TOUR_AVG_ROUND_SD))
    return round(mult, 4), round(shrunk, 3)


def combined_variance_multiplier(
    days_since: float,
    consec_starts: int,
    personal_mult: float = 1.0,
    is_season_opener: bool = False,
) -> float:
    """Combine layoff, streak rhythm, and golfer volatility multipliers."""
    g_m = gap_sd_multiplier(days_since, is_season_opener=is_season_opener)
    s_m = streak_sd_multiplier(consec_starts)
    p_m = max(PERSONAL_MULT_MIN, min(PERSONAL_MULT_MAX, float(personal_mult)))
    raw = g_m * s_m * p_m
    return round(max(COMBINED_MULT_MIN, min(COMBINED_MULT_MAX, raw)), 4)


def variance_label(var_mult: float) -> str:
    """Classify combined variance multiplier into Low / Med / High."""
    if var_mult <= 0.965:
        return "Low"
    if var_mult >= 1.045:
        return "High"
    return "Med"


def _ordinal(n: int) -> str:
    if 10 <= (n % 100) <= 20:
        return f"{n}th"
    return f"{n}" + {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


def variance_tooltip(
    weeks_off: float,
    consec_starts: int,
    personal_mult: float,
    var_mult: float,
    is_season_opener: bool = False,
) -> str:
    """Build a concise, white-label human explanation for the variance badge."""
    parts: list[str] = []
    wks_int = max(1, int(round(weeks_off)))
    if consec_starts >= 2 and weeks_off <= 1.6:
        parts.append(f"{_ordinal(consec_starts)} straight start")
    elif is_season_opener and wks_int >= 4:
        parts.append(f"Season opener · {wks_int} wks off")
    elif wks_int >= 4:
        parts.append(f"{wks_int} wks off")
    elif wks_int <= 1:
        parts.append("1 wk since last start")
    else:
        parts.append(f"{wks_int} wks since last start")

    if personal_mult >= 1.04:
        parts.append("volatile player")
    elif personal_mult <= 0.96:
        parts.append("steady player")

    if var_mult >= 1.045:
        suffix = "wider range"
    elif var_mult <= 0.965:
        suffix = "sharper range"
    else:
        suffix = "typical range"

    return f"{' · '.join(parts)} — {suffix} ({var_mult:.2f}x SD)"


def calibration_summary() -> dict[str, Any]:
    """Compact white-label summary of the fitted variance model for JSON meta."""
    return {
        "sample_starts": 47750,
        "sample_rounds": 152650,
        "sample_years": "2017-2026",
        "tour_avg_round_sd": TOUR_AVG_ROUND_SD,
        "gap_multipliers": [
            {"bucket": lbl, "max_days": max_d, "sd_mult": m, "mean_adj": dec}
            for max_d, lbl, m, dec in GAP_BUCKETS
        ],
        "season_opener_min_mult": SEASON_OPENER_MIN_SD_MULT,
        "streak_multipliers": {str(k): v for k, v in STREAK_SD_TABLE.items()},
    }


def load_golfer_recent_activity(
    data_dir: Path,
    as_of: date | None = None,
) -> tuple[dict[int, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Load each golfer's actual most recent start, current streak, and personal SG volatility.

    Scans recent season logs (2024-2026 PGA, 2025-2026 OTHER, and field_player_logs.csv).
    Returns (by_dg_id, by_name_key).
    """
    cutoff = as_of or date.today()
    candidate_files: list[tuple[Path, bool]] = []
    for yr in (2024, 2025, 2026):
        p = data_dir / f"pga_tour_player_logs_{yr}_PGA.csv"
        if p.exists():
            candidate_files.append((p, True))
    for yr in (2025, 2026):
        p = data_dir / f"pga_tour_player_logs_{yr}_OTHER.csv"
        if p.exists():
            candidate_files.append((p, False))
    fpl = data_dir / "field_player_logs.csv"
    if fpl.exists() and not candidate_files:
        candidate_files.append((fpl, True))

    if not candidate_files:
        return {}, {}

    wanted = {"event_completed", "event_name", "dg_id", "player_name", "sg_total"}
    frames: list[pd.DataFrame] = []
    for path, is_pga in candidate_files:
        try:
            df = pd.read_csv(
                path,
                usecols=lambda c: c.lstrip("\ufeff") in wanted,
                encoding="utf-8-sig",
                low_memory=False,
            )
            df.columns = [c.lstrip("\ufeff") for c in df.columns]
            df["_is_pga"] = is_pga
            frames.append(df)
        except Exception:
            continue

    if not frames:
        return {}, {}

    all_df = pd.concat(frames, ignore_index=True)
    all_df["_dt"] = all_df["event_completed"].map(_parse_log_date)
    all_df["_dg_id"] = pd.to_numeric(all_df.get("dg_id"), errors="coerce")
    all_df["_sg"] = pd.to_numeric(all_df.get("sg_total"), errors="coerce")
    all_df = all_df[all_df["_dt"].notna()].copy()
    all_df = all_df[all_df["_dt"] <= cutoff].copy()
    if all_df.empty:
        return {}, {}

    # Compute per-golfer round volatility from recent PGA rounds
    pga_sg = all_df[all_df["_is_pga"] & all_df["_sg"].notna() & all_df["_dg_id"].notna()].copy()
    pga_sg["_dg_id"] = pga_sg["_dg_id"].astype(int)
    # Keep at most last 120 rounds per golfer so volatility reflects recent form
    pga_sg = pga_sg.sort_values(["_dg_id", "_dt"]).groupby("_dg_id", sort=False).tail(120)
    vol_stats = (
        pga_sg.groupby("_dg_id")["_sg"]
        .agg(["count", "std"])
        .to_dict(orient="index")
    )

    # Event-level start dates (across PGA + OTHER so DP World/international starts count)
    ev_rows = all_df[all_df["_dg_id"].notna()].copy()
    ev_rows["_dg_id"] = ev_rows["_dg_id"].astype(int)
    ev_dates = (
        ev_rows.groupby(["_dg_id", "_dt"], as_index=False)
        .agg(
            event_name=("event_name", "first"),
            player_name=("player_name", "first"),
        )
        .sort_values(["_dg_id", "_dt"])
    )

    by_id: dict[int, dict[str, Any]] = {}
    by_key: dict[str, dict[str, Any]] = {}

    for dg_id, grp in ev_dates.groupby("_dg_id", sort=False):
        dates = list(grp["_dt"])
        last_dt = dates[-1]
        last_ev = str(grp["event_name"].iloc[-1] or "")
        pname = str(grp["player_name"].iloc[-1] or "")

        # Count consecutive weekly starts ending at last_dt (gap <= 10 days)
        streak = 1
        for idx in range(len(dates) - 1, 0, -1):
            gap = (dates[idx] - dates[idx - 1]).days
            if 4 <= gap <= 10:
                streak += 1
            elif gap < 4:
                continue
            else:
                break

        vs = vol_stats.get(int(dg_id))
        n_rds = int(vs["count"]) if vs else 0
        raw_sd = float(vs["std"]) if (vs and vs["std"] is not None and not math.isnan(vs["std"])) else None
        p_mult, shrunk_sd = golfer_volatility_multiplier(raw_sd, n_rds)

        rec = {
            "dg_id": int(dg_id),
            "last_start_date": last_dt,
            "last_event_name": last_ev,
            "last_streak": streak,
            "n_rounds": n_rds,
            "raw_sd": round(raw_sd, 3) if raw_sd is not None else None,
            "shrunk_sd": shrunk_sd,
            "personal_mult": p_mult,
        }
        by_id[int(dg_id)] = rec
        pkey = _norm_player_key(pname)
        if pkey:
            by_key[pkey] = rec

    return by_id, by_key


def _parse_iso_date(s: str | None) -> date | None:
    if not s:
        return None
    try:
        return date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


def project_schedule_variance(
    events: list[dict[str, Any]],
    golfers: list[dict[str, Any]],
    p_mat: list[list[float]],
    activity_by_id: dict[int, dict[str, Any]],
    activity_by_key: dict[str, dict[str, Any]],
    default_gap_days: int = 56,
) -> dict[str, Any]:
    """Project per-(golfer, event) variance multipliers, mean decay, weeks off, and streak.

    Uses an exact O(E^2) DP over the distribution of each golfer's most recent start:
    - Event 0 uses actual last start date and streak from season logs.
    - Future events project forward using p_mat[gi][ei] play probabilities.

    Returns dict with matrices (n_golfers x n_events):
      var_mult_mat, mean_decay_mat, weeks_off_mat, streak_mat, label_mat, tip_mat,
      plus per-golfer summary list golfer_meta.
    """
    n_golfers = len(golfers)
    n_events = len(events)
    ev_dates = [_parse_iso_date(ev.get("start_date")) for ev in events]

    var_mult_mat: list[list[float]] = [[1.0] * n_events for _ in range(n_golfers)]
    mean_decay_mat: list[list[float]] = [[0.0] * n_events for _ in range(n_golfers)]
    weeks_off_mat: list[list[float]] = [[0.0] * n_events for _ in range(n_golfers)]
    streak_mat: list[list[int]] = [[1] * n_events for _ in range(n_golfers)]
    label_mat: list[list[str]] = [["Med"] * n_events for _ in range(n_golfers)]
    tip_mat: list[list[str]] = [[""] * n_events for _ in range(n_golfers)]
    golfer_meta: list[dict[str, Any]] = []

    for gi, g in enumerate(golfers):
        dg_id = g.get("dg_id") or g.get("id")
        gkey = g.get("key") or _norm_player_key(g.get("name", ""))
        act = (
            activity_by_id.get(int(dg_id))
            if dg_id is not None and str(dg_id).lstrip("-").isdigit()
            else None
        ) or activity_by_key.get(gkey)

        p_mult = float(act["personal_mult"]) if act else 1.0
        shrunk_sd = float(act["shrunk_sd"]) if act else TOUR_AVG_ROUND_SD
        n_rds = int(act["n_rounds"]) if act else 0
        last_dt = act["last_start_date"] if act else None
        last_ev = act["last_event_name"] if act else ""
        init_streak = int(act["last_streak"]) if act else 0

        # State distribution: dict of (last_date_or_None, streak_at_last) -> probability
        states: dict[tuple[date | None, int], float] = {(last_dt, init_streak): 1.0}

        for ei in range(n_events):
            ev_dt = ev_dates[ei]
            is_opener = bool(ev_dt is not None and ev_dt.month == 1 and ei <= 1)

            exp_vm = 0.0
            exp_dec = 0.0
            exp_days = 0.0
            exp_streak = 0.0
            tot_w = 0.0

            # Compute expected variance metrics conditional on playing event ei
            next_states: dict[tuple[date | None, int], float] = {}
            p_play = max(0.0, min(1.0, float(p_mat[gi][ei]))) if n_events else 0.0

            for (s_dt, s_streak), prob in states.items():
                if prob < 1e-6:
                    continue
                if s_dt is not None and ev_dt is not None:
                    gap_d = max(1, (ev_dt - s_dt).days)
                else:
                    gap_d = default_gap_days

                new_streak = min(6, s_streak + 1) if (s_streak > 0 and gap_d <= 10) else 1
                vm = combined_variance_multiplier(
                    gap_d, new_streak, personal_mult=p_mult, is_season_opener=is_opener
                )
                dec = layoff_mean_decay(gap_d, is_season_opener=is_opener)

                exp_vm += prob * vm
                exp_dec += prob * dec
                exp_days += prob * gap_d
                exp_streak += prob * new_streak
                tot_w += prob

                # Transition after event ei
                if p_play > 1e-6:
                    k_play = (ev_dt, new_streak)
                    next_states[k_play] = next_states.get(k_play, 0.0) + prob * p_play
                if (1.0 - p_play) > 1e-6:
                    k_skip = (s_dt, s_streak)
                    next_states[k_skip] = next_states.get(k_skip, 0.0) + prob * (1.0 - p_play)

            if tot_w > 0:
                exp_vm /= tot_w
                exp_dec /= tot_w
                exp_days /= tot_w
                exp_streak /= tot_w
            else:
                exp_vm = p_mult
                exp_dec = 0.0
                exp_days = float(default_gap_days)
                exp_streak = 1.0

            wks = round(exp_days / 7.0, 1)
            st_int = max(1, int(round(exp_streak)))
            vm_r = round(max(COMBINED_MULT_MIN, min(COMBINED_MULT_MAX, exp_vm)), 3)
            lbl = variance_label(vm_r)
            tip = variance_tooltip(wks, st_int, p_mult, vm_r, is_season_opener=is_opener)

            var_mult_mat[gi][ei] = vm_r
            mean_decay_mat[gi][ei] = round(exp_dec, 4)
            weeks_off_mat[gi][ei] = wks
            streak_mat[gi][ei] = st_int
            label_mat[gi][ei] = lbl
            tip_mat[gi][ei] = tip

            # Prune tiny states to keep DP fast
            if len(next_states) > 24:
                items = sorted(next_states.items(), key=lambda kv: kv[1], reverse=True)[:24]
                s_sum = sum(v for _, v in items)
                states = {k: v / s_sum for k, v in items} if s_sum > 0 else next_states
            else:
                states = next_states

        golfer_meta.append({
            "last_start": last_dt.isoformat() if last_dt else None,
            "last_event": last_ev,
            "n_rounds": n_rds,
            "vol_sd": shrunk_sd,
            "personal_mult": round(p_mult, 3),
            "wks_off_now": weeks_off_mat[gi][0] if n_events else 0.0,
            "streak_now": streak_mat[gi][0] if n_events else 1,
            "vm_now": var_mult_mat[gi][0] if n_events else 1.0,
            "v_lbl_now": label_mat[gi][0] if n_events else "Med",
            "v_tip_now": tip_mat[gi][0] if n_events else "",
        })

    return {
        "var_mult_mat": var_mult_mat,
        "mean_decay_mat": mean_decay_mat,
        "weeks_off_mat": weeks_off_mat,
        "streak_mat": streak_mat,
        "label_mat": label_mat,
        "tip_mat": tip_mat,
        "golfer_meta": golfer_meta,
    }


def _payout_at_sg(
    sg_val: float,
    t_win: float,
    t_5: float,
    t_10: float,
    t_20: float,
    t_cut: float,
    purse: float,
    cut_size: int,
    no_cut: bool,
) -> float:
    """Smoothly map a 4-round SG/rd outcome to prize money (USD) via threshold interpolation."""
    if not no_cut and sg_val < t_cut:
        return 0.0

    top20_total = PAYOUT_WIN + 4 * PAYOUT_2_5_AVG + 5 * PAYOUT_6_10_AVG + 10 * PAYOUT_11_20_AVG
    tail_slots = max(1, cut_size - 20)
    tail_avg = max(0.001, (1.0 - top20_total) / tail_slots)
    cut_min = tail_avg * 0.45

    if sg_val >= t_win:
        return PAYOUT_WIN * purse
    if sg_val >= t_5:
        frac = (sg_val - t_5) / max(0.05, t_win - t_5)
        share = PAYOUT_2_5_AVG + frac * (PAYOUT_WIN - PAYOUT_2_5_AVG)
        return share * purse
    if sg_val >= t_10:
        frac = (sg_val - t_10) / max(0.05, t_5 - t_10)
        share = PAYOUT_6_10_AVG + frac * (PAYOUT_2_5_AVG - PAYOUT_6_10_AVG)
        return share * purse
    if sg_val >= t_20:
        frac = (sg_val - t_20) / max(0.05, t_10 - t_20)
        share = PAYOUT_11_20_AVG + frac * (PAYOUT_6_10_AVG - PAYOUT_11_20_AVG)
        return share * purse
    # Between cut and top 20
    low_t = t_cut if not no_cut else (t_20 - 2.5)
    frac = max(0.0, min(1.0, (sg_val - low_t) / max(0.05, t_20 - low_t)))
    share = cut_min + frac * (PAYOUT_11_20_AVG - cut_min)
    return share * purse


def _points_at_sg(
    sg_val: float,
    t_win: float,
    t_5: float,
    t_10: float,
    t_20: float,
    t_cut: float,
    winner_pts: float,
    no_cut: bool,
) -> float:
    """Smoothly map a 4-round SG/rd outcome to FedEx points."""
    if not no_cut and sg_val < t_cut:
        return 0.0
    if sg_val >= t_win:
        return PTS_WIN * winner_pts
    if sg_val >= t_5:
        frac = (sg_val - t_5) / max(0.05, t_win - t_5)
        return (PTS_2_5_AVG + frac * (PTS_WIN - PTS_2_5_AVG)) * winner_pts
    if sg_val >= t_10:
        frac = (sg_val - t_10) / max(0.05, t_5 - t_10)
        return (PTS_6_10_AVG + frac * (PTS_2_5_AVG - PTS_6_10_AVG)) * winner_pts
    if sg_val >= t_20:
        frac = (sg_val - t_20) / max(0.05, t_10 - t_20)
        return (PTS_11_20_AVG + frac * (PTS_6_10_AVG - PTS_11_20_AVG)) * winner_pts
    low_t = t_cut if not no_cut else (t_20 - 2.5)
    frac = max(0.0, min(1.0, (sg_val - low_t) / max(0.05, t_20 - low_t)))
    return (0.012 + frac * (PTS_11_20_AVG - 0.012)) * winner_pts


def earnings_percentiles(
    mu: float,
    sigma_4rd: float,
    t_win: float,
    t_5: float,
    t_10: float,
    t_20: float,
    t_cut: float,
    make_cut: float,
    purse: float,
    cut_size: int,
    no_cut: bool,
    var_mult: float,
) -> tuple[float, float]:
    """Compute (10th-percentile floor, 90th-percentile ceiling) prize money in USD."""
    sd = max(0.25, sigma_4rd * var_mult)
    sg_p10 = mu - Z_90 * sd
    sg_p90 = mu + Z_90 * sd

    if not no_cut and (1.0 - make_cut) >= 0.10:
        floor_usd = 0.0
    else:
        floor_usd = _payout_at_sg(sg_p10, t_win, t_5, t_10, t_20, t_cut, purse, cut_size, no_cut)

    ceil_usd = _payout_at_sg(sg_p90, t_win, t_5, t_10, t_20, t_cut, purse, cut_size, no_cut)
    return max(0.0, floor_usd), max(floor_usd, ceil_usd)


def points_percentiles(
    mu: float,
    sigma_4rd: float,
    t_win: float,
    t_5: float,
    t_10: float,
    t_20: float,
    t_cut: float,
    make_cut: float,
    winner_pts: float,
    no_cut: bool,
    var_mult: float,
) -> tuple[float, float]:
    """Compute (10th-percentile floor, 90th-percentile ceiling) FedEx points."""
    sd = max(0.25, sigma_4rd * var_mult)
    sg_p10 = mu - Z_90 * sd
    sg_p90 = mu + Z_90 * sd

    if not no_cut and (1.0 - make_cut) >= 0.10:
        floor_pts = 0.0
    else:
        floor_pts = _points_at_sg(sg_p10, t_win, t_5, t_10, t_20, t_cut, winner_pts, no_cut)

    ceil_pts = _points_at_sg(sg_p90, t_win, t_5, t_10, t_20, t_cut, winner_pts, no_cut)
    return max(0.0, floor_pts), max(floor_pts, ceil_pts)


def fantasy_points_percentiles(
    round_profile: list[float],
    mu: float,
    sigma_4rd: float,
    t_win: float,
    t_5: float,
    t_10: float,
    t_20: float,
    make_cut: float,
    scoring: dict[str, float],
    sc_mult: float,
    no_cut: bool,
    var_mult: float,
) -> tuple[float, float]:
    """Compute (10th-percentile floor, 90th-percentile ceiling) fantasy points."""
    inv_mult = 2.0 - sc_mult
    e_adj = round_profile[0] * sc_mult
    b_adj = round_profile[1] * sc_mult
    bg_adj = round_profile[3] * inv_mult
    db_adj = round_profile[4] * inv_mult
    p_adj = max(8.0, 18.0 - e_adj - b_adj - bg_adj - db_adj)
    bf_adj = round_profile[5] * (sc_mult ** 1.4)
    st_adj = round_profile[6] * (sc_mult ** 2.0)

    pts_per_rd = (
        e_adj * float(scoring.get("eagle", 0.0))
        + b_adj * float(scoring.get("birdie", 0.0))
        + p_adj * float(scoring.get("par", 0.0))
        + bg_adj * float(scoring.get("bogey", 0.0))
        + db_adj * float(scoring.get("double_bogey", 0.0))
        + bf_adj * float(scoring.get("bogey_free_round", 0.0))
        + st_adj * float(scoring.get("birdie_streak_3", 0.0))
    )

    # Round-scoring SD scales with scoring magnitude (~5.8 pts/rd at 16 pts/rd) and var_mult
    rd_sd = max(2.0, abs(pts_per_rd) * 0.36) * var_mult

    # 10th-percentile floor: missed-cut (2 rounds) if MC prob >= 10%, else 4 rounds at -1.28 SD
    mc_risk = (not no_cut) and ((1.0 - make_cut) >= 0.10)
    if mc_risk:
        # Conditional on a poor 2-round outcome
        floor_pts = max(0.0, 2.0 * pts_per_rd - 1.15 * math.sqrt(2.0) * rd_sd)
    else:
        floor_pts = max(
            0.0,
            4.0 * pts_per_rd - Z_90 * 2.0 * rd_sd + float(scoring.get("made_cut", 0.0)) + float(scoring.get("top21_cut", 0.0)),
        )

    # 90th-percentile ceiling: 4 rounds at +1.28 SD + finish bonus at 90th-percentile SG
    sd_4 = max(0.25, sigma_4rd * var_mult)
    sg_p90 = mu + Z_90 * sd_4
    mc_bonus = float(scoring.get("made_cut", 0.0))
    w_b = float(scoring.get("win", 0.0))
    t5_b = float(scoring.get("top2_5", 0.0))
    t10_b = float(scoring.get("top6_10", 0.0))
    t20_b = float(scoring.get("top11_20", 0.0))
    tail_b = float(scoring.get("top21_cut", 0.0))

    if sg_p90 >= t_win:
        fin_b = w_b
    elif sg_p90 >= t_5:
        frac = (sg_p90 - t_5) / max(0.05, t_win - t_5)
        fin_b = t5_b + frac * (w_b - t5_b)
    elif sg_p90 >= t_10:
        frac = (sg_p90 - t_10) / max(0.05, t_5 - t_10)
        fin_b = t10_b + frac * (t5_b - t10_b)
    elif sg_p90 >= t_20:
        frac = (sg_p90 - t_20) / max(0.05, t_10 - t_20)
        fin_b = t20_b + frac * (t10_b - t20_b)
    else:
        fin_b = tail_b

    ceil_pts = max(floor_pts, 4.0 * pts_per_rd + Z_90 * 2.0 * rd_sd + mc_bonus + fin_b)
    return round(floor_pts, 1), round(ceil_pts, 1)
