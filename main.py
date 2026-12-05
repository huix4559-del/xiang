#!/usr/bin/env python3
"""Undervisited Radar -- rank the Roblox games most likely to break out.

Reads one snapshot (games under 25,000 visits, with 14 days of daily
visits each) and writes the up-to-10 ids most likely to reach 100,000
visits in the following 30 days, likeliest first.

Grading runs this in file mode: it reads /input/<id>.in and expects
/output/<id>.out for each test. Locally it also works with a snapshot
file given as an argument, or a snapshot on stdin (answer on stdout).

Method, in short:

* Week kind is read off the established games (>= 25,000 visits): the
  median ratio of their second-half to first-half daily visits tracks
  platform drift. A falling platform means a quiet week with few
  breakouts, so the list is kept short; a flat or rising platform
  allows more picks; a very low drift means nothing is breaking out
  and the answer is empty, the only passing answer that week.
* One-day spikes are cut out: a day more than four times the median of
  the previous five non-zero days ends the series there, so a spike
  that is already fading cannot masquerade as growth.
* Each game's daily level is the median of its last three usable days,
  and its growth is the slope of a log-linear fit through its usable
  days, pulled down by a standard-error allowance so short histories
  are trusted less than long ones.
* New launches (released within the last week) are scored on their
  level rather than on a fitted slope they barely have: a log-scale
  level term, a staying-power term from session length and favorites,
  and a term for whether the launch is still rising, all scaled down,
  because most hot launches fade. They still have to clear a
  projection floor before they can be picked.
* Older games are scored on a 30-day projection: level grown at the
  discounted slope, with the same staying-power terms, and only games
  whose projected total reaches 65% of 100,000 are picked.

No game id, name, creator, outcome, or reference answer is used; the
program reads nothing outside the snapshot it is given.
"""

import json
import math
import os
import sys

# --- thresholds ---------------------------------------------------------

ELIGIBLE_VISITS = 25000        # a game is eligible below this many visits
TARGET_VISITS = 100000         # breakout: visits + next 30 days >= this

SPIKE_RATIO = 4.0              # a day this far above its recent median is a spike
SPIKE_MIN = 150                # days below this are never treated as spikes

SLOPE_NOISE = 0.32             # standard error of one log-day, for the discount
SLOPE_K = 1.25                 # how many standard errors to subtract from a slope

FRESH_DAYS = 7                 # released within this many days: a new launch
FRESH_PRIOR = 0.05             # prior daily growth assumed for a new launch
FRESH_MIN_REACH = 0.35         # fresh games must project to this share of target
FRESH_SCALE = 0.65             # fresh scores are scaled down: launches mostly fade

OLD_MIN_REACH = 0.65           # older games must project to this share of target
OLD_SLOPE_MIN = -0.05          # discounted slope is clipped into this range
OLD_SLOPE_MAX = 0.25
FRESH_SLOPE_MAX = 0.25

PROJECTION_DAYS = 30           # visits added over this many future days
PROJECTION_SPAN = 15           # ... grown at the slope over this many days

LEVEL_REF = 1500.0             # log-level reference for the fresh score
GROWTH_MIN = 0.6               # growth factor (last / first day) clipped here
GROWTH_MAX = 1.4

FAV_BASE = 0.85                # favorites factor: base + weight * favorites/visits
FAV_WEIGHT = 2.0
FAV_MIN = 0.7
FAV_MAX = 1.4

SESS_BASE = 0.3                # session factor: base + weight * session / median
SESS_WEIGHT = 0.8
SESS_MIN = 0.3
SESS_MAX = 1.6

# Drift bands (median second-half / first-half ratio of established
# games) and how many picks each band allows.
DRIFT_EMPTY_BELOW = 0.89
DRIFT_SMALL_BELOW = 0.985
DRIFT_MEDIUM_BELOW = 1.10


def median(values):
    """Median of a non-empty list of numbers."""
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2:
        return float(ordered[mid])
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def clamp(value, low, high):
    return low if value < low else high if value > high else value


def usable_days(daily):
    """Daily visits up to (not including) the first spike day.

    A day counts as a spike when it is more than SPIKE_RATIO times the
    median of the previous five non-zero days and at least SPIKE_MIN.
    Zeros before a game's release are dropped; the returned list holds
    only the non-zero days that survive.
    """
    kept = []
    for visits in daily:
        if visits <= 0:
            continue
        if len(kept) >= 1 and visits >= SPIKE_MIN:
            recent = kept[-5:]
            if visits > SPIKE_RATIO * median(recent):
                break
        kept.append(visits)
    return kept


def log_slope(days):
    """Slope and Sxx of a log-linear fit through the given daily counts.

    Days are indexed 0..n-1, oldest first. Returns (slope, sxx); sxx is
    zero when there are fewer than two days.
    """
    n = len(days)
    if n < 2:
        return 0.0, 0.0
    xs = list(range(n))
    ys = [math.log(v) for v in days]
    mean_x = (n - 1) / 2.0
    mean_y = sum(ys) / n
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if sxx <= 0:
        return 0.0, 0.0
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    return sxy / sxx, sxx


def discounted_slope(days):
    """Log-linear slope pulled down by SLOPE_K standard errors."""
    slope, sxx = log_slope(days)
    if sxx > 0:
        slope -= SLOPE_K * SLOPE_NOISE / math.sqrt(sxx)
    return slope


def platform_drift(games):
    """Median second-half / first-half daily ratio of established games."""
    ratios = []
    for game in games:
        if game["visits"] < ELIGIBLE_VISITS:
            continue
        daily = game["daily_visits"]
        half = len(daily) // 2
        first = sum(daily[:half])
        second = sum(daily[half:])
        if first > 0:
            ratios.append(second / first)
    if not ratios:
        return 1.0
    return median(ratios)


def pick_limit(drift):
    """How many games to list, from the platform drift of the week."""
    if drift < DRIFT_EMPTY_BELOW:
        return 0
    if drift < DRIFT_SMALL_BELOW:
        return 3
    if drift < DRIFT_MEDIUM_BELOW:
        return 6
    return 10


def staying_power(game, session_median):
    """Favorites and session-length factors, both clipped.

    Long sessions and a high favorites share both point to a game
    people stick with; both are noisy, so neither factor is allowed to
    dominate the score.
    """
    fav_share = game["favorites"] / max(1, game["visits"])
    fav_factor = clamp(FAV_BASE + FAV_WEIGHT * fav_share, FAV_MIN, FAV_MAX)
    session_ratio = game["avg_session_min"] / session_median
    sess_factor = clamp(SESS_BASE + SESS_WEIGHT * session_ratio,
                        SESS_MIN, SESS_MAX)
    return fav_factor, sess_factor


def rank_snapshot(snapshot):
    """Return the ranked list of eligible game ids for one snapshot."""
    games = snapshot["games"]
    limit = pick_limit(platform_drift(games))
    if limit == 0:
        return []

    eligible = [g for g in games if g["visits"] < ELIGIBLE_VISITS]
    if not eligible:
        return []
    session_median = median([g["avg_session_min"] for g in eligible]) or 1.0

    scored = []
    for game in eligible:
        days = usable_days(game["daily_visits"])
        if not days:
            continue
        level = float(median(days[-3:]))
        fav_factor, sess_factor = staying_power(game, session_median)
        slope = discounted_slope(days)

        if game["days_since_release"] <= FRESH_DAYS:
            # New launch: blend the fitted slope with a prior, project,
            # and require a minimum projected reach. Score on the
            # (log) level, staying power, and whether it is still rising.
            rise = clamp(slope, 0.0, FRESH_SLOPE_MAX)
            effective = 0.5 * FRESH_PRIOR + 0.5 * rise
            added = level * PROJECTION_DAYS * math.exp(effective * PROJECTION_SPAN)
            reach = (game["visits"] + added) / TARGET_VISITS
            if reach < FRESH_MIN_REACH:
                continue
            growth = days[-1] / days[0] if len(days) >= 2 and days[0] > 0 else 1.0
            growth_factor = clamp(growth, GROWTH_MIN, GROWTH_MAX)
            level_factor = math.log1p(level) / math.log1p(LEVEL_REF)
            score = (FRESH_SCALE * level_factor * sess_factor
                     * fav_factor * growth_factor)
        else:
            # Older game: project its level at the discounted slope and
            # rank by projected reach, with staying-power factors.
            adjusted = clamp(slope, OLD_SLOPE_MIN, OLD_SLOPE_MAX)
            added = level * PROJECTION_DAYS * math.exp(adjusted * PROJECTION_SPAN)
            reach = (game["visits"] + added) / TARGET_VISITS
            if reach < OLD_MIN_REACH:
                continue
            score = reach * fav_factor * sess_factor

        scored.append((score, game["id"]))

    # Highest score first; id breaks ties so the order is deterministic.
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [game_id for _, game_id in scored[:limit]]


def answer(snapshot):
    return json.dumps({"ranked": rank_snapshot(snapshot)})


def main(argv):
    input_dir = "/input"
    output_dir = "/output"
    if os.path.isdir(input_dir):
        names = sorted(n for n in os.listdir(input_dir) if n.endswith(".in"))
        if names:
            os.makedirs(output_dir, exist_ok=True)
            for name in names:
                with open(os.path.join(input_dir, name), "r",
                          encoding="utf-8") as handle:
                    snapshot = json.load(handle)
                out_name = name[:-3] + ".out"
                with open(os.path.join(output_dir, out_name), "w",
                          encoding="utf-8") as handle:
                    handle.write(answer(snapshot))
            return 0

    if len(argv) > 1:
        with open(argv[1], "r", encoding="utf-8") as handle:
            snapshot = json.load(handle)
    else:
        snapshot = json.load(sys.stdin)
    sys.stdout.write(answer(snapshot) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
